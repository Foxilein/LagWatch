import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from lagwatch.monitor import Monitor
from lagwatch.probe import detect_gateway, normalize_host, ping


class HostTests(unittest.TestCase):
    def test_accepts_and_normalizes_addresses(self):
        for host, expected in {
            " 192.0.2.42 ": "192.0.2.42",
            "2001:0DB8:0:0::1": "2001:db8::1",
            "FE80::1%eth0": "fe80::1%eth0",
            "LocalHOST": "localhost",
            "MÜNCHEN.example.": "xn--mnchen-3ya.example.",
        }.items():
            with self.subTest(host=host):
                self.assertEqual(normalize_host(host), expected)

    def test_rejects_urls_commands_and_invalid_names(self):
        for host in (
            "",
            "-c4",
            "https://example.com/",
            "example.org:443",
            "example.org;whoami",
            "example.org\n127.0.0.1",
            "example..org",
            "bad-.org",
            "fe80::1%eth0;whoami",
            "a" * 64 + ".example",
        ):
            with self.subTest(host=host), self.assertRaises(ValueError):
                normalize_host(host)


class GatewayTests(unittest.TestCase):
    def test_selects_lowest_metric_ipv4_default_gateway(self):
        routes = [
            "Iface Destination Gateway Flags RefCnt Use Metric Mask",
            "eth0 00000000 0100000A 0003 0 0 250 00000000",
            "eth1 00000000 0101A8C0 0003 0 0 100 00000000",
            "eth2 00000000 010000AC 0002 0 0 1 00000000",
            "eth3 000010AC 020000AC 0003 0 0 0 0000FFFF",
        ]
        with patch("lagwatch.probe._route_lines", return_value=routes) as route_lines:
            self.assertEqual(detect_gateway(), "192.168.1.1")
        route_lines.assert_called_once_with("/proc/net/route")

    def test_falls_back_to_ipv6_with_interface_scope(self):
        default = "0" * 32
        link_local = "fe800000000000000000000000000001"
        ipv6_routes = [
            f"{default} 00 {default} 00 {default} ffffffff 0 0 00200200 lo",
            f"{default} 00 {default} 00 {link_local} 00000400 0 0 00000003 eth0",
        ]
        with patch("lagwatch.probe._route_lines", side_effect=[[], ipv6_routes]):
            self.assertEqual(detect_gateway(), "fe80::1%eth0")
        with patch("lagwatch.probe._route_lines", return_value=[]):
            self.assertIsNone(detect_gateway())


class PingTests(unittest.IsolatedAsyncioTestCase):
    async def test_parses_rtt_and_uses_a_literal_address_argument(self):
        process = Mock(returncode=0)
        process.communicate = AsyncMock(return_value=(
            b"64 bytes from 192.0.2.42: icmp_seq=1 ttl=51 time=14.75 ms\n",
            b"",
        ))
        with patch("lagwatch.probe.asyncio.create_subprocess_exec", return_value=process) as run:
            self.assertEqual(await ping("192.0.2.42"), ("ok", 14.75))
        self.assertEqual(run.call_args.args[-2:], ("--", "192.0.2.42"))
        self.assertEqual(run.call_args.kwargs["env"]["LC_ALL"], "C")

    async def test_distinguishes_timeout_from_local_errors(self):
        for code, expected in [(1, "timeout"), (2, "error"), (0, "error")]:
            with self.subTest(code=code):
                process = Mock(returncode=code)
                process.communicate = AsyncMock(return_value=(b"", b""))
                with patch("lagwatch.probe.asyncio.create_subprocess_exec", return_value=process):
                    self.assertEqual(await ping("example.org"), (expected, None))

        with patch("lagwatch.probe.asyncio.create_subprocess_exec", side_effect=FileNotFoundError):
            self.assertEqual(await ping("example.org"), ("error", None))

    async def test_distinguishes_unreachable_routes_from_dns_and_permissions(self):
        for error, expected in {
            b"ping: connect: Network is unreachable\n": "timeout",
            b"ping: sendmsg: No route to host\n": "timeout",
            b"ping: sendto: Network is down\n": "timeout",
            b"ping: socket: Operation not permitted\n": "error",
            b"ping: example.org: Temporary failure in name resolution\n": "error",
        }.items():
            with self.subTest(error=error):
                process = Mock(returncode=2)
                process.communicate = AsyncMock(return_value=(b"", error))
                with patch("lagwatch.probe.asyncio.create_subprocess_exec", return_value=process):
                    self.assertEqual(await ping("example.org"), (expected, None))

    async def test_cancellation_reaps_the_subprocess(self):
        process = Mock(returncode=None)
        polling = asyncio.Event()
        stopped = asyncio.Event()

        async def communicate():
            polling.set()
            await stopped.wait()
            return b"", b""

        def kill():
            process.returncode = -9
            stopped.set()

        process.communicate = communicate
        process.kill.side_effect = kill
        with patch("lagwatch.probe.asyncio.create_subprocess_exec", return_value=process):
            running = asyncio.create_task(ping("localhost"))
            await asyncio.wait_for(polling.wait(), timeout=2)
            running.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(running, timeout=2)
        process.kill.assert_called_once_with()


def target(target_id, host="localhost", interval=300, revision=1):
    return {
        "id": target_id,
        "host": host,
        "interval_seconds": interval,
        "revision": revision,
        "enabled": True,
    }


class MonitorStorage:
    def __init__(self, targets):
        self.items = targets
        self.records = asyncio.Queue()
        self.pruned = asyncio.Queue()
        self.loop = asyncio.get_running_loop()

    def targets(self):
        return list(self.items)

    def prune(self, before):
        self.loop.call_soon_threadsafe(self.pruned.put_nowait, before)

    def record_sample(self, snapshot, timestamp, status, latency):
        self.loop.call_soon_threadsafe(
            self.records.put_nowait, (snapshot, timestamp, status, latency)
        )
        return True


class MonitorTests(unittest.IsolatedAsyncioTestCase):
    async def start(self, storage, probe):
        monitor = Monitor(storage, retention_days=7, probe=probe)
        task = asyncio.create_task(monitor.run())

        async def stop():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        self.addAsyncCleanup(stop)
        return monitor

    async def test_config_changes_apply_without_interrupting_the_measurement_interval(self):
        storage = MonitorStorage([target(1)])
        probe = AsyncMock(side_effect=[("ok", 3.5), ("timeout", None)])
        monitor = await self.start(storage, probe)

        snapshot, timestamp, status, latency = await asyncio.wait_for(storage.records.get(), 2)
        self.assertEqual((snapshot["host"], status, latency), ("localhost", "ok", 3.5))
        cutoff = await asyncio.wait_for(storage.pruned.get(), 2)
        self.assertAlmostEqual(timestamp - cutoff, 7 * 86400, delta=2)

        storage.items = [{**target(1), "last_sample": {"timestamp": timestamp}}]
        monitor.wake()
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(storage.records.get(), 0.1)
        self.assertEqual(probe.await_count, 1)

        storage.items = [target(1, host="127.0.0.1", revision=2)]
        monitor.wake()
        snapshot, _, status, latency = await asyncio.wait_for(storage.records.get(), 2)
        self.assertEqual((snapshot["host"], status, latency), ("127.0.0.1", "timeout", None))
        self.assertEqual(probe.await_count, 2)

    async def test_repeats_a_probe_at_its_configured_interval(self):
        storage = MonitorStorage([target(1, interval=1)])
        probe = AsyncMock(return_value=("ok", 0.2))
        await self.start(storage, probe)
        _, first, _, _ = await asyncio.wait_for(storage.records.get(), 2)
        _, second, _, _ = await asyncio.wait_for(storage.records.get(), 2)
        self.assertGreaterEqual(second - first, 0.95)

    async def test_limits_simultaneous_probes(self):
        storage = MonitorStorage([target(number) for number in range(12)])
        started = asyncio.Queue()
        released = asyncio.Event()
        active = 0
        peak = 0

        async def probe(_):
            nonlocal active, peak
            active += 1
            peak = max(active, peak)
            started.put_nowait(None)
            try:
                await released.wait()
                return "ok", 0.2
            finally:
                active -= 1

        await self.start(storage, probe)
        for _ in range(8):
            await asyncio.wait_for(started.get(), 2)
        released.set()
        for _ in range(12):
            await asyncio.wait_for(storage.records.get(), 2)
        self.assertEqual(peak, 8)
