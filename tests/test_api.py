"""Functional API checks using a temporary SQLite database."""

import asyncio
import csv
import tempfile
import time
import unittest
from io import StringIO
from pathlib import Path

from fastapi.testclient import TestClient

from lagwatch.api import Settings, create_app
from lagwatch.storage import Storage


async def parked_probe(_host):
    # API storage fixtures supply their own samples. Cancel this probe at shutdown.
    await asyncio.Future()


class APITests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.db = Path(directory) / "lagwatch.sqlite3"
        self.settings = Settings(database=self.db, trusted_hosts=("lagwatch.internal",))
        self.client = self.enterContext(TestClient(
            create_app(self.settings, probe=parked_probe, gateway=lambda: "192.168.10.1"),
            base_url="http://localhost:8765",
        ))

    def add_target(self, **overrides):
        data = {"name": "Living room", "host": "LocalHost", "interval_seconds": 2, "enabled": False}
        response = self.client.post("/api/targets", json={**data, **overrides})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_dashboard_health_and_gateway(self):
        self.assertEqual(self.client.get("/api/health").json(), {"status": "ok", "version": "0.2.0"})
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("LagWatch", page.text)
        logo = self.client.get("/static/logo.svg")
        self.assertEqual(logo.status_code, 200)
        self.assertIn("image/svg+xml", logo.headers["content-type"])
        self.assertEqual(self.client.get("/api/gateway").json(), {"host": "192.168.10.1"})
        gateway = self.add_target(host="192.168.10.1", is_gateway=True)
        self.assertTrue(gateway["is_gateway"])
        invalid = self.client.post("/api/targets", json={
            "name": "Wrong gateway", "host": "192.168.10.2", "enabled": False, "is_gateway": True,
        })
        self.assertEqual(invalid.status_code, 409)

    def test_validate_target_ranges_and_ids(self):
        for data in (
            {"name": "bad", "host": "--help"},
            {"name": "bad", "host": "http://192.168.10.1"},
            {"name": "bad", "host": "example.org;id"},
            {"name": "bad", "host": "localhost", "interval_seconds": 0},
            {"name": "bad", "host": "localhost", "interval_seconds": 301},
            {"name": "bad", "host": "localhost", "interval_seconds": "2"},
            {"name": "bad", "host": "localhost", "enabled": "true"},
            {"name": "bad", "host": "localhost", "command": "ping"},
        ):
            with self.subTest(data=data):
                self.assertEqual(self.client.post("/api/targets", json=data).status_code, 422)
        target = self.add_target()
        path = f"/api/targets/{target['id']}/history"
        for query in ("start=20&end=10", "start=0&end=99999999", "end=nan", "end=inf"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(f"{path}?{query}").status_code, 422)
        self.assertEqual(self.client.get("/api/targets/999/history").status_code, 404)
        self.assertEqual(self.client.get("/api/targets/9223372036854775808/history").status_code, 422)
        malformed = self.client.post(
            "/api/targets", content='{"name":"a","host":"localhost","interval_seconds":NaN}',
            headers={"content-type": "application/json"},
        )
        self.assertEqual(malformed.status_code, 422)

    def test_crud_and_archive(self):
        item = self.add_target()
        self.assertEqual(item["host"], "localhost")
        self.assertIsNone(item["last_sample"])
        self.assertNotIn("revision", item)
        path = f"/api/targets/{item['id']}"
        update = self.client.put(path, json={
            "name": "Desk", "host": "::1", "interval_seconds": 45, "enabled": False,
        })
        self.assertEqual(update.status_code, 200)
        self.assertEqual(update.json()["interval_seconds"], 45)
        self.assertEqual(self.client.get("/api/targets").json()["targets"][0]["host"], "::1")
        self.assertEqual(self.client.delete(path).status_code, 204)
        self.assertEqual(self.client.delete(path).status_code, 404)
        self.assertEqual(self.client.get("/api/targets").json()["targets"], [])
        archived = self.client.get("/api/targets?include_archived=true").json()["targets"][0]
        self.assertTrue(archived["archived"])
        self.assertEqual(self.client.get(f"{path}/history").status_code, 200)

    def test_spike_threshold_accepts_numbers_and_preserves_legacy_updates(self):
        target = self.add_target(spike_threshold_ms=12.5)
        path = f"/api/targets/{target['id']}"
        old_fields = {"name": "Renamed", "host": "localhost", "interval_seconds": 2, "enabled": False}
        legacy = self.client.put(path, json=old_fields)
        self.assertEqual(legacy.status_code, 200)
        self.assertEqual(legacy.json()["spike_threshold_ms"], 12.5)
        for invalid in (False, "40", 0.9, 60000.1):
            with self.subTest(invalid=invalid):
                response = self.client.put(path, json={**old_fields, "spike_threshold_ms": invalid})
                self.assertEqual(response.status_code, 422)
        for threshold in (1, 60000, None):
            response = self.client.put(path, json={**old_fields, "spike_threshold_ms": threshold})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["spike_threshold_ms"], threshold)

    def test_pwa_resources_are_same_origin(self):
        page = self.client.get("/")
        self.assertIn("manifest-src 'self'", page.headers["content-security-policy"])
        self.assertIn("worker-src 'self'", page.headers["content-security-policy"])
        self.assertIn('href="/manifest.webmanifest"', page.text)
        manifest = self.client.get("/manifest.webmanifest")
        self.assertEqual(manifest.status_code, 200)
        self.assertEqual(manifest.headers["content-type"], "application/manifest+json")
        self.assertEqual(manifest.json()["display"], "standalone")
        for icon in manifest.json()["icons"]:
            self.assertTrue(icon["src"].startswith("/static/"))
            response = self.client.get(icon["src"])
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.headers["content-type"].startswith("image/"))
        worker = self.client.get("/sw.js")
        self.assertEqual(worker.status_code, 200)
        self.assertTrue(worker.headers["content-type"].startswith("text/javascript"))
        self.assertEqual(worker.headers["cache-control"], "no-store")

    def test_browser_probe_and_http_protections(self):
        response = self.client.get("/api/browser-probe")
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn("connect-src 'self'", response.headers["content-security-policy"])
        for headers in (
            {"origin": "http://host.invalid", "sec-fetch-site": "cross-site"},
            {"origin": "http://localhost:9999"},
            {"origin": "null"},
        ):
            self.assertEqual(self.client.get("/api/targets", headers=headers).status_code, 403)
        self.assertEqual(self.client.get("/api/targets", headers={"host": "untrusted.test"}).status_code, 400)
        self.assertEqual(self.client.get("/api/targets", headers={"host": "lagwatch.internal"}).status_code, 200)
        self.assertEqual(self.client.post("/api/targets", data={"name": "a"}).status_code, 415)
        self.assertEqual(self.client.get("/api/targets").json()["targets"], [])

    def test_data_history_and_csv(self):
        now = int(time.time())
        # Seed measured outcomes through the same persistence boundary used by the scheduler.
        writer = Storage(self.db)
        writer.initialize()
        self.addCleanup(writer.close)
        target = writer.create_target({
            "name": "Archive fixture", "host": "127.0.0.1", "interval_seconds": 2, "enabled": True,
            "spike_threshold_ms": 14,
        })
        samples = [("ok", 10), ("ok", 14), ("timeout", None), ("timeout", None),
                   ("timeout", None), ("error", None), ("ok", 20)]
        for idx, (status, latency) in enumerate(samples):
            self.assertTrue(writer.record_sample(target, now - 80 + idx * 2, status, latency))
        target_id = target["id"]
        path = f"/api/targets/{target_id}"
        self.assertEqual(self.client.delete(path).status_code, 204)
        history = self.client.get(f"{path}/history?start={now - 100}&end={now}").json()
        self.assertAlmostEqual(history["stats"]["latency_ms"], 44 / 3)
        self.assertEqual(history["stats"]["jitter_ms"], 4)
        self.assertEqual(history["stats"]["loss_pct"], 50)
        self.assertEqual(history["stats"]["sent"], 6)
        self.assertEqual(history["stats"]["errors"], 1)
        for label, expected in (("min", 10), ("max", 20), ("p95", 20), ("p99", 20)):
            self.assertEqual(history["stats"][f"latency_{label}_ms"], expected)
        self.assertEqual(history["outages"][0]["started_at"], now - 76)
        self.assertEqual(history["outages"][0]["ended_at"], now - 68)
        activity = self.client.get(f"/api/outages?start={now - 100}&end={now}").json()
        self.assertEqual(activity["outages_total"], 1)
        self.assertEqual(activity["outages"][0], {**history["outages"][0], "target_id": target_id})
        empty_activity = self.client.get(f"/api/outages?start={now - 67}&end={now}").json()
        self.assertEqual(empty_activity, {"outages": [], "outages_total": 0})

        spikes = self.client.get(f"/api/spikes?start={now - 100}&end={now}").json()
        self.assertEqual(spikes, {"spikes_total": 2, "spikes": [
            {"target_id": target_id, "timestamp": now - 68, "latency_ms": 20, "threshold_ms": 14},
            {"target_id": target_id, "timestamp": now - 78, "latency_ms": 14, "threshold_ms": 14},
        ]})
        filtered_spikes = self.client.get(
            f"/api/spikes?target_id={target_id}&start={now - 80}&end={now - 70}",
        ).json()
        self.assertEqual(filtered_spikes["spikes"], spikes["spikes"][1:])
        self.assertEqual(self.client.get("/api/spikes?target_id=999").status_code, 404)
        series = self.client.get(
            f"{path}/history?start={now - 100}&end={now}&series_only=true",
        ).json()
        self.assertEqual(series, {"points": history["points"], "bucket_seconds": history["bucket_seconds"]})
        partial = self.client.get(f"{path}/history?start={now - 77}&end={now - 70}").json()
        self.assertEqual(partial["stats"]["loss_pct"], 100)
        self.assertEqual(partial["stats"]["received"], 0)
        self.assertIsNone(partial["stats"]["latency_ms"])
        exported = self.client.get(f"{path}/export.csv?start={now - 100}&end={now}")
        self.assertEqual(exported.status_code, 200)
        self.assertIn(f"lagwatch-{target_id}.csv", exported.headers["content-disposition"])
        rows = list(csv.DictReader(StringIO(exported.text)))
        self.assertEqual([row["status"] for row in rows], [sample[0] for sample in samples])
        self.assertTrue(rows[0]["timestamp_utc"].endswith("+00:00"))
        self.assertEqual(rows[1]["jitter_ms"], "4.0")


if __name__ == "__main__":
    unittest.main()
