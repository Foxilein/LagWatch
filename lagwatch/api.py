"""Local dashboard and measurement API."""

import asyncio
import csv
import ipaddress
import math
import os
import time
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import __version__
from .monitor import Monitor
from .probe import detect_gateway, normalize_host, ping
from .storage import Storage, TargetLimitError

_STATIC = Path(__file__).with_name("static")
_DAY = 86400
TargetID = Annotated[int, PathParam(ge=1, le=2**63 - 1)]
_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "font-src 'self'; connect-src 'self'; base-uri 'none'; object-src 'none'; "
    "frame-ancestors 'none'; form-action 'self'; manifest-src 'self'; worker-src 'self'"
)


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8765
    database: Path = Path("data/lagwatch.sqlite3")
    retention_days: int = 30
    trusted_hosts: tuple[str, ...] = ()

    @classmethod
    def from_env(cls) -> "Settings":
        port = int(os.environ.get("LAGWATCH_PORT", "8765"))
        retention_days = int(os.environ.get("LAGWATCH_RETENTION_DAYS", "30"))
        if not 1 <= port <= 65535:
            raise ValueError("LAGWATCH_PORT must be between 1 and 65535")
        if not 1 <= retention_days <= 365:
            raise ValueError("LAGWATCH_RETENTION_DAYS must be between 1 and 365")
        trusted_hosts = tuple(
            alias.strip().lower()
            for alias in os.environ.get("LAGWATCH_TRUSTED_HOSTS", "").split(",")
            if alias.strip()
        )
        return cls(
            host=os.environ.get("LAGWATCH_HOST", "127.0.0.1"),
            port=port,
            database=Path(os.environ.get("LAGWATCH_DB", "data/lagwatch.sqlite3")),
            retention_days=retention_days,
            trusted_hosts=trusted_hosts,
        )


class TargetInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=80)
    host: str = Field(min_length=1, max_length=254)
    interval_seconds: int = Field(default=2, ge=1, le=300, strict=True)
    enabled: bool = Field(default=True, strict=True)
    spike_threshold_ms: float | None = Field(default=None, ge=1, le=60000, strict=True)

    @field_validator("name")
    @classmethod
    def validate_name(cls, name: str) -> str:
        if not name.isprintable():
            raise ValueError("Use a printable name")
        return name

    @field_validator("host")
    @classmethod
    def validate_host(cls, host: str) -> str:
        return normalize_host(host)


class NewTarget(TargetInput):
    is_gateway: bool = Field(default=False, strict=True)


def _authority(value: str) -> tuple[str, int | None]:
    try:
        if any(c.isspace() for c in value) or any(c in value for c in "/?#@\\"):
            return "", None
        parsed = urlsplit("//" + value)
        return parsed.hostname or "", parsed.port
    except ValueError:
        return "", None


def _allowed_host(host: str, aliases: set[str]) -> bool:
    if host in aliases:
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _same_origin(request: Request, authority: tuple[str, int | None]) -> bool:
    if request.headers.get("sec-fetch-site") == "cross-site":
        return False
    origin = request.headers.get("origin")
    if origin is None:
        return True
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or parsed.path or parsed.query or parsed.fragment:
        return False
    origin_host, origin_port = _authority(parsed.netloc)
    default_port = 443 if parsed.scheme == "https" else 80
    return origin_host == authority[0] and (
        (origin_port or default_port) == (authority[1] or default_port)
    )


def _time_range(
    start: Annotated[float | None, Query(ge=0, le=253402300799)] = None,
    end: Annotated[float | None, Query(ge=0, le=253402300799)] = None,
) -> tuple[float, float]:
    end = time.time() if end is None else end
    start = max(0, end - 3600) if start is None else start
    if not math.isfinite(start) or not math.isfinite(end) or not 0 < end - start <= 366 * _DAY:
        raise HTTPException(422, "Select a valid time range of up to 366 days")
    return start, end


def _public_target(target: dict) -> dict:
    return {key: value for key, value in target.items() if key != "revision"}


def _missing_target() -> HTTPException:
    return HTTPException(404, "Target not found")


def _csv_content(storage: Storage, target_id: int, start: float, end: float):
    buffer = StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(("timestamp_utc", "status", "latency_ms", "jitter_ms"))
    yield buffer.getvalue()
    buffer.seek(0)
    buffer.truncate()
    for sample in storage.export_samples(target_id, start, end):
        stamp = datetime.fromtimestamp(sample["timestamp"], timezone.utc)
        writer.writerow((stamp.isoformat(timespec="milliseconds"), sample["status"],
                         sample["latency_ms"], sample["jitter_ms"]))
        if buffer.tell() >= 32768:
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate()
    if buffer.tell():
        yield buffer.getvalue()


def create_app(config: Settings, *, probe=ping, gateway=detect_gateway) -> FastAPI:
    storage = Storage(config.database)
    aliases = {"localhost", config.host.lower(), *config.trusted_hosts}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await asyncio.to_thread(storage.initialize)
        monitor = Monitor(storage, config.retention_days, probe)
        app.state.monitor = monitor
        task = asyncio.create_task(monitor.run())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            await asyncio.to_thread(storage.close)

    app = FastAPI(
        title="LagWatch", version=__version__, docs_url=None,
        redoc_url=None, openapi_url=None, lifespan=lifespan,
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, exc):
        detail = [{"loc": error["loc"], "msg": error["msg"]} for error in exc.errors()]
        return JSONResponse({"detail": detail}, status_code=422)

    @app.middleware("http")
    async def protect_local_dashboard(request: Request, call_next):
        authority = _authority(request.headers.get("host", ""))
        path = request.url.path
        if not _allowed_host(authority[0], aliases):
            response = JSONResponse({"detail": "Host not allowed"}, status_code=400)
        elif path.startswith("/api/") and not _same_origin(request, authority):
            response = JSONResponse({"detail": "Cross-origin request rejected"}, status_code=403)
        elif request.method in {"POST", "PUT"} and (
            request.headers.get("content-type", "").partition(";")[0].strip().lower()
            != "application/json"
        ):
            response = JSONResponse({"detail": "Send JSON with application/json"}, status_code=415)
        else:
            response = await call_next(request)
        response.headers["Content-Security-Policy"] = _CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(_STATIC / "index.html")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return FileResponse(_STATIC / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        return FileResponse(_STATIC / "sw.js", media_type="text/javascript")

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": __version__}

    @app.get("/api/gateway")
    def gateway_address():
        return {"host": gateway()}

    @app.get("/api/targets")
    def list_targets(include_archived: bool = False):
        return {"targets": [_public_target(t) for t in storage.targets(include_archived=include_archived)]}

    @app.post("/api/targets", status_code=201)
    async def add_target(target: NewTarget, request: Request):
        if target.is_gateway:
            detected = await asyncio.to_thread(gateway)
            if detected is None or target.host != detected:
                raise HTTPException(409, "Default gateway changed or is unavailable")
        try:
            created = await asyncio.to_thread(storage.create_target, target.model_dump())
        except TargetLimitError as exc:
            raise HTTPException(409, str(exc)) from exc
        request.app.state.monitor.wake()
        return _public_target(created)

    @app.put("/api/targets/{target_id}")
    async def update_target(target_id: TargetID, target: TargetInput, request: Request):
        values = target.model_dump()
        if "spike_threshold_ms" not in target.model_fields_set:
            del values["spike_threshold_ms"]
        updated = await asyncio.to_thread(storage.update_target, target_id, values)
        if updated is None:
            raise _missing_target()
        request.app.state.monitor.wake()
        return _public_target(updated)

    @app.delete("/api/targets/{target_id}", status_code=204)
    async def archive_target(target_id: TargetID, request: Request):
        if not await asyncio.to_thread(storage.archive_target, target_id):
            raise _missing_target()
        request.app.state.monitor.wake()
        return Response(status_code=204)

    @app.get("/api/outages")
    def outages(time_range: Annotated[tuple[float, float], Depends(_time_range)]):
        return storage.outages(*time_range)

    @app.get("/api/spikes")
    def spikes(
        time_range: Annotated[tuple[float, float], Depends(_time_range)],
        target_id: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    ):
        if target_id is not None and storage.get_target(target_id) is None:
            raise _missing_target()
        return storage.spikes(*time_range, target_id=target_id)

    @app.get("/api/targets/{target_id}/history")
    def history(
        target_id: TargetID,
        time_range: Annotated[tuple[float, float], Depends(_time_range)],
        series_only: bool = False,
    ):
        if storage.get_target(target_id) is None:
            raise _missing_target()
        return storage.history(target_id, *time_range, series_only=series_only)

    @app.get("/api/targets/{target_id}/export.csv")
    def export(
        target_id: TargetID,
        time_range: Annotated[tuple[float, float], Depends(_time_range)],
    ):
        if storage.get_target(target_id) is None:
            raise _missing_target()
        return StreamingResponse(
            _csv_content(storage, target_id, *time_range), media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="lagwatch-{target_id}.csv"'},
        )

    @app.get("/api/browser-probe", status_code=204)
    def browser_probe():
        return Response(status_code=204)

    app.mount("/static", StaticFiles(directory=_STATIC), name="static")
    return app


settings = Settings.from_env()
app = create_app(settings)
