"""Exercise the API and real loopback ICMP in an empty Compose instance."""

import csv
import json
import os
import time
from urllib.request import ProxyHandler, Request, build_opener


def main():
    port = os.environ.get("LAGWATCH_PORT", "8765")
    base_url = f"http://127.0.0.1:{port}"
    opener = build_opener(ProxyHandler({}))

    def call(path, *, data=None, method=None):
        request = Request(
            base_url + path,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json"} if data is not None else {},
            method=method,
        )
        with opener.open(request, timeout=5) as response:
            return response.status, response.read()

    status, body = call("/api/health")
    health = json.loads(body)
    assert status == 200 and health["status"] == "ok"
    expected_version = os.environ.get("LAGWATCH_EXPECTED_VERSION")
    if expected_version:
        assert health["version"] == expected_version

    status, body = call("/manifest.webmanifest")
    assert status == 200 and json.loads(body)["display"] == "standalone"
    status, body = call("/sw.js")
    assert status == 200 and b"lagwatch-shell-" in body

    status, _ = call("/api/browser-probe")
    assert status == 204

    start = int(time.time()) - 1
    status, body = call(
        "/api/targets",
        data={"name": "Docker loopback", "host": "127.0.0.1", "interval_seconds": 1},
    )
    assert status == 201
    target_url = f"/api/targets/{json.loads(body)['id']}"

    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            time_filter = f"?start={start}&end={time.time()}"
            _, body = call(target_url + "/history" + time_filter)
            stats = json.loads(body)["stats"]
            if stats["received"] >= 2:
                break
            time.sleep(0.25)
        else:
            raise AssertionError(f"Expected two real ICMP replies, got {stats}")

        assert stats["latency_ms"] >= 0
        assert stats["jitter_ms"] >= 0
        assert stats["loss_pct"] == 0
        assert stats["errors"] == 0

        status, body = call(target_url + "/export.csv" + time_filter)
        rows = list(csv.DictReader(body.decode().splitlines()))
        assert status == 200 and len(rows) >= 2
        assert all(row["status"] == "ok" and row["latency_ms"] for row in rows)
    finally:
        call(target_url, method="DELETE")

    print(f"HTTP, real loopback ICMP and CSV passed. Measurements: {stats}")


if __name__ == "__main__":
    main()
