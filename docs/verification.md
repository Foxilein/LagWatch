# LagWatch 0.1.0 verification

The application starts with an empty target list. Normal operation records real Linux ICMP results. Automated tests use isolated temporary databases and controlled outcomes for failures that need to be repeatable.

## Completed checks

| Check | Result | Coverage |
| --- | --- | --- |
| Python 3.12 on Linux AMD64 | 22 tests passed | API, target lifecycle and validation, gateway parsing, scheduler cadence and concurrency, loss and error classification, outage and recovery, history filters, retention, restart persistence and CSV export |
| AMD64 Docker image and Compose | Passed | Image build, non-root service, HTTP health and default loopback binding |
| Real ICMP in the AMD64 container | Passed | Two or more replies from `127.0.0.1`, latency and jitter recorded, zero packet loss and zero probe errors, raw CSV rows. Used bridge networking and a container-local ICMP socket group setting on the verification host's rootless daemon. |
| Real ICMP outage and recovery | Passed | Two isolated Docker containers. LagWatch collected baseline replies, recorded an outage after three lost probes when the peer stopped and closed the event after the peer restarted. No external traffic or simulated probe results. |
| SQLite persistence and backup in Docker | Passed | Compose stop and start preserved archived measurements. The documented online backup returned `ok` from SQLite's integrity check. |
| Chromium dashboard integration | Passed | Desktop, tablet and mobile at 1440, 768, 390 and 320 px. Verified both languages and theme persistence, target setup and editing, archive, actual gateway detection, activity, live polling, time filters and CSV download. Historical data fixtures stayed in an isolated test database. Chromium reported no script errors or external page requests. |
| Chromium chart checks | Passed | Pointer and keyboard inspection, metric toggles, German number formatting, mobile resize, missing data gaps and the empty state |
| Chromium device-to-LagWatch HTTP probe | Passed | Twelve actual same-origin HTTP 204 requests, RTT and jitter results, and no server measurement writes. A separate local test checked failure counting and cancellation. |

Run the Python suite with:

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

The CI container smoke test runs against a fresh Compose instance on each architecture:

```sh
docker compose up --build -d --wait
python scripts/smoke-docker.py
```

## Limitations of this verification

- The cloud daemon uses rootless Docker. Its host namespace rejects ICMP for the container user in the default host-network topology. Compose health and the loopback binding were observable there. Real ICMP was verified using the isolated bridge configuration described above.
- An ARM64 image build was attempted on the AMD64 verification host and could not execute ARM64 binaries without emulation. Native ARM64 container builds and smoke tests are configured in GitHub Actions. This session did not verify GitHub Actions execution, Python 3.11 or 3.13, the default rootful host-network ICMP path, or a physical Raspberry Pi or CasaOS installation.
- The outage test stopped and restarted an isolated container. No physical network link was disconnected.

## Reproduce the rootless bridge smoke test

With a recent Docker Compose plugin, save the following as a temporary `bridge-test.yaml`. The bridge gateway belongs to the container's network. It will differ from the host gateway.

```yaml
services:
  lagwatch:
    network_mode: !reset null
    environment:
      LAGWATCH_HOST: 0.0.0.0
    ports:
      - "127.0.0.1:18766:18766"
    sysctls:
      net.ipv4.ping_group_range: "10001 10001"
```

From the repository, run the smoke test in a disposable Compose project. The last command removes its test data.

```sh
export LAGWATCH_PORT=18766
docker compose -p lagwatch-test -f compose.yaml -f bridge-test.yaml up --build -d --wait
python scripts/smoke-docker.py
docker compose -p lagwatch-test -f compose.yaml -f bridge-test.yaml down --volumes
```
