"""Linux ICMP probes and default route discovery."""

import asyncio
import ipaddress
import os
import re
from pathlib import Path
from typing import Literal

ProbeStatus = Literal["ok", "timeout", "error"]
ProbeResult = tuple[ProbeStatus, float | None]

_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_INTERFACE = re.compile(r"[a-zA-Z0-9_.-]{1,15}")
_REPLY_TIME = re.compile(rb"\btime[=<]([0-9]+(?:\.[0-9]+)?)\s+ms\b")
_UNREACHABLE = re.compile(
    rb"^ping: (?:connect|sendmsg|sendto): "
    rb"(?:Network is unreachable|No route to host|Network is down)$",
    re.MULTILINE,
)
_UP_AND_GATEWAY = 0x3


def normalize_host(host: str) -> str:
    """Return a canonical IP address or a validated ASCII DNS name."""
    candidate = host.strip()
    if not candidate or len(candidate) > 254:
        raise ValueError("Enter an IP address or hostname")

    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        pass
    else:
        scope = getattr(address, "scope_id", None)
        if scope is not None and not _INTERFACE.fullmatch(scope):
            raise ValueError("Invalid IPv6 interface")
        return str(address)

    try:
        hostname = candidate.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ValueError("Invalid hostname") from exc

    labels = hostname.removesuffix(".")
    if len(labels) > 253 or not all(_DNS_LABEL.fullmatch(label) for label in labels.split(".")):
        raise ValueError("Enter an IP address or hostname")
    return hostname


async def ping(host: str) -> ProbeResult:
    """Send one ICMP echo with iputils and classify the outcome."""
    address = normalize_host(host)
    try:
        process = await asyncio.create_subprocess_exec(
            "ping",
            "-n",
            "-c", "1",
            "-W", "1",
            "-w", "2",
            "--", address,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, "LC_ALL": "C"},
        )
    except OSError:
        return "error", None

    try:
        output, errors = await asyncio.wait_for(process.communicate(), timeout=3)
    except TimeoutError:
        # The local process failed to finish, for example during DNS lookup.
        return "error", None
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.communicate()

    if process.returncode == 1 or (process.returncode == 2 and _UNREACHABLE.search(errors)):
        return "timeout", None
    if process.returncode == 0:
        match = _REPLY_TIME.search(output)
        if match:
            return "ok", float(match.group(1))
    return "error", None


def _route_lines(path: str) -> list[str]:
    try:
        return Path(path).read_text(encoding="ascii", errors="replace").splitlines()
    except OSError:
        return []


def _gateway_v4(lines: list[str]) -> str | None:
    candidates = []
    for line in lines[1:]:
        fields = line.split()
        if len(fields) < 8 or fields[1] != "00000000" or fields[7] != "00000000":
            continue
        try:
            flags = int(fields[3], 16)
            metric = int(fields[6])
            address = ipaddress.IPv4Address(bytes.fromhex(fields[2])[::-1])
        except ValueError:
            continue
        if flags & _UP_AND_GATEWAY == _UP_AND_GATEWAY and not address.is_unspecified:
            candidates.append((metric, str(address)))
    return min(candidates, key=lambda route: route[0])[1] if candidates else None


def _gateway_v6(lines: list[str]) -> str | None:
    candidates = []
    for line in lines:
        fields = line.split()
        if len(fields) < 10 or fields[1] != "00" or fields[3] != "00":
            continue
        try:
            flags = int(fields[8], 16)
            metric = int(fields[5], 16)
            address = ipaddress.IPv6Address(bytes.fromhex(fields[4]))
        except ValueError:
            continue
        if flags & _UP_AND_GATEWAY != _UP_AND_GATEWAY or address.is_unspecified:
            continue
        host = str(address)
        if address.is_link_local:
            interface = fields[9]
            if not _INTERFACE.fullmatch(interface):
                continue
            host = f"{host}%{interface}"
        candidates.append((metric, host))
    return min(candidates, key=lambda route: route[0])[1] if candidates else None


def detect_gateway() -> str | None:
    """Read the default gateway in the process's Linux network namespace."""
    return _gateway_v4(_route_lines("/proc/net/route")) or _gateway_v6(
        _route_lines("/proc/net/ipv6_route")
    )
