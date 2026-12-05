"""Exercise the dashboard and PWA in a browser against a loopback FastAPI server."""

import asyncio
import csv
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import uvicorn
from playwright.sync_api import expect, sync_playwright

from lagwatch.api import Settings, create_app
from lagwatch.storage import Storage


TARGET_NAMES = ("Home router", "Cloud gaming", "Remote Play", "Regional relay", "Spare target")


async def parked_probe(_host):
    # The historical fixtures stay deterministic and no probe leaves this test process.
    await asyncio.Future()


def seed_history(database):
    storage = Storage(database)
    storage.initialize()
    now = time.time()
    targets = []
    try:
        for index, name in enumerate(TARGET_NAMES, start=1):
            target = storage.create_target({
                "name": name,
                "host": f"127.0.0.{index}",
                "interval_seconds": 1,
                "enabled": True,
                "spike_threshold_ms": 29.5 if index == 1 else None,
            })
            targets.append(target["id"])
            if index != 1:
                storage.record_sample(target, now - 1, "ok", 50.0 + index)
                continue
            storage.record_sample(target, now - 750, "ok", 80.0)
            storage.record_sample(target, now - 200, "ok", 45.0)
            for age in (90, 89, 88):
                storage.record_sample(target, now - age, "timeout", None)
            for latency in range(1, 31):
                storage.record_sample(target, now - 31 + latency, "ok", float(latency))
    finally:
        storage.close()
    return targets


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = cls.enterClassContext(sync_playwright())
        engines = {"chromium": playwright.chromium, "webkit": playwright.webkit}
        engine = os.getenv("LAGWATCH_TEST_BROWSER", "chromium")
        executable = os.getenv("LAGWATCH_TEST_CHROMIUM") if engine == "chromium" else None
        cls.browser = engines[engine].launch(executable_path=executable)
        cls.addClassCleanup(cls.browser.close)
        cls.phone = playwright.devices["iPhone 13"]

    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        database = directory / "lagwatch.sqlite3"
        self.target_ids = seed_history(database)
        listener = self.enterContext(socket.socket())
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        self.base_url = f"http://127.0.0.1:{port}"
        config = uvicorn.Config(
            create_app(Settings(port=port, database=database), probe=parked_probe),
            log_level="error", access_log=False,
        )
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        self.addCleanup(self.stop_server, server, thread)
        deadline = time.monotonic() + 10
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                self.fail("LagWatch test server failed to start")
            time.sleep(0.02)

        self.context = self.browser.new_context(
            accept_downloads=True, locale="en-US", timezone_id="UTC", color_scheme="dark",
            viewport={"width": 1440, "height": 900},
        )
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.page.set_default_timeout(10000)
        self.js_errors = []
        self.page.on("pageerror", lambda error: self.js_errors.append(str(error)))
        self.addCleanup(lambda: self.assertEqual(self.js_errors, []))
        self.page.goto(self.base_url)
        expect(self.page.locator("#target-select")).to_have_value(str(self.target_ids[0]))

    @staticmethod
    def stop_server(server, thread):
        server.should_exit = True
        thread.join(timeout=10)
        if thread.is_alive():
            raise RuntimeError("LagWatch test server failed to shut down")

    def navigate(self, view):
        self.page.locator(f'[data-view="{view}"]').click()
        expect(self.page.locator(f"#view-{view}")).to_be_visible()

    def history_request(self, target_id, *, series_only=False, duration=None):
        def matches(response):
            url = urlsplit(response.url)
            query = parse_qs(url.query)
            mode = query.get("series_only") == ["true"]
            if url.path != f"/api/targets/{target_id}/history" or mode != series_only:
                return False
            return duration is None or abs(float(query["end"][0]) - float(query["start"][0]) - duration) < 0.001

        return self.page.expect_response(matches)

    def start_window(self, duration):
        preset = self.page.locator(f'[data-range="{duration}"]')
        with self.history_request(self.target_ids[0], duration=duration) as result:
            preset.click()
        response = result.value
        self.assertEqual(response.status, 200)
        query = parse_qs(urlsplit(response.url).query)
        self.assertAlmostEqual(float(query["end"][0]) - float(query["start"][0]), duration, places=3)
        expect(preset).to_have_attribute("aria-pressed", "true")

    def test_short_presets_percentiles_comparison_and_primary_csv(self):
        for duration, maximum in ((900, 80), (300, 45), (60, 30)):
            with self.subTest(duration=duration):
                self.start_window(duration)
                expect(self.page.locator('[data-type="latency-max"] strong')).to_have_text(f"{maximum} ms")
        for metric, value in (("min", 1), ("max", 30), ("p95", 29), ("p99", 30)):
            expect(self.page.locator(f'[data-type="latency-{metric}"] strong')).to_have_text(f"{value} ms")

        self.page.locator("#comparison-picker > summary").click()
        for target_id in self.target_ids[1:4]:
            with self.history_request(target_id, series_only=True) as result:
                self.page.locator(f'#comparison-targets input[value="{target_id}"]').check()
            self.assertEqual(result.value.status, 200)
            expect(self.page.locator(f'[data-compare-target="{target_id}"]')).to_be_visible()
        blocked = self.page.locator(f'#comparison-targets input[value="{self.target_ids[4]}"]')
        expect(blocked).to_be_disabled()
        expect(self.page.locator("#comparison-limit")).to_contain_text("4 targets")

        chart = self.page.locator("#history-chart")
        chart.press("End")
        tooltip = self.page.locator("#chart-tooltip")
        expect(tooltip).to_be_visible()
        for name in TARGET_NAMES[1:4]:
            expect(tooltip).to_contain_text(name)
        chart.press("Escape")
        expect(tooltip).to_be_hidden()
        expect(self.page.locator("#metrics-target")).to_have_text(TARGET_NAMES[0])
        expect(self.page.locator('[data-type="latency-max"] strong')).to_have_text("30 ms")

        with self.page.expect_download() as downloaded:
            self.page.locator("#export").click()
        with downloaded.value.path().open(newline="", encoding="utf-8") as source:
            rows = list(csv.DictReader(source))
        self.assertEqual([float(row["latency_ms"]) for row in rows], list(range(1, 31)))

        first_comparison = self.target_ids[1]
        self.page.locator(f'#comparison-targets input[value="{first_comparison}"]').uncheck()
        expect(self.page.locator(f'[data-compare-target="{first_comparison}"]')).to_have_count(0)
        expect(blocked).to_be_enabled()

    def test_threshold_editor_and_spike_activity_in_both_languages(self):
        self.navigate("activity")
        activity = self.page.locator("#activity-events")
        spikes = activity.locator('[data-event="spike"]')
        expect(spikes).to_have_count(3)
        expect(spikes.first).to_contain_text("30 ms · Threshold 29.5 ms")
        expect(spikes.first).to_contain_text("Latency spike")
        expect(activity.locator('[data-event="outage"]')).to_contain_text("Recovered")
        self.page.locator("#locale-select").select_option("de")
        expect(spikes.first).to_contain_text("30 ms · Grenzwert 29,5 ms")
        expect(spikes.first).to_contain_text("Latenzspitze")
        self.page.locator("#locale-select").select_option("en")

        self.navigate("targets")
        row = self.page.locator("#management-targets .item-row").filter(has_text=TARGET_NAMES[0])
        edit = row.get_by_role("button", name="Edit", exact=True)
        edit.click()
        dialog = self.page.locator("#target-dialog")
        threshold = dialog.locator('[name="spike_threshold_ms"]')
        save = dialog.get_by_role("button", name="Save target", exact=True)
        expect(threshold).to_have_value("29.5")
        threshold.fill("0.5")
        self.assertFalse(threshold.evaluate("input => input.validity.valid"))
        threshold.fill("12.75")
        endpoint = f"{self.base_url}/api/targets/{self.target_ids[0]}"
        with self.page.expect_response(lambda item: item.url == endpoint and item.request.method == "PUT") as saved:
            save.click()
        self.assertEqual(saved.value.json()["spike_threshold_ms"], 12.75)
        expect(dialog).to_be_hidden()
        edit.click()
        expect(threshold).to_have_value("12.75")
        threshold.fill("")
        with self.page.expect_response(lambda item: item.url == endpoint and item.request.method == "PUT") as cleared:
            save.click()
        self.assertIsNone(cleared.value.json()["spike_threshold_ms"])
        expect(dialog).to_be_hidden()

        self.navigate("activity")
        expect(spikes).to_have_count(3)
        expect(spikes.first).to_contain_text("Threshold 29.5 ms")

    def test_pwa_reloads_offline_with_shell_but_no_cached_api(self):
        self.page.wait_for_function("() => navigator.serviceWorker.controller !== null")
        manifest = self.page.evaluate("async () => (await fetch('/manifest.webmanifest')).json()")
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["start_url"], "/")
        self.assertTrue({"192x192", "512x512"}.issubset({icon["sizes"] for icon in manifest["icons"]}))
        cache_paths = self.page.evaluate("""async () => {
          const namespaces = await caches.keys();
          const requests = await Promise.all(namespaces.map(async (name) => (await caches.open(name)).keys()));
          return requests.flat().map((request) => new URL(request.url).pathname);
        }""")
        self.assertIn("/", cache_paths)
        self.assertIn("/static/app.js", cache_paths)
        self.assertFalse(any(path.startswith("/api/") for path in cache_paths))

        self.context.set_offline(True)
        self.page.reload(wait_until="domcontentloaded")
        expect(self.page.get_by_role("heading", name="Dashboard", exact=True)).to_be_visible()
        expect(self.page.locator("#connection-error")).to_be_visible()
        expect(self.page.locator("#target-select")).not_to_contain_text(TARGET_NAMES[0])
        self.context.set_offline(False)
        self.page.reload(wait_until="domcontentloaded")
        expect(self.page.locator("#target-select")).to_have_value(str(self.target_ids[0]))
        expect(self.page.locator("#connection-error")).to_be_hidden()

    def test_preferences_and_responsive_views(self):
        self.page.locator("#locale-select").select_option("de")
        self.page.locator("#theme-toggle").click()
        self.page.reload()
        expect(self.page.locator("html")).to_have_attribute("lang", "de")
        expect(self.page.locator("html")).to_have_attribute("data-theme", "light")
        for width in (320, 390, 768, 1440):
            self.page.set_viewport_size({"width": width, "height": 900})
            for view in ("dashboard", "targets", "activity", "browser"):
                with self.subTest(width=width, view=view):
                    self.navigate(view)
                    self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"))

    def test_phone_controls_remain_separated_and_interactive(self):
        with self.browser.new_context(**self.phone, locale="de-DE", timezone_id="UTC") as phone:
            page = phone.new_page()
            page.goto(self.base_url)
            for width in (self.phone["viewport"]["width"], 320):
                page.set_viewport_size({"width": width, "height": self.phone["viewport"]["height"]})
                for view in ("targets", "browser", "activity", "dashboard"):
                    with self.subTest(width=width, view=view):
                        page.locator(f'.navigation a[data-view="{view}"]').tap()
                        expect(page.locator(f"#view-{view}")).to_be_visible()
                        self.assertTrue(page.evaluate("""() => {
                          const links = Array.from(document.querySelectorAll('.navigation a')),
                            boxes = links.map(link => link.getBoundingClientRect());
                          return boxes.every((box, index) => box.width > 0 && box.height > 0
                            && box.left >= 0 && box.right <= innerWidth && box.top >= 0 && box.bottom <= innerHeight
                            && boxes.every((other, otherIndex) => index === otherIndex
                              || box.right <= other.left || other.right <= box.left
                              || box.bottom <= other.top || other.bottom <= box.top));
                        }"""))
            primary = page.locator("#target-select")
            expect(primary).to_have_value(str(self.target_ids[0]))
            primary.select_option(str(self.target_ids[1]))
            expect(page.locator("#metrics-target")).to_have_text(TARGET_NAMES[1])
            page.locator('[data-range="60"]').tap()
            expect(page.locator('[data-range="60"]')).to_have_attribute("aria-pressed", "true")
            page.locator("#comparison-picker > summary").tap()
            choice = page.locator(f'#comparison-targets input[value="{self.target_ids[0]}"]')
            choice.tap()
            expect(choice).to_be_checked()
            expect(page.locator(f'[data-compare-target="{self.target_ids[0]}"]')).to_be_visible()

            self.assertTrue(page.evaluate("""() => {
              const rect = (selector) => document.querySelector(selector).getBoundingClientRect();
              const fits = (box) => box.left >= 0 && box.right <= innerWidth;
              const padding = parseFloat(getComputedStyle(document.querySelector('#target-select')).paddingLeft);
              const fontSize = parseFloat(getComputedStyle(document.querySelector('#target-select')).fontSize);
              const select = rect('#target-select');
              const icon = rect('.target-select-wrap > svg');
              return document.documentElement.scrollWidth <= innerWidth + 1
                && ['#target-select', '#locale-select', '#ranges', '#custom-toggle', '#comparison-picker'].every(selector => fits(rect(selector)))
                && icon.right < select.left + padding
                && rect('#ranges').right < rect('#custom-toggle').left
                && fontSize >= 16;
            }"""))
