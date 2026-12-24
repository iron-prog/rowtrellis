"""Separate worker/scheduler entrypoints, heartbeats, and graceful shutdown."""

import argparse
import logging
import signal
import tempfile
from datetime import timedelta
from pathlib import Path
from threading import Event, Thread
from time import time
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import Engine, delete
from sqlalchemy.dialects.postgresql import insert

from dataguard.auth.service import now
from dataguard.config import Settings
from dataguard.db import build_engine, database_ready
from dataguard.jobs.executor import execute_claim, limits
from dataguard.jobs.queue import NODE_STALE_SECONDS, claim_next, recover_expired
from dataguard.jobs.scheduler import dispatch_due
from dataguard.models import ProcessingNode

NodeKind = Literal["worker", "scheduler"]
LOG = logging.getLogger("dataguard.processing")


def touch_node(engine: Engine, ident: UUID, kind: NodeKind) -> None:
    with engine.begin() as conn:
        instant = now(conn)
        conn.execute(
            insert(ProcessingNode)
            .values(id=ident, kind=kind, last_seen_at=instant)
            .on_conflict_do_update(
                index_elements=[ProcessingNode.id], set_={"last_seen_at": instant}
            )
        )
        if kind == "scheduler":
            conn.execute(
                delete(ProcessingNode).where(
                    ProcessingNode.last_seen_at < instant - timedelta(days=7)
                )
            )


def heartbeat_path(kind: NodeKind) -> Path:
    return Path(tempfile.gettempdir()) / f"dataguard-{kind}-heartbeat"


def heartbeat(
    engine: Engine, ident: UUID, kind: NodeKind, stop: Event, path: Path | None = None
) -> None:
    target = path or heartbeat_path(kind)
    while not stop.is_set():
        try:
            if database_ready(engine):
                touch_node(engine, ident, kind)
                # Local per-container freshness marker. No secrets or work data.
                target.write_text(str(ident), encoding="ascii")
        except Exception:
            LOG.warning("heartbeat unavailable")
        stop.wait(5)


def local_healthy(path: Path) -> bool:
    try:
        age = time() - path.stat().st_mtime
        return 0 <= age < NODE_STALE_SECONDS
    except OSError:
        return False


def tick(engine: Engine, settings: Settings, kind: NodeKind) -> bool:
    if kind == "scheduler":
        with engine.begin() as conn:
            limits(conn, settings)
            return dispatch_due(conn, settings)
    with engine.begin() as conn:
        limits(conn, settings)
        recovered = recover_expired(conn)
        claim = claim_next(conn, settings)
    if recovered:
        LOG.info("recovered %d expired claims", recovered)
    if claim is None:
        return bool(recovered)
    result = execute_claim(engine, settings, claim)
    # Only job identity and lifecycle state: no filenames, notes, inputs, tokens,
    # DB exception strings or connection URLs.
    LOG.info("job %s %s", claim.job_id, result)
    return True


def serve(engine: Engine, settings: Settings, kind: NodeKind, stop: Event) -> None:
    ident = uuid4()
    target = heartbeat_path(kind)
    target.unlink(missing_ok=True)
    watcher_stop = Event()
    watcher = Thread(
        target=heartbeat,
        args=(engine, ident, kind, watcher_stop, target),
        daemon=True,
        name="processing-heartbeat",
    )
    watcher.start()
    backoff = settings.job_poll_seconds
    try:
        while not stop.is_set():
            try:
                if not database_ready(engine):
                    stop.wait(min(10, backoff))
                    backoff = min(10, backoff * 2)
                    continue
                worked = tick(engine, settings, kind)
                backoff = settings.job_poll_seconds
                if not worked:
                    stop.wait(backoff)
            except Exception:
                LOG.warning("%s tick unavailable; will retry", kind)
                stop.wait(min(10, backoff))
                backoff = min(10, backoff * 2)
    finally:
        watcher_stop.set()
        watcher.join(timeout=10)
        target.unlink(missing_ok=True)
        try:
            with engine.begin() as conn:
                limits(conn, settings)
                conn.execute(delete(ProcessingNode).where(ProcessingNode.id == ident))
        except Exception:
            LOG.warning("node shutdown cleanup unavailable; heartbeat will expire")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=["worker", "scheduler"])
    parser.add_argument("--health", action="store_true", help="Check this container's heartbeat")
    parser.add_argument(
        "--once", action="store_true", help="Process one claim/dispatch, without a daemon"
    )
    args = parser.parse_args()
    kind: NodeKind = args.kind
    if args.health:
        raise SystemExit(0 if local_healthy(heartbeat_path(kind)) else 1)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = Settings()
    engine = build_engine(settings)
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        if args.once:
            if not database_ready(engine):
                raise SystemExit("Database migration unavailable")
            tick(engine, settings, kind)
        else:
            serve(engine, settings, kind, stop)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
