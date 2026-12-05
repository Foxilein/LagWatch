"""Compatibility and persistence checks for latency statistics and spikes."""

import math
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from lagwatch.storage import MAX_SPIKES, Storage


# Schema shipped in 0.1.0, kept independent of the current application and Git.
SCHEMA_V01 = """
CREATE TABLE IF NOT EXISTS targets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    host TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL,
    enabled INTEGER NOT NULL,
    is_gateway INTEGER NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    archived INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id INTEGER NOT NULL REFERENCES targets(id),
    revision INTEGER NOT NULL,
    timestamp REAL NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'timeout', 'error')),
    latency_ms REAL,
    jitter_ms REAL,
    CHECK (
        (status = 'ok' AND latency_ms IS NOT NULL AND latency_ms >= 0)
        OR (status <> 'ok' AND latency_ms IS NULL AND jitter_ms IS NULL)
    )
);
CREATE INDEX IF NOT EXISTS samples_target_revision ON samples(target_id, revision, id);
CREATE INDEX IF NOT EXISTS samples_target_time ON samples(target_id, timestamp);
CREATE INDEX IF NOT EXISTS samples_time ON samples(timestamp);
CREATE TABLE IF NOT EXISTS outages (
    id INTEGER PRIMARY KEY,
    target_id INTEGER NOT NULL REFERENCES targets(id),
    started_at REAL NOT NULL,
    ended_at REAL,
    ended_reason TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS outages_open ON outages(target_id) WHERE ended_at IS NULL;
CREATE INDEX IF NOT EXISTS outages_target_start ON outages(target_id, started_at);
CREATE INDEX IF NOT EXISTS outages_end ON outages(ended_at);
CREATE INDEX IF NOT EXISTS outages_start ON outages(started_at);
"""

TARGET = {"name": "Router", "host": "192.168.10.1", "enabled": True, "interval_seconds": 1}


class LatencyStorageTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "lagwatch.sqlite3"
        self.storage = Storage(self.path)
        self.addCleanup(self.storage.close)

    def test_upgrade_v01_in_place_and_reopen(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript(SCHEMA_V01)
            db.execute(
                """
                INSERT INTO targets(id, name, host, interval_seconds, enabled, is_gateway, revision, archived)
                VALUES (7, 'Gateway', '192.168.10.1', 5, 1, 1, 3, 0),
                       (8, 'Archived', '127.0.0.1', 10, 0, 0, 2, 1)
                """
            )
            db.execute(
                """
                INSERT INTO samples(target_id, revision, timestamp, status, latency_ms, jitter_ms)
                VALUES (7, 3, 1, 'ok', 25, NULL), (7, 3, 2, 'ok', 45, 20),
                       (7, 3, 3, 'timeout', NULL, NULL), (7, 3, 4, 'timeout', NULL, NULL),
                       (7, 3, 5, 'timeout', NULL, NULL), (8, 2, 1, 'ok', 5, NULL)
                """
            )
            db.execute("INSERT INTO outages(target_id, started_at) VALUES (7, 3)")

        self.storage.initialize()
        gateway, archived = self.storage.targets(include_archived=True)
        self.assertEqual((gateway["id"], gateway["revision"], gateway["interval_seconds"]), (7, 3, 5))
        self.assertEqual(gateway["last_sample"]["timestamp"], 5)
        self.assertTrue(gateway["is_gateway"])
        self.assertTrue(archived["archived"])
        self.assertIsNone(gateway["spike_threshold_ms"])
        self.assertIsNone(archived["spike_threshold_ms"])
        self.assertEqual(len(list(self.storage.export_samples(7, 0, 10))), 5)
        self.assertEqual(self.storage.history(8, 0, 10)["stats"]["latency_max_ms"], 5)
        outage = {"started_at": 3, "ended_at": None, "ended_reason": None}
        self.assertEqual(self.storage.history(7, 0, 10)["outages"], [outage])

        self.storage.update_target(7, {**TARGET, "spike_threshold_ms": 24})
        self.assertEqual(self.storage.spikes(0, 10)["spikes_total"], 0)
        self.assertTrue(self.storage.record_sample(gateway, 6, "ok", 24))
        self.storage.close()

        # A 0.1.0 writer still uses its existing explicit insert/update columns.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE targets SET name = 'Legacy edit' WHERE id = 7")
            db.execute(
                """
                INSERT INTO samples(target_id, revision, timestamp, status, latency_ms, jitter_ms)
                VALUES (7, 3, 7, 'ok', 30, 6)
                """
            )

        self.storage.initialize()
        self.storage.initialize()
        self.assertEqual(self.storage.get_target(7)["spike_threshold_ms"], 24)
        self.assertEqual(self.storage.get_target(7)["name"], "Legacy edit")
        self.assertEqual(self.storage.spikes(0, 10)["spikes_total"], 1)
        self.assertEqual(self.storage.history(7, 0, 10)["stats"]["received"], 4)
        self.assertEqual(
            self.storage.history(7, 0, 10)["outages"],
            [{"started_at": 3, "ended_at": 6, "ended_reason": "recovered"}],
        )

    def test_live_threshold_changes_omit_disable_and_snapshot(self):
        self.storage.initialize()
        target = self.storage.create_target({**TARGET, "spike_threshold_ms": 25.5})
        target_id = target["id"]
        self.assertEqual(target["spike_threshold_ms"], 25.5)
        self.storage.record_sample(target, 1, "ok", 25.4)
        self.storage.record_sample(target, 2, "ok", 25.5)
        retained = self.storage.update_target(target_id, {**TARGET, "name": "Router renamed"})
        self.assertEqual(retained["spike_threshold_ms"], 25.5)
        self.storage.record_sample(target, 3, "timeout", None)
        self.storage.record_sample(target, 4, "error", None)
        self.storage.update_target(target_id, {**TARGET, "spike_threshold_ms": 40})
        # An in-flight probe uses the threshold in force when it is committed.
        self.storage.record_sample(target, 5, "ok", 30)
        self.storage.record_sample(target, 6, "ok", 60)
        disabled = self.storage.update_target(target_id, {**TARGET, "spike_threshold_ms": None})
        self.assertIsNone(disabled["spike_threshold_ms"])
        self.storage.record_sample(target, 7, "ok", 80)
        self.storage.archive_target(target_id)
        self.assertFalse(self.storage.record_sample(target, 8, "ok", 80))
        self.assertEqual(
            self.storage.spikes(0, 10, target_id),
            {"spikes": [
                {"target_id": target_id, "timestamp": 6, "latency_ms": 60, "threshold_ms": 40},
                {"target_id": target_id, "timestamp": 2, "latency_ms": 25.5, "threshold_ms": 25.5},
            ], "spikes_total": 2},
        )

    def test_spike_time_target_filters_order_limit_and_retention(self):
        self.storage.initialize()
        target = self.storage.create_target({**TARGET, "spike_threshold_ms": 5})
        other = self.storage.create_target({**TARGET, "spike_threshold_ms": 6})
        for i in range(MAX_SPIKES + 1):
            self.storage.record_sample(target, i, "ok", 10)
        self.storage.record_sample(other, MAX_SPIKES, "ok", 8)
        result = self.storage.spikes(0, MAX_SPIKES)
        self.assertEqual(result["spikes_total"], MAX_SPIKES + 2)
        self.assertEqual(len(result["spikes"]), MAX_SPIKES)
        self.assertEqual(result["spikes"][0]["target_id"], other["id"])
        self.assertEqual(result["spikes"][1]["target_id"], target["id"])
        self.assertEqual(self.storage.spikes(0, MAX_SPIKES - 1, other["id"])["spikes_total"], 0)
        self.assertEqual(self.storage.spikes(0, MAX_SPIKES, target["id"])["spikes_total"], MAX_SPIKES + 1)

        self.storage.prune(MAX_SPIKES)
        self.assertEqual(self.storage.spikes(0, MAX_SPIKES)["spikes_total"], 2)
        self.assertEqual(len(list(self.storage.export_samples(target["id"], 0, MAX_SPIKES))), 1)

    def test_spike_write_is_atomic_with_measurement_and_outage(self):
        self.storage.initialize()
        target = self.storage.create_target({**TARGET, "spike_threshold_ms": 5})
        target_id = target["id"]
        for timestamp in (1, 2, 3):
            self.storage.record_sample(target, timestamp, "timeout", None)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                """
                CREATE TRIGGER reject_spike BEFORE INSERT ON spikes
                BEGIN SELECT RAISE(ABORT, 'fixture rejection'); END
                """
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.storage.record_sample(target, 4, "ok", 10)
        history = self.storage.history(target_id, 0, 10)
        self.assertEqual(history["stats"]["received"], 0)
        self.assertIsNone(history["outages"][0]["ended_at"])
        self.assertEqual(self.storage.spikes(0, 10)["spikes_total"], 0)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TRIGGER reject_spike")
        self.assertTrue(self.storage.record_sample(target, 5, "ok", 10))
        self.assertEqual(self.storage.history(target_id, 0, 10)["outages"][0]["ended_at"], 5)
        self.assertEqual(self.storage.spikes(0, 10)["spikes_total"], 1)

    def test_min_max_and_nearest_rank_use_raw_range_and_skip_failures(self):
        self.storage.initialize()
        target = self.storage.create_target(TARGET)
        target_id = target["id"]
        latencies = [float((i * 73) % 521) for i in range(300)] + [60] * 8
        self.storage.record_sample(target, 9.99, "ok", 9000)
        for index, value in enumerate(latencies):
            self.storage.record_sample(target, 10 + index * 2, "ok", value)
        self.storage.record_sample(target, 11, "timeout", None)
        self.storage.record_sample(target, 11.5, "error", None)
        self.storage.record_sample(target, 2000, "ok", 750)
        latencies.append(750)
        self.storage.record_sample(target, 2000.01, "ok", 9100)

        history = self.storage.history(target_id, 10, 2000)
        stats = history["stats"]
        ordered = sorted(latencies)
        self.assertLess(len(history["points"]), len(ordered))
        self.assertEqual(stats["received"], len(ordered))
        self.assertEqual(stats["latency_min_ms"], ordered[0])
        self.assertEqual(stats["latency_max_ms"], ordered[-1])
        for percentile in (95, 99):
            rank = math.ceil(len(ordered) * percentile / 100)
            self.assertEqual(stats[f"latency_p{percentile}_ms"], ordered[rank - 1])
        self.assertEqual(
            self.storage.history(target_id, 10, 2000, series_only=True),
            {"points": history["points"], "bucket_seconds": history["bucket_seconds"]},
        )

    def test_exact_rank_cutoffs(self):
        self.storage.initialize()
        target = self.storage.create_target(TARGET)
        for i in range(1, 101):
            self.storage.record_sample(target, i, "ok", i)
        for end, p95, p99 in ((19, 19, 19), (20, 19, 20), (100, 95, 99)):
            with self.subTest(count=end):
                stats = self.storage.history(target["id"], 0, end)["stats"]
                self.assertEqual(stats["latency_p95_ms"], p95)
                self.assertEqual(stats["latency_p99_ms"], p99)

    def test_unavailable_and_single_probe_latency_statistics(self):
        self.storage.initialize()
        target = self.storage.create_target(TARGET)
        target_id = target["id"]
        self.storage.record_sample(target, 1, "error", None)
        self.storage.record_sample(target, 2, "timeout", None)
        self.storage.record_sample(target, 3, "ok", 0.25)
        for end, expected in ((2, None), (3, 0.25)):
            stats = self.storage.history(target_id, 0, end)["stats"]
            for metric in ("min", "max", "p95", "p99"):
                self.assertEqual(stats[f"latency_{metric}_ms"], expected)
