# LagWatch 0.2.0 verification

All test databases and test containers were isolated from the user's data. Normal operation measures real ICMP traffic on configured targets.

## Completed checks

| Check | Result | Coverage |
| --- | --- | --- |
| Python 3.12 on Linux AMD64 | 31 tests passed | API validation, compatible target updates, nearest-rank percentiles, series-only history, spike thresholds and filtering, retention, transactional writes and upgrade of the 0.1 schema |
| Docker upgrade with real data | Passed | Started the original 0.1.0 image and collected real loopback replies plus an open outage. Reused the same volume with 0.2.0. Two targets, three replies and the open outage survived, and the historical CSV was identical. |
| Real spike detection in Docker | Passed | An isolated peer delayed real ICMP replies. The monitor recorded RTTs of 31.4 and 30.7 ms and logged both spikes at the configured 20 ms threshold. |
| PWA | 3 automated tests passed | Standalone manifest, icon sizes, cache version cleanup, offline shell and exclusion of monitoring requests from cache |
| Chromium dashboard | 5 automated browser tests passed | No overlapping navigation links at 320 px or iPhone 13 width. Verified mobile controls, preferences, 1-, 5-, and 15-minute filters, percentiles, simultaneous comparison, CSV, spike settings, spike activity and offline behavior. |
| WebKit 26.5 on Linux | Passed | iPhone emulation and responsive checks from 320 to 1460 px, comparison and tooltips, P99 and spike events. |
| Compose and workflows | Passed | Standard and CasaOS Compose configuration checks and Actionlint for CI and tagged publishing. The AMD64 smoke test passed with real loopback ICMP, CSV, and PWA delivery. |
| Chromium installability | Passed | Chromium reported no installability errors. The service worker activated, the dashboard shell loaded offline and the API remained network-only. |

Run the core suites with:

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
node --test tests/pwa.test.mjs
```

Run browser checks separately with:

```sh
python -m pip install -r requirements-browser.txt
python -m playwright install --with-deps chromium webkit
python -m unittest discover -s tests/browser -v
LAGWATCH_TEST_BROWSER=webkit python -m unittest discover -s tests/browser -v -k phone_controls
```

## Verification limits

- Docker live checks used AMD64 with an isolated network and a container-local ICMP socket group setting. The cloud daemon is rootless.
- Physical iPhone installation and importing the CasaOS configuration on a live CasaOS host were outside this verification. The user's successful HP t640 check applies to LagWatch 0.1.0.
- The registry publication workflow runs for a version tag after merge. No release tag or GHCR package was published from the feature branch.
