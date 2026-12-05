# Changelog

## 0.2.0

- Added per-target latency spike thresholds and a history of successful ICMP replies that meet or exceed the threshold.
- Added minimum, maximum, P95 and P99 from raw successful probes, along with 1-, 5- and 15-minute history filters.
- Added a chart for comparing latency across up to four targets on the same time range.
- Improved the compact phone dashboard and navigation on iPhone, including touch-friendly controls and space for device safe areas.
- Added installable web app assets for supported browsers, including a locally cacheable offline shell.
- Added a tagged-release workflow for GHCR images on AMD64 and ARM64 and a CasaOS import file.
- Added upgrade instructions for preserving configuration, history and outage data from 0.1.0.

## 0.1.0

- Continuous real ICMP measurements for multiple targets with configurable intervals, automatic gateway discovery and persistent SQLite storage.
- Latency, jitter, packet loss and outage tracking with time-filtered history and CSV export.
- Responsive live dashboard with German and English, light and dark themes, interactive charts and locally served assets.
- Optional browser-to-LagWatch HTTP connection test with results kept separately from server measurements.
- Docker Compose deployment with a loopback default, native Linux installation instructions and automated test jobs for AMD64 and ARM64 containers.
