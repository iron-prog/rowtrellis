"""Fast deterministic checks of operational lifecycle and sanitized retries."""

import os
from datetime import UTC, datetime
from threading import Event
from time import time
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError, TimeoutError

from dataguard.config import Settings
from dataguard.ingestion.types import IngestionError
from dataguard.jobs import runtime
from dataguard.jobs.executor import classify_error
from dataguard.jobs.scheduler import next_occurrence


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (IngestionError("storage_error", "secret"), ("storage_error", True)),
        (IngestionError("invalid_rows", "secret"), ("invalid_rows", False)),
        (OperationalError("secret", {}, Exception("secret")), ("database_unavailable", True)),
        (TimeoutError("secret"), ("database_unavailable", True)),
        (
            DBAPIError("secret", {}, Exception("secret"), connection_invalidated=True),
            ("database_unavailable", True),
        ),
        (IntegrityError("secret", {}, Exception("secret")), ("database_error", False)),
        (RuntimeError("secret"), ("internal_error", False)),
    ],
)
def test_retry_classification_redacts_exception_details(error, expected):
    assert classify_error(error) == expected


def test_sqlstate_retry():
    class Deadlock(Exception):
        sqlstate = "40P01"

    assert classify_error(DBAPIError("secret", {}, Deadlock())) == ("database_retryable", True)


def test_fixed_cadence_coalesces_delayed_occurrences():
    due = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    assert next_occurrence(due, due, 10) == due.replace(minute=10)
    assert next_occurrence(due, due.replace(hour=3, minute=5), 10) == due.replace(hour=3, minute=10)


def test_heartbeat_local_freshness_and_shutdown(tmp_path, monkeypatch):
    path = tmp_path / "heartbeat"
    assert not runtime.local_healthy(path)
    stop = Event()
    touch = MagicMock()
    monkeypatch.setattr(runtime, "database_ready", lambda _: True)
    monkeypatch.setattr(runtime, "touch_node", touch)
    monkeypatch.setattr(stop, "wait", lambda _: stop.set())
    ident = uuid4()
    engine = MagicMock()
    runtime.heartbeat(engine, ident, "worker", stop, path)
    touch.assert_called_once_with(engine, ident, "worker")
    assert path.read_text() == str(ident)
    assert runtime.local_healthy(path)
    stale = time() - 60
    os.utime(path, (stale, stale))
    assert not runtime.local_healthy(path)


def test_serve_recovers_after_database_unavailable_and_tick_error(tmp_path, monkeypatch):
    target = tmp_path / "heartbeat"
    engine = MagicMock()
    stop = Event()
    thread = MagicMock()
    monkeypatch.setattr(runtime, "heartbeat_path", lambda _: target)
    monkeypatch.setattr(runtime, "Thread", lambda **_: thread)
    monkeypatch.setattr(runtime, "database_ready", MagicMock(side_effect=[False, True, True]))
    monkeypatch.setattr(runtime, "limits", MagicMock())
    waits = []

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 3:
            stop.set()

    monkeypatch.setattr(stop, "wait", wait)
    tick = MagicMock(side_effect=[OSError("secret database detail"), False])
    monkeypatch.setattr(runtime, "tick", tick)
    runtime.serve(engine, Settings(job_poll_seconds=1), "worker", stop)
    assert waits == [1, 2, 1]
    assert tick.call_count == 2
    thread.start.assert_called_once()
    thread.join.assert_called_once()
    engine.begin.assert_called_once()
    assert not target.exists()
