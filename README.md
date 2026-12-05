<p align="center">
  <img src="lagwatch/static/logo.svg" width="70" height="70" alt="">
</p>

<h1 align="center">LagWatch</h1>

<p align="center">Self-hosted network monitoring for gaming, cloud gaming, PS Remote Play and streaming.</p>

<p align="center"><a href="README.de.md">Deutsch</a> · <a href="CHANGELOG.md">Changelog</a> · <a href="ROADMAP.md">Roadmap</a></p>

LagWatch continuously measures the network path from your server to the destinations you choose. Its dashboard shows when latency spikes, packets are lost, or a destination stops responding. It runs on Linux with Python, FastAPI and SQLite. The dashboard assets and measurement data are served from your own machine.

## What you can do

- Monitor your router, a game server or any other permitted ICMP destination using individually configurable intervals from 1 to 300 seconds.
- View live latency, jitter and packet loss with interactive charts and time-filtered history. The 1-, 5-, and 15-minute filters help isolate short incidents.
- Compare latency for up to four targets over the same time range. See the minimum, maximum, 95th and 99th percentiles for the selected target.
- Set a latency spike threshold per target to record unusually slow successful replies.
- Identify your default gateway and add it as a target from the dashboard.
- Review detected outages and export raw measurements to CSV.
- Run an optional test of the HTTP connection from your current phone, tablet or computer to LagWatch. The test stays separate from the server's ICMP measurements.
- Switch between English and German and between dark and light themes. Install LagWatch as a web app on supported devices.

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

3. Download LagWatch and start the service. This command builds the image from the checkout. See the prebuilt image instructions below if you prefer to download it.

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

### Use the prebuilt container

After the 0.2.0 release image is published, enter the following line in `.env` next to `compose.yaml`. The same image tag supports Linux AMD64 and ARM64.

```dotenv
LAGWATCH_IMAGE=ghcr.io/foxilein/lagwatch:0.2.0
```

In step 3 above, run these commands to pull the image and start it.

```sh
docker compose pull
docker compose up -d --no-build --wait
docker compose ps
```

The first download requires registry access. If the package is private, sign in with `docker login ghcr.io` using your GitHub username and a classic personal access token with `read:packages` for that package. Once the package owner makes it public, Docker can pull it without signing in. Monitoring and the dashboard run locally after installation. [LagWatch on GitHub Container Registry](https://github.com/Foxilein/LagWatch/pkgs/container/lagwatch)

### Install from the CasaOS interface

For a fresh install, open the CasaOS App Store and choose **Custom Install** then **Import**. Download or copy the CasaOS Compose file into the import dialog. The import needs the published registry image. [CasaOS Compose file](casaos/docker-compose.yml)

1. Review the `LAGWATCH_HOST` environment setting. Leave it at `127.0.0.1` for SSH tunnel access only. To open LagWatch directly from other devices, set it to the private IPv4 address of your CasaOS server, such as `192.168.1.20`, and restrict port 8765 to trusted devices in your firewall. You can edit the YAML before importing if your CasaOS version provides only a YAML editor.
2. Install the app. For LAN access, open the app tile or visit `http://<server-lan-ip>:8765`. For loopback, use the SSH tunnel above and open `http://127.0.0.1:8765`. If you change the port, update the CasaOS web UI port setting as well.
3. Add a monitoring target. CasaOS keeps this installation's database in the `lagwatch-casaos-data` Docker volume. Uninstalling the app from CasaOS may remove this volume. Back up the database before uninstalling or reimporting.

You can back up a CasaOS import with the same SQLite backup procedure below. Find the container with `docker ps`, replace `docker compose exec -T lagwatch` with `docker exec CONTAINER` and use `docker cp CONTAINER:/data/backup.sqlite3 ./lagwatch-0.1.0-backup.sqlite3` in the copy command. Replace `CONTAINER` with the running LagWatch container name.

If you already run LagWatch with Docker Compose on the same host, use the upgrade steps below to keep using its existing volume. The CasaOS import creates a separate installation.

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
| Update | Follow the upgrade steps below |

### Upgrade from 0.1.0 with Docker Compose

Use the original checkout directory and the same Compose project name. If you originally supplied a project with `docker compose -p NAME`, keep supplying it in every command. This reuses the `lagwatch-data` volume mounted at `/data`. `docker compose down --volumes` deletes that database. Keep any existing `.env` settings.

1. Save a SQLite backup from the running 0.1.0 service. CSV exports contain readings, while a database backup also saves targets and outage records.

   ```sh
   docker compose exec -T lagwatch python -c '
   import os, sqlite3
   with sqlite3.connect(os.environ["LAGWATCH_DB"]) as source, sqlite3.connect("/data/backup.sqlite3") as backup:
       source.backup(backup)
   ' &&
   docker compose cp lagwatch:/data/backup.sqlite3 ./lagwatch-0.1.0-backup.sqlite3 &&
   docker compose exec -T lagwatch rm /data/backup.sqlite3
   ```

2. Check that `lagwatch-0.1.0-backup.sqlite3` exists beside the Compose file, then stop the service before updating the checkout.

   ```sh
   docker compose stop lagwatch
   git fetch --tags
   git switch --detach v0.2.0
   ```

3. Rebuild and start from the new release.

   ```sh
   docker compose up -d --build --wait
   docker compose ps
   ```

   To use the registry build instead, set `LAGWATCH_IMAGE=ghcr.io/foxilein/lagwatch:0.2.0` in `.env` and use the pull and `--no-build` commands above.

4. Reopen LagWatch and check that existing targets and older readings are present. Keep the backup until you have verified the upgrade.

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
| `LAGWATCH_IMAGE` | `lagwatch:0.2.0` | Docker Compose image name. Set it in `.env` to an exact registry version for prebuilt installation. |
| `LAGWATCH_PORT` | `8765` | HTTP port. |
| `LAGWATCH_DB` | `data/lagwatch.sqlite3` | Database file for a native installation. Compose uses `/data/lagwatch.sqlite3` in its persistent volume. |
| `LAGWATCH_RETENTION_DAYS` | `30` | Retention for stored monitoring history, between 1 and 365 days. |
| `LAGWATCH_TRUSTED_HOSTS` | empty | Comma-separated DNS aliases accepted in the HTTP Host header. `localhost` and IP literals are accepted by default. |

For a native installation, set variables in the launch environment. For example, `LAGWATCH_PORT=8766 python -m lagwatch` changes the dashboard port for that run. Use a single application process per database to avoid duplicate probe schedules.

For a native upgrade, stop LagWatch and copy the data directory, or the directory containing your custom `LAGWATCH_DB` file, to a safe place. Update the existing checkout to `v0.2.0` as shown above, activate the original virtual environment, reinstall `requirements.txt` and start `python -m lagwatch` from the same directory with the original database path.

## Install the web app

- On Android Chrome, open LagWatch and use the browser menu to **Install app** or **Add to Home screen**, depending on the browser version.
- On desktop Chrome or Edge, use the address-bar install icon or the browser's install menu when available.
- On iPhone and iPad, open LagWatch in Safari, tap **Share**, then **Add to Home Screen**.

The service worker and install features require a secure origin, normally trusted HTTPS or `http://localhost` on the device running the browser. The dashboard still opens over plain LAN HTTP. Some browsers offer a home-screen shortcut over LAN HTTP, with limited installed-app behavior. If you set up HTTPS through a local reverse proxy, forward the original Host header, add the hostname to `LAGWATCH_TRUSTED_HOSTS` and keep access restricted to trusted devices. The app shell can open offline after a successful load and service worker activation. Measurements, settings and exports require a connection to your LagWatch server.

## Read the measurements

- **Latency** is the ICMP round-trip time from your LagWatch server to the target, in milliseconds.
- **Min, Max, P95 and P99** use successful raw ICMP results from the selected period. P95 and P99 use nearest rank, so P95 shows the result at the 95th percentile after sorting successful replies by latency.
- **Latency spikes** are recorded when a successful probe is at or above the target's configured threshold. Set 1–60,000 ms or leave the field blank to turn off spike detection.
- **Jitter** is the average absolute change in round-trip times between consecutive successful probes.
- **Packet loss** is the share of probes that time out. Local probe errors, such as a missing ping binary, are tracked separately.
- **Outages** are recorded after three consecutive timeouts, starting at the first one. They close on recovery or when monitoring for that destination stops. They describe reachability from the monitoring server.
- **Browser test** measures the HTTP round trip between the current device and LagWatch. It runs on demand and its results stay out of server history and CSV exports.

**Compare targets** adds up to three latency lines alongside the selected target. The statistics and CSV export follow the selected target.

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

The [0.2.0 verification report](docs/verification-0.2.md) records the release checks. See the [contribution guide](CONTRIBUTING.md), [security policy](SECURITY.md) and [MIT license](LICENSE).
