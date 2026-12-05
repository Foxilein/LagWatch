"""Background scheduler for the configured ICMP targets."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from .probe import ProbeResult, ping

_LOG = logging.getLogger(__name__)
_TARGET_FIELDS = ("id", "host", "interval_seconds", "revision")


class Monitor:
    def __init__(
        self,
        storage,
        retention_days: int,
        probe: Callable[[str], Awaitable[ProbeResult]] = ping,
    ):
        self.storage = storage
        self.retention_days = retention_days
        self.probe = probe
        self._changed = asyncio.Event()
        self._slots = asyncio.Semaphore(8)

    def wake(self) -> None:
        """Request immediate reconciliation after a configuration change."""
        self._changed.set()

    async def run(self) -> None:
        workers: dict[int, tuple[dict, asyncio.Task]] = {}
        next_prune = 0.0
        try:
            while True:
                self._changed.clear()
                try:
                    targets = await asyncio.to_thread(self.storage.targets)
                except Exception:
                    _LOG.exception("Could not read monitor targets")
                else:
                    active = {
                        target["id"]: {field: target[field] for field in _TARGET_FIELDS}
                        for target in targets
                        if target["enabled"]
                    }
                    retiring = []
                    for target_id, (target, task) in list(workers.items()):
                        if target != active.get(target_id) or task.done():
                            task.cancel()
                            retiring.append(task)
                            del workers[target_id]
                    if retiring:
                        await asyncio.gather(*retiring, return_exceptions=True)

                    for target_id, target in active.items():
                        if target_id not in workers:
                            workers[target_id] = (target, asyncio.create_task(self._measure(target)))

                if time.monotonic() >= next_prune:
                    try:
                        before = time.time() - self.retention_days * 86400
                        await asyncio.to_thread(self.storage.prune, before)
                    except Exception:
                        _LOG.exception("Could not prune monitoring history")
                    next_prune = time.monotonic() + 3600

                try:
                    await asyncio.wait_for(self._changed.wait(), timeout=5)
                except TimeoutError:
                    pass
        finally:
            for _, task in workers.values():
                task.cancel()
            await asyncio.gather(*(task for _, task in workers.values()), return_exceptions=True)

    async def _measure(self, target: dict) -> None:
        loop = asyncio.get_running_loop()
        while True:
            async with self._slots:
                started = loop.time()
                timestamp = time.time()
                try:
                    status, latency = await self.probe(target["host"])
                except Exception:
                    _LOG.exception("Probe failed for target %s", target["id"])
                    status, latency = "error", None

            try:
                await asyncio.to_thread(self.storage.record_sample, target, timestamp, status, latency)
            except Exception:
                _LOG.exception("Could not save a measurement for target %s", target["id"])

            await asyncio.sleep(max(0, started + target["interval_seconds"] - loop.time()))
