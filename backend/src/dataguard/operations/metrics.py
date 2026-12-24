"""Bounded process metrics and global operational gauges, never tenant data."""

import json
import logging
import shutil
from collections import Counter
from pathlib import Path
from threading import Lock
from time import monotonic
from uuid import uuid4

from sqlalchemy import Engine, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from dataguard import SCHEMA_REVISION
from dataguard.jobs.queue import node_counts
from dataguard.models import JobSchedule, ProcessingJob
from dataguard.operations.storage import storage_ready

LOG = logging.getLogger("dataguard.http")
BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 15, 60, 120)
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"}
STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")


class RequestMetrics:
    def __init__(self) -> None:
        self.lock = Lock()
        self.requests: Counter[tuple[str, int]] = Counter()
        self.buckets = [0] * len(BUCKETS)
        self.duration = 0.0
        self.inflight = 0

    def start(self) -> None:
        with self.lock:
            self.inflight += 1

    def finish(self, method: str, status: int, duration: float) -> None:
        with self.lock:
            self.inflight -= 1
            self.requests[method if method in METHODS else "OTHER", status // 100] += 1
            self.duration += duration
            for i, upper in enumerate(BUCKETS):
                if duration <= upper:
                    self.buckets[i] += 1

    def render(self) -> list[str]:
        with self.lock:
            rows = [
                "# TYPE dataguard_http_requests_total counter",
                *(
                    f'dataguard_http_requests_total{{method="{method}",'
                    f'status_class="{status}xx"}} {count}'
                    for (method, status), count in sorted(self.requests.items())
                ),
                "# TYPE dataguard_http_in_flight gauge",
                f"dataguard_http_in_flight {self.inflight}",
                "# TYPE dataguard_http_request_duration_seconds histogram",
                *(
                    f'dataguard_http_request_duration_seconds_bucket{{le="{upper:g}"}} {count}'
                    for upper, count in zip(BUCKETS, self.buckets, strict=True)
                ),
                'dataguard_http_request_duration_seconds_bucket{le="+Inf"} '
                f"{self.requests.total()}",
                f"dataguard_http_request_duration_seconds_count {self.requests.total()}",
                f"dataguard_http_request_duration_seconds_sum {self.duration:.9f}",
            ]
        return rows


class RequestTelemetry:
    """Generate trusted IDs and log only bounded metadata in production."""

    def __init__(self, app: ASGIApp, metrics: RequestMetrics, log_requests: bool):
        self.app = app
        self.metrics = metrics
        self.log_requests = log_requests

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        start = monotonic()
        status = 500
        started = False
        count = scope["path"] != "/metrics"
        if count:
            self.metrics.start()

        async def wrapped(message: Message) -> None:
            nonlocal status, started
            if message["type"] == "http.response.start":
                status = message["status"]
                started = True
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != b"x-request-id"
                ]
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, wrapped)
        except Exception:
            if not self.log_requests:
                raise
            if started:
                # An interrupted response cannot be replaced with a new status.
                # Do not let exception messages/arguments enter Uvicorn logs.
                raise RuntimeError("Response interrupted") from None
            await JSONResponse(
                {"error": "internal_error", "message": "Unexpected server error"},
                status_code=500,
                headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
            )(scope, receive, wrapped)
        finally:
            elapsed = max(0, monotonic() - start)
            method = scope["method"] if scope["method"] in METHODS else "OTHER"
            if count:
                self.metrics.finish(method, status, elapsed)
            if self.log_requests and count:
                # FastAPI's route template is defined in code; never log scope.path,
                # query strings, headers, exception messages or private request body.
                route = getattr(scope.get("route"), "path", "unmatched")
                LOG.info(
                    json.dumps(
                        {
                            "event": "http_request",
                            "request_id": request_id,
                            "method": method,
                            "route": route,
                            "status": status,
                            "duration_ms": round(elapsed * 1000, 2),
                        },
                        separators=(",", ":"),
                    )
                )


def gauge(name: str, value: int | float) -> list[str]:
    return [f"# TYPE {name} gauge", f"{name} {value}"]


def operational_rows(engine: Engine, storage: Path) -> list[str]:
    """A single bounded read; a scrape survives DB or storage outages."""
    rows: list[str] = []
    try:
        with engine.connect() as conn:
            conn.execute(text("SET LOCAL statement_timeout = '2s'"))
            revision = list(conn.execute(text("SELECT version_num FROM alembic_version")).scalars())
            if revision != [SCHEMA_REVISION]:
                raise ValueError("Schema unavailable")
            counts = dict(
                conn.execute(
                    select(ProcessingJob.status, func.count()).group_by(ProcessingJob.status)
                )
                .tuples()
                .all()
            )
            due = conn.scalar(
                select(func.min(ProcessingJob.available_at)).where(
                    ProcessingJob.status == "queued",
                    ProcessingJob.available_at <= func.clock_timestamp(),
                )
            )
            current = conn.scalar(select(func.clock_timestamp()))
            oldest = (
                max(0.0, (current - due).total_seconds())
                if due is not None and current is not None
                else 0.0
            )
            failed = conn.scalar(
                select(func.count())
                .select_from(ProcessingJob)
                .where(
                    ProcessingJob.status == "failed",
                    ProcessingJob.finished_at >= func.clock_timestamp() - text("interval '1 hour'"),
                )
            )
            schedules = conn.scalar(
                select(func.count()).select_from(JobSchedule).where(JobSchedule.enabled.is_(True))
            )
            nodes = node_counts(conn)
        rows += gauge("dataguard_database_ready", 1)
        rows += ["# TYPE dataguard_jobs gauge"] + [
            f'dataguard_jobs{{status="{status}"}} {counts.get(status, 0)}' for status in STATUSES
        ]
        rows += gauge("dataguard_oldest_due_job_seconds", oldest)
        rows += gauge("dataguard_jobs_failed_last_hour", int(failed or 0))
        rows += gauge("dataguard_schedules_enabled", int(schedules or 0))
        rows += ["# TYPE dataguard_processing_nodes gauge"] + [
            f'dataguard_processing_nodes{{kind="{kind}"}} {nodes[kind]}'
            for kind in ("worker", "scheduler")
        ]
    except (SQLAlchemyError, ValueError, TypeError):
        rows += gauge("dataguard_database_ready", 0)
    try:
        if not storage_ready(storage):
            raise OSError("Storage unavailable")
        disk = shutil.disk_usage(storage)
        rows += gauge("dataguard_storage_available_bytes", disk.free)
        rows += gauge("dataguard_storage_capacity_bytes", disk.total)
        rows += gauge("dataguard_storage_ready", 1)
    except OSError:
        rows += gauge("dataguard_storage_ready", 0)
    return rows
