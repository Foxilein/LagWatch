"""Persistence checks for retention, concurrency, and history boundaries."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from lagwatch.storage import (
    EXPORT_BATCH_SIZE,
    MAX_CHART_POINTS,
    MAX_HISTORY_OUTAGES,
    MAX_TARGETS,
    Storage,
    TargetLimitError,
)


class StorageTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "lagwatch.sqlite3"
        self.storage = Storage(self.path)
        self.storage.initialize()
        self.addCleanup(self.storage.close)
        self.target_data = {
            "name": "Gateway",
            "host": "192.168.10.1",
            "enabled": True,
            "interval_seconds": 1,
            "is_gateway": True,
        }

    def test_revision_guard_history_and_restart(self):
        initial = self.storage.create_target(self.target_data)
        target_id = initial["id"]
        self.assertTrue(self.storage.record_sample(initial, 10, "ok", 4))

        renamed = self.storage.update_target(target_id, {**self.target_data, "name": "Router"})
        self.assertEqual(renamed["revision"], initial["revision"])
        self.storage.update_target(target_id, {**self.target_data, "enabled": False})
        active = self.storage.update_target(target_id, self.target_data)
        self.assertIsNone(active["last_sample"])
        self.assertFalse(self.storage.record_sample(initial, 11, "ok", 8))
        self.assertTrue(self.storage.record_sample(active, 12, "ok", 6))

        changed_data = {key: value for key, value in self.target_data.items() if key != "is_gateway"}
        changed = self.storage.update_target(target_id, {**changed_data, "host": "192.168.10.254"})
        self.assertIsNone(changed["last_sample"])
        self.assertFalse(changed["is_gateway"])
        self.assertFalse(self.storage.record_sample(active, 13, "ok", 8))
        self.assertTrue(self.storage.archive_target(target_id))
        self.assertFalse(self.storage.record_sample(changed, 14, "ok", 8))

        self.storage.close()
        self.storage.initialize()
        self.assertEqual(self.storage.targets(), [])
        self.assertEqual(self.storage.targets(include_archived=True)[0]["id"], target_id)
        history = self.storage.history(target_id, 0, 20)
        self.assertEqual(history["stats"]["latency_ms"], 5)
        self.assertEqual(history["stats"]["received"], 2)
        self.assertIsNone(history["stats"]["jitter_ms"])

    def test_outage_errors_retention_and_recovery(self):
        target = self.storage.create_target(self.target_data)
        target_id = target["id"]
        outcomes = ["timeout", "timeout", "error", "timeout", "timeout", "timeout", "error"]
        for timestamp, status in enumerate(outcomes, 1):
            self.storage.record_sample(target, timestamp, status, None)

        history = self.storage.history(target_id, 1, 7)
        self.assertEqual(history["outages"], [{"started_at": 4, "ended_at": None, "ended_reason": None}])
        self.assertEqual(history["stats"]["loss_pct"], 100)
        self.assertEqual(history["stats"]["errors"], 2)
        self.storage.prune(7)
        surviving = self.storage.history(target_id, 0, 10)
        self.assertEqual(surviving["outages_total"], 1)
        self.assertEqual(surviving["stats"]["sent"], 0)
        self.assertIsNone(surviving["stats"]["loss_pct"])
        self.assertEqual([point["timestamp"] for point in surviving["points"]], [7])

        self.storage.record_sample(target, 8, "ok", 7)
        history = self.storage.history(target_id, 7, 9)
        self.assertEqual(history["outages"], [{"started_at": 4, "ended_at": 8, "ended_reason": "recovered"}])
        self.storage.prune(9)
        self.assertEqual(self.storage.history(target_id, 0, 10)["outages_total"], 0)

    def test_outage_log_returns_most_recent_events_with_exact_total(self):
        target = self.storage.create_target(self.target_data)
        for i in range(MAX_HISTORY_OUTAGES + 1):
            for offset in range(3):
                self.storage.record_sample(target, i * 4 + offset, "timeout", None)
            self.storage.record_sample(target, i * 4 + 3, "ok", 4)

        history = self.storage.history(target["id"], 0, 5 + MAX_HISTORY_OUTAGES * 4)
        self.assertEqual(history["outages_total"], MAX_HISTORY_OUTAGES + 1)
        self.assertEqual(len(history["outages"]), MAX_HISTORY_OUTAGES)
        self.assertEqual(history["outages"][0]["started_at"], MAX_HISTORY_OUTAGES * 4)
        self.assertEqual(history["outages"][-1]["started_at"], 4)

    def test_history_includes_exact_bucket_boundaries_once(self):
        target = self.storage.create_target(self.target_data)
        start = 1_700_000_000.123456
        span = 2 * MAX_CHART_POINTS
        for i in range(span + 1):
            self.storage.record_sample(target, start + i, "ok", 10)
        history = self.storage.history(target["id"], start, start + span)
        points = history["points"]
        self.assertEqual(len(points), MAX_CHART_POINTS)
        self.assertEqual(points[-1]["timestamp"], start + span)
        self.assertEqual(history["stats"]["received"], span + 1)

    def test_export_batches_handle_equal_times_and_freeze_new_inserts(self):
        target = self.storage.create_target(self.target_data)
        sample_count = EXPORT_BATCH_SIZE * 2 + 10
        for i in range(sample_count):
            self.storage.record_sample(target, i // 100, "ok", i)

        export = self.storage.export_samples(target["id"], 0, sample_count)
        self.assertEqual(next(export)["latency_ms"], 0)
        self.storage.record_sample(target, sample_count, "ok", sample_count)
        self.assertEqual([row["latency_ms"] for row in export], list(range(1, sample_count)))

    def test_target_limit_is_atomic_across_writers(self):
        other = Storage(self.path)
        other.initialize()
        self.addCleanup(other.close)

        def add_target(index):
            writer = other if index % 2 else self.storage
            try:
                writer.create_target({**self.target_data, "name": f"Target {index}"})
            except TargetLimitError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=8) as pool:
            added = list(pool.map(add_target, range(MAX_TARGETS + 10)))
        self.assertEqual(sum(added), MAX_TARGETS)

        target_id = self.storage.targets()[0]["id"]
        self.assertTrue(self.storage.archive_target(target_id))
        self.assertTrue(add_target(MAX_TARGETS + 10))
        self.assertEqual(len(self.storage.targets()), MAX_TARGETS)
