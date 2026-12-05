# Contributing to LagWatch

Search the existing issues before opening one. For a bug report, include the LagWatch version, operating system, CPU architecture, deployment method and steps to reproduce it. Redact private hostnames, IP addresses, logs and measurement data as needed. Use the private channel in [SECURITY.md](SECURITY.md) for security issues.

## Local setup

Use Python 3.11 or newer. Install `iputils-ping` on Linux to collect measurements.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
python -m lagwatch
```

Open `http://127.0.0.1:8765`, add `127.0.0.1` as a target and confirm real readings appear. The unit and API tests use isolated temporary databases and injected test probes where deterministic timing matters.

For a real ICMP test in a disposable Compose project, use a free port and remove the test volume afterwards.

```sh
export LAGWATCH_PORT=18765
docker compose -p lagwatch-test up --build -d --wait
python scripts/smoke-docker.py
docker compose -p lagwatch-test down --volumes
```

## Pull requests

Create a branch from `main` and keep the change focused. Include tests for behavior that changes. For interface changes, check both themes, both languages, narrow screens and keyboard operation. Keep browser assets local. Describe what changed, how you verified it and which checks remain pending. Update both readmes and the changelog when user-facing behavior changes.

Code and documentation contributions use the project's [MIT license](LICENSE).
