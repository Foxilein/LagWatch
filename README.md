<p align="center">
  <img src="lagwatch/static/logo.svg" width="70" height="70" alt="">
</p>

<h1 align="center">LagWatch</h1>

<p align="center">Self-hosted network monitoring for gaming, cloud gaming, PS Remote Play and streaming.</p>

<p align="center"><a href="README.de.md">Deutsch</a> · <a href="CHANGELOG.md">Changelog</a> · <a href="ROADMAP.md">Roadmap</a></p>

LagWatch continuously measures the network path from your server to the destinations you choose. Its dashboard shows when latency spikes, packets are lost, or a destination stops responding. It runs on Linux with Python, FastAPI and SQLite. The dashboard assets and measurement data are served from your own machine.

## What you can do

- Monitor your router, a game server or any other permitted ICMP destination using individually configurable intervals from 1 to 300 seconds.
- View live latency, jitter and packet loss, with interactive charts and time-filtered history.
- Identify your default gateway and add it as a target from the dashboard.
- Review detected outages and export raw measurements to CSV.
- Run an optional test of the HTTP connection from your current phone, tablet or computer to LagWatch. The test stays separate from the server's ICMP measurements.
- Switch between English and German and between dark and light themes.

LagWatch requires no account and sends no telemetry. Normal operation uses actual measurements from your network and the targets you configure.

## Install with Docker Compose

Use a 64-bit Debian or Raspberry Pi OS host, a Linux server, or the Linux machine running CasaOS. `uname -m` should report `x86_64` or `aarch64`. A Raspberry Pi with a 32-bit OS needs a 64-bit OS installation for this container.

1. Install Git if needed.

   ```sh
   sudo apt update
   sudo apt install git
   ```

2. Check that Docker and the Compose plugin work. On CasaOS, run these commands from a terminal on the CasaOS host, for example over SSH. If your account needs elevated Docker access, use `sudo docker` for the Docker commands in this guide.

   ```sh
   docker version
   docker compose version
   ```

   If either command is missing, follow Docker's instructions for your distribution and include the Compose plugin. [Docker Engine on Debian](https://docs.docker.com/engine/install/debian/) · [Docker Engine on Raspberry Pi OS](https://docs.docker.com/engine/install/raspberry-pi-os/)

3. Download LagWatch and build and start the service.

   ```sh
   git clone https://github.com/Foxilein/LagWatch.git
   cd LagWatch
   docker compose up --build -d --wait
   docker compose ps
   ```

4. Open `http://127.0.0.1:8765` on the host. For a headless server, establish the tunnel below from your own computer before opening the same address. Replace `USER` and `SERVER` with your SSH username and the server's LAN address.

   ```sh
   ssh -N -L 8765:127.0.0.1:8765 USER@SERVER
   ```

5. Add the discovered gateway or create a target with its host name or IP address and the desired interval. The first reading appears after the first probe finishes. Additional targets are optional.

The container uses Linux host networking so gateway detection sees the server's network routes. It binds to loopback by default and stores data in a named Docker volume. It runs as a dedicated non-root user and grants the ping binary the capability it needs for ICMP on restrictive hosts. Docker builds the image from the repository for the host's architecture. The initial build downloads base image and package dependencies. The instructions use standard Docker Engine on Linux. With a rootless engine, ping in the host network also depends on the Linux host granting access to unprivileged ping sockets.

### Optional LAN access

For an installation that trusted devices should open directly, find the server's LAN IPv4 address with `ip -4 addr show`. Set `LAGWATCH_HOST` in a `.env` file next to `compose.yaml`, substituting your actual LAN address.

```dotenv
LAGWATCH_HOST=192.168.1.20
LAGWATCH_PORT=8765
```

Run `docker compose up -d --wait`, then open `http://192.168.1.20:8765` from a device on your LAN. Use your firewall to permit access only from the devices or subnets you trust. On CasaOS, use this address for a browser bookmark or dashboard shortcut if desired. Keep router port forwarding disabled. The dashboard and configuration API are unauthenticated. If you also use a local DNS alias, add it to `LAGWATCH_TRUSTED_HOSTS` in the same file.

### Everyday operation

| Task | Command |
| --- | --- |
| Check service status | `docker compose ps` |
| Follow logs | `docker compose logs -f lagwatch` |
| Restart | `docker compose restart lagwatch` |
| Stop and keep measurements | `docker compose down` |
| Update after reviewing the changelog | `git pull --ff-only` then `docker compose up -d --build --wait` |

Keep the Compose project name and volume when updating. `docker compose down --volumes` deletes the database. Use CSV export for raw readings and a SQLite backup for a restorable copy of the complete database. For example, take an online backup from within the Compose service and save it on the host.

```sh
docker compose exec -T lagwatch python -c '
import os, sqlite3
with sqlite3.connect(os.environ["LAGWATCH_DB"]) as source, sqlite3.connect("/data/backup.sqlite3") as backup:
    source.backup(backup)
'
docker compose cp lagwatch:/data/backup.sqlite3 ./lagwatch-backup.sqlite3
docker compose exec -T lagwatch rm /data/backup.sqlite3
```

## Install without Docker

Use Python 3.11 or newer on a Linux host. Run LagWatch as a regular user with permission to execute `ping` and write the database directory.

```sh
sudo apt update
sudo apt install git python3 python3-venv iputils-ping
git clone https://github.com/Foxilein/LagWatch.git
cd LagWatch
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m lagwatch
```

Open `http://127.0.0.1:8765`. Keep the process running for continuous measurements. For a service that starts on boot, use the Compose installation or configure a user-level systemd service for the same command and working directory.

| Variable | Default | Effect |
| --- | --- | --- |
| `LAGWATCH_HOST` | `127.0.0.1` | HTTP bind address. Only change for intentional network access. |
| `LAGWATCH_PORT` | `8765` | HTTP port. |
| `LAGWATCH_DB` | `data/lagwatch.sqlite3` | Database file for a native installation. Compose uses `/data/lagwatch.sqlite3` in its persistent volume. |
| `LAGWATCH_RETENTION_DAYS` | `30` | Retention for stored monitoring history, between 1 and 365 days. |
| `LAGWATCH_TRUSTED_HOSTS` | empty | Comma-separated DNS aliases accepted in the HTTP Host header. `localhost` and IP literals are accepted by default. |

For a native installation, set variables in the launch environment. For example, `LAGWATCH_PORT=8766 python -m lagwatch` changes the dashboard port for that run. Use a single application process per database to avoid duplicate probe schedules.

## Read the measurements

- **Latency** is the ICMP round-trip time from your LagWatch server to the target, in milliseconds.
- **Jitter** is the average absolute change in round-trip times between consecutive successful probes.
- **Packet loss** is the share of probes that time out. Local probe errors, such as a missing ping binary, are tracked separately.
- **Outages** are recorded after three consecutive timeouts, starting at the first one. They close on recovery or when monitoring for that destination stops. They describe reachability from the monitoring server.
- **Browser test** measures the HTTP round trip between the current device and LagWatch. It runs on demand and its results stay out of server history and CSV exports.

Pausing a target stops its probes. Archiving it keeps its history available until the configured retention period expires.

Targets can block or deprioritize ICMP. Choose destinations that reliably respond to it. A gateway target helps diagnose the local network and a separate upstream target helps diagnose the wider connection.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Dashboard unavailable | Run `docker compose ps` and inspect the logs. On another device, use your SSH tunnel or the explicitly configured LAN address. |
| Port already in use | Set a free port in `.env`, recreate the Compose service and use that port in the URL or SSH tunnel. |
| Gateway unavailable | Verify the host has a default route with `ip route show default` or `ip -6 route show default`. You can still add a known target manually. The default route reflects the network namespace LagWatch runs in. |
| Probe error | Run `ping -c 1 127.0.0.1` as the native service user or `docker compose exec lagwatch ping -c 1 127.0.0.1`. Check iputils, permissions and DNS. If host networking under Rootless Docker returns a permission error, use standard Docker Engine on the host or the native installation. |
| Persistent timeouts | Verify the destination permits ICMP and is reachable from the LagWatch host. Compare it with your gateway as a separate target. |

## Development

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

The [verification report](docs/verification.md) records the release checks. See the [contribution guide](CONTRIBUTING.md), [security policy](SECURITY.md) and [MIT license](LICENSE).
