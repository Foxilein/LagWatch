"""SQLite persistence for targets, measurements, outages, and latency spikes."""

import math
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from threading import Lock


MAX_TARGETS = 32
MAX_CHART_POINTS = 720
MAX_HISTORY_OUTAGES = 500
MAX_SPIKES = 500
EXPORT_BATCH_SIZE = 1_000
PRUNE_BATCH_SIZE = 5_000

SCHEMA = """
CREATE TABLE IF NOT EXISTS targets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    host TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL,
    enabled INTEGER NOT NULL,
    is_gateway INTEGER NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    archived INTEGER NOT NULL DEFAULT 0,
    spike_threshold_ms REAL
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
CREATE TABLE IF NOT EXISTS spikes (
    sample_id INTEGER PRIMARY KEY REFERENCES samples(id) ON DELETE CASCADE,
    target_id INTEGER NOT NULL REFERENCES targets(id),
    timestamp REAL NOT NULL,
    latency_ms REAL NOT NULL,
    threshold_ms REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS spikes_time ON spikes(timestamp);
CREATE INDEX IF NOT EXISTS spikes_target_time ON spikes(target_id, timestamp);
"""

TARGET_QUERY = """
SELECT t.*, s.timestamp, s.status, s.latency_ms
FROM targets AS t
LEFT JOIN samples AS s ON s.id = (
    SELECT id FROM samples
    WHERE target_id = t.id AND revision = t.revision
    ORDER BY id DESC LIMIT 1
)
"""

BUCKET_QUERY = """
SELECT MAX(timestamp) AS timestamp, SUM(latency_ms) AS latency_sum,
       COUNT(latency_ms) AS received, MIN(latency_ms) AS latency_min,
       MAX(latency_ms) AS latency_max, SUM(jitter_ms) AS jitter_sum,
       COUNT(jitter_ms) AS jitter_count,
       COUNT(CASE WHEN status = 'timeout' THEN 1 END) AS lost,
       COUNT(CASE WHEN status = 'error' THEN 1 END) AS errors
FROM samples
WHERE target_id = ? AND timestamp >= ? AND timestamp
"""

OUTAGE_FILTER = """
FROM outages
WHERE started_at <= ? AND (ended_at IS NULL OR ended_at >= ?)
"""


def _target(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    target = dict(row)
    sample = {key: target.pop(key) for key in ("timestamp", "status", "latency_ms")}
    target["last_sample"] = sample if sample["timestamp"] is not None else None
    for key in ("enabled", "is_gateway", "archived"):
        target[key] = bool(target[key])
    return target


def _average(total: float, count: int) -> float | None:
    return total / count if count else None


def _loss_pct(lost: int, received: int) -> float | None:
    sent = lost + received
    return 100 * lost / sent if sent else None


def _latency_percentiles(
    db: sqlite3.Connection, target_id: int, start: float, end: float,
    received: int, minimum: float | None, maximum: float | None,
) -> tuple[float | None, float | None]:
    if minimum == maximum:
        return maximum, maximum
    # Nearest rank is ceil(n * p / 100) in ascending order. Counting from
    # the top retains only the highest floor(0.05 * n) + 1 values.
    p95_offset = received * 5 // 100
    p99_offset = received // 100
    if p95_offset == 0:
        return maximum, maximum
    row = db.execute(
        """
        WITH highest AS (
            SELECT latency_ms FROM samples
            WHERE target_id = ? AND timestamp BETWEEN ? AND ? AND latency_ms IS NOT NULL
            ORDER BY latency_ms DESC LIMIT ?
        )
        SELECT MIN(latency_ms) AS p95,
               (SELECT latency_ms FROM highest ORDER BY latency_ms DESC LIMIT 1 OFFSET ?) AS p99
        FROM highest
        """,
        (target_id, start, end, p95_offset + 1, p99_offset),
    ).fetchone()
    return row["p95"], row["p99"]


class Storage:
    """Keep a single serialized writer and give readers independent snapshots."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._write_lock = Lock()
        self._writer: sqlite3.Connection | None = None

    def _connect(self, *, write: bool = False) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5, check_same_thread=not write)
        db.row_factory = sqlite3.Row
        if write:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=NORMAL")
        else:
            db.execute("PRAGMA query_only=ON")
        return db

    def initialize(self) -> None:
        with self._write_lock:
            if self._writer is not None:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = self._connect(write=True)
            try:
                db.execute("PRAGMA journal_mode=WAL")
                db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
                columns = {row["name"] for row in db.execute("PRAGMA table_info(targets)")}
                if "spike_threshold_ms" not in columns:
                    db.execute("ALTER TABLE targets ADD COLUMN spike_threshold_ms REAL")
                db.commit()
            except BaseException:
                db.close()
                raise
            self._writer = db

    def close(self) -> None:
        with self._write_lock:
            if self._writer is not None:
                self._writer.close()
                self._writer = None

    @property
    def _write_db(self) -> sqlite3.Connection:
        if self._writer is None:
            raise RuntimeError("Storage has not been initialized")
        return self._writer

    def targets(self, *, include_archived: bool = False) -> list[dict]:
        where = "" if include_archived else "WHERE t.archived = 0"
        with closing(self._connect()) as db:
            return [_target(row) for row in db.execute(f"{TARGET_QUERY} {where} ORDER BY t.id")]

    def get_target(self, target_id: int) -> dict | None:
        with closing(self._connect()) as db:
            return self._get_target(db, target_id)

    def _get_target(self, db: sqlite3.Connection, target_id: int) -> dict | None:
        row = db.execute(f"{TARGET_QUERY} WHERE t.id = ?", (target_id,)).fetchone()
        return _target(row)

    def create_target(self, data: dict) -> dict:
        with self._write_lock, self._write_db as db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute("SELECT COUNT(*) FROM targets WHERE archived = 0").fetchone()[0]
            if count >= MAX_TARGETS:
                raise TargetLimitError(f"LagWatch supports up to {MAX_TARGETS} targets")
            cursor = db.execute(
                """
                INSERT INTO targets(name, host, interval_seconds, enabled, is_gateway, spike_threshold_ms)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    data["name"],
                    data["host"],
                    data["interval_seconds"],
                    data["enabled"],
                    data.get("is_gateway", False),
                    data.get("spike_threshold_ms"),
                ),
            )
            return self._get_target(db, cursor.lastrowid)

    def update_target(self, target_id: int, data: dict) -> dict | None:
        with self._write_lock, self._write_db as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._get_target(db, target_id)
            if current is None or current["archived"]:
                return None
            host_changed = current["host"] != data["host"]
            state_changed = current["enabled"] != data["enabled"]
            revision = current["revision"] + int(host_changed or state_changed)
            gateway = data.get("is_gateway", current["is_gateway"] and not host_changed)
            spike_threshold = data.get("spike_threshold_ms", current["spike_threshold_ms"])
            if host_changed or state_changed:
                reason = "changed" if host_changed else "disabled"
                self._end_outage(db, target_id, time.time(), reason)
            db.execute(
                """
                UPDATE targets SET name = ?, host = ?, interval_seconds = ?, enabled = ?,
                                   is_gateway = ?, revision = ?, spike_threshold_ms = ? WHERE id = ?
                """,
                (
                    data["name"],
                    data["host"],
                    data["interval_seconds"],
                    data["enabled"],
                    gateway,
                    revision,
                    spike_threshold,
                    target_id,
                ),
            )
            return self._get_target(db, target_id)

    def archive_target(self, target_id: int) -> bool:
        with self._write_lock, self._write_db as db:
            cursor = db.execute(
                "UPDATE targets SET archived = 1, enabled = 0 WHERE id = ? AND archived = 0",
                (target_id,),
            )
            if cursor.rowcount == 0:
                return False
            self._end_outage(db, target_id, time.time(), "archived")
            return True

    def record_sample(
        self,
        target: dict,
        timestamp: float,
        status: str,
        latency_ms: float | None,
    ) -> bool:
        target_id = target["id"]
        revision = target["revision"]
        with self._write_lock:
            if self._writer is None:
                return False
            with self._writer as db:
                db.execute("BEGIN IMMEDIATE")
                current = db.execute(
                    "SELECT revision, enabled, archived, spike_threshold_ms FROM targets WHERE id = ?",
                    (target_id,),
                ).fetchone()
                if current is None or current["revision"] != revision or not current["enabled"] or current["archived"]:
                    return False
                previous = db.execute(
                    """
                    SELECT timestamp, status, latency_ms FROM samples
                    WHERE target_id = ? AND revision = ? ORDER BY id DESC LIMIT 2
                    """,
                    (target_id, revision),
                ).fetchall()
                jitter = None
                if status == "ok" and previous and previous[0]["status"] == "ok":
                    jitter = abs(latency_ms - previous[0]["latency_ms"])
                sample = db.execute(
                    """
                    INSERT INTO samples(target_id, revision, timestamp, status, latency_ms, jitter_ms)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (target_id, revision, timestamp, status, latency_ms, jitter),
                )
                if status == "ok":
                    threshold = current["spike_threshold_ms"]
                    if threshold is not None and latency_ms >= threshold:
                        db.execute(
                            """
                            INSERT INTO spikes(sample_id, target_id, timestamp, latency_ms, threshold_ms)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (sample.lastrowid, target_id, timestamp, latency_ms, threshold),
                        )
                    self._end_outage(db, target_id, timestamp, "recovered")
                if status == "timeout" and len(previous) == 2 and all(r["status"] == "timeout" for r in previous):
                    db.execute(
                        """
                        INSERT INTO outages(target_id, started_at) VALUES (?, ?)
                        ON CONFLICT(target_id) WHERE ended_at IS NULL DO NOTHING
                        """,
                        (target_id, previous[1]["timestamp"]),
                    )
                return True

    def _end_outage(
        self, db: sqlite3.Connection, target_id: int, timestamp: float, reason: str
    ) -> None:
        db.execute(
            """
            UPDATE outages SET ended_at = MAX(started_at, ?), ended_reason = ?
            WHERE target_id = ? AND ended_at IS NULL
            """,
            (timestamp, reason, target_id),
        )

    def history(self, target_id: int, start: float, end: float, *, series_only: bool = False) -> dict:
        width = max(1, math.ceil((end - start) / MAX_CHART_POINTS))
        bucket_count = max(1, math.ceil((end - start) / width))
        points = []
        latency_sum = jitter_sum = 0.0
        latency_min = latency_max = None
        received = lost = errors = jitter_count = 0
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            for index in range(bucket_count):
                lower = start + index * width
                # The final bucket includes the endpoint without overlapping other buckets.
                if index + 1 == bucket_count:
                    query, upper = BUCKET_QUERY + " <= ?", end
                else:
                    query, upper = BUCKET_QUERY + " < ?", start + (index + 1) * width
                bucket = db.execute(query, (target_id, lower, upper)).fetchone()
                if bucket["timestamp"] is None:
                    continue
                bucket_latency = bucket["latency_sum"] or 0
                bucket_jitter = bucket["jitter_sum"] or 0
                points.append(
                    {
                        "timestamp": bucket["timestamp"],
                        "latency_ms": _average(bucket_latency, bucket["received"]),
                        "jitter_ms": _average(bucket_jitter, bucket["jitter_count"]),
                        "loss_pct": _loss_pct(bucket["lost"], bucket["received"]),
                    }
                )
                if series_only:
                    continue
                latency_sum += bucket_latency
                jitter_sum += bucket_jitter
                if bucket["received"]:
                    low, high = bucket["latency_min"], bucket["latency_max"]
                    latency_min = low if latency_min is None else min(latency_min, low)
                    latency_max = high if latency_max is None else max(latency_max, high)
                received += bucket["received"]
                jitter_count += bucket["jitter_count"]
                lost += bucket["lost"]
                errors += bucket["errors"]
            if series_only:
                return {"points": points, "bucket_seconds": width}
            latency_p95, latency_p99 = _latency_percentiles(
                db, target_id, start, end, received, latency_min, latency_max,
            )
            outages = self._outage_results(db, start, end, target_id)
        return {
            "points": points,
            "stats": {
                "latency_ms": _average(latency_sum, received),
                "latency_min_ms": latency_min,
                "latency_max_ms": latency_max,
                "latency_p95_ms": latency_p95,
                "latency_p99_ms": latency_p99,
                "jitter_ms": _average(jitter_sum, jitter_count),
                "loss_pct": _loss_pct(lost, received),
                "sent": lost + received,
                "received": received,
                "errors": errors,
            },
            **outages,
            "bucket_seconds": width,
        }

    def _outage_results(
        self, db: sqlite3.Connection, start: float, end: float, target_id: int | None = None,
    ) -> dict:
        columns = "started_at, ended_at, ended_reason"
        filter_sql, parameters = OUTAGE_FILTER, (end, start)
        if target_id is None:
            columns = "target_id, " + columns
        else:
            filter_sql += " AND target_id = ?"
            parameters += (target_id,)
        rows = db.execute(
            f"SELECT {columns} {filter_sql} ORDER BY started_at DESC, id DESC LIMIT ?",
            (*parameters, MAX_HISTORY_OUTAGES),
        ).fetchall()
        total = len(rows)
        if total == MAX_HISTORY_OUTAGES:
            total = db.execute("SELECT COUNT(*) " + filter_sql, parameters).fetchone()[0]
        return {"outages": [dict(row) for row in rows], "outages_total": total}

    def outages(self, start: float, end: float) -> dict:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            return self._outage_results(db, start, end)

    def spikes(self, start: float, end: float, target_id: int | None = None) -> dict:
        filter_sql = "FROM spikes WHERE timestamp BETWEEN ? AND ?"
        parameters = (start, end)
        if target_id is not None:
            filter_sql += " AND target_id = ?"
            parameters += (target_id,)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            rows = db.execute(
                f"""
                SELECT target_id, timestamp, latency_ms, threshold_ms {filter_sql}
                ORDER BY timestamp DESC, sample_id DESC LIMIT ?
                """,
                (*parameters, MAX_SPIKES),
            ).fetchall()
            total = len(rows)
            if total == MAX_SPIKES:
                total = db.execute("SELECT COUNT(*) " + filter_sql, parameters).fetchone()[0]
            return {"spikes": [dict(row) for row in rows], "spikes_total": total}

    def export_samples(self, target_id: int, start: float, end: float) -> Iterator[dict]:
        # A watermark keeps new inserts outside a running export. Each batch closes its
        # read transaction before yielding, so a slow download does not pin the WAL.
        with closing(self._connect()) as db:
            max_id = db.execute("SELECT MAX(id) FROM samples").fetchone()[0]
        after_time, after_id = start, 0
        while max_id is not None:
            with closing(self._connect()) as db:
                rows = db.execute(
                    """
                    SELECT id, timestamp, status, latency_ms, jitter_ms FROM samples
                    WHERE target_id = ? AND (timestamp, id) > (?, ?)
                        AND timestamp <= ? AND id <= ?
                    ORDER BY timestamp, id LIMIT ?
                    """,
                    (target_id, after_time, after_id, end, max_id, EXPORT_BATCH_SIZE),
                ).fetchall()
            if not rows:
                break
            after_time, after_id = rows[-1]["timestamp"], rows[-1]["id"]
            for row in rows:
                sample = dict(row)
                del sample["id"]
                yield sample

    def prune(self, before: float) -> None:
        for table, field in (("samples", "timestamp"), ("outages", "ended_at")):
            while True:
                with self._write_lock:
                    if self._writer is None:
                        return
                    with self._writer as db:
                        result = db.execute(
                            f"""
                            DELETE FROM {table} WHERE id IN (
                                SELECT id FROM {table} WHERE {field} < ?
                                ORDER BY {field} LIMIT ?
                            )
                            """,
                            (before, PRUNE_BATCH_SIZE),
                        )
                if result.rowcount < PRUNE_BATCH_SIZE:
                    break


class TargetLimitError(ValueError):
    """The configured number of active targets has reached its limit."""
