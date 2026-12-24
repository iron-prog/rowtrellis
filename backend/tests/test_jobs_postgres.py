"""Real PostgreSQL durability, concurrency, security and scheduling regressions."""
# ruff: noqa: F811

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier, Event
from time import sleep
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import OperationalError
from test_http_postgres import (
    EXAMPLES,
    MAPPING,
    call,
    make_dataset,
    setup,  # noqa: F401
    token,
)
from test_postgres import pg  # noqa: F401

from dataguard.auth.service import AccessError, set_active, set_member
from dataguard.http.scope import authorized
from dataguard.ingestion.types import IngestionError
from dataguard.jobs import executor
from dataguard.jobs.queue import claim_next, enqueue, recover_expired
from dataguard.jobs.runtime import tick, touch_node
from dataguard.jobs.scheduler import dispatch_due
from dataguard.jobs.types import IngestTask
from dataguard.models import JobSchedule, ProcessingJob, ProcessingNode, Submission, ValidationRun

pytestmark = pytest.mark.postgres


def context(setup, pg, tmp_path):
    client, engine, ids, workspace, other = setup
    tokens = {role: token(client, role) for role in ids}
    _, dataset, contract = make_dataset(client, workspace, tokens["admin"])
    settings = pg[2].model_copy(update={"storage_dir": tmp_path, "job_poll_seconds": 0.1})
    return client, engine, ids, workspace, other, tokens, dataset, contract, settings


def upload(dataset, file="inventory-baseline.csv", feed="full"):
    return {
        "kind": "ingest",
        "dataset_id": dataset,
        "filename": file,
        "mapping": MAPPING,
        "feed_mode": feed,
        "file_base64": base64.b64encode((EXAMPLES / file).read_bytes()).decode(),
    }


def queued(client, workspace, bearer, task, key=None, at=None, status=202):
    body = {"request_id": str(key or uuid4()), "task": task}
    if at is not None:
        body["run_at"] = at.isoformat()
    return call(client, "POST", f"/v1/workspaces/{workspace}/jobs", bearer, body, status)


def detail(client, workspace, bearer, job):
    return call(client, "GET", f"/v1/workspaces/{workspace}/jobs/{job['job_id']}", bearer)


def work(engine, settings, job=None):
    with engine.begin() as conn:
        claim = claim_next(conn, settings)
    assert claim is not None
    if job is not None:
        assert str(claim.job_id) == job["job_id"]
    return executor.execute_claim(engine, settings, claim)


def expedite(engine, job_id, column="available_at"):
    with engine.begin() as conn:
        conn.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id == UUID(job_id))
            .values({column: func.clock_timestamp() - text("interval '1 second'")})
        )


def test_async_full_delta_approval_and_isolation(setup, pg, tmp_path):
    c, e, ids, w, other, t, ds, contract, cfg = context(setup, pg, tmp_path)
    foreign = make_dataset(c, other, t["outsider"])[1]
    queued(c, w, t["writer"], upload(foreign), status=404)
    queued(c, w, t["viewer"], upload(ds), status=403)
    queued(c, w, t["outsider"], upload(ds), status=404)
    prefix = f"/v1/workspaces/{w}"
    for version, file, feed in [
        (1, "inventory-baseline.csv", "full"),
        (2, "inventory-next-delta.csv", "delta"),
    ]:
        key = uuid4()
        job = queued(c, w, t["writer"], upload(ds, file, feed), key)
        assert (
            job["status"] == "queued"
            and not {"payload", "upload_bytes", "lease_token"} & job.keys()
        )
        assert queued(c, w, t["writer"], upload(ds, file, feed), key)["job_id"] == job["job_id"]
        queued(c, w, t["admin"], upload(ds, file, feed), key, status=409)
        queued(
            c,
            w,
            t["writer"],
            upload(ds, file, "full" if feed == "delta" else "delta"),
            key,
            status=409,
        )
        call(c, "GET", f"/v1/workspaces/{other}/jobs/{job['job_id']}", t["outsider"], status=404)
        assert work(e, cfg, job) == "succeeded"
        staged = detail(c, w, t["viewer"], job)
        sub = staged["result"]["submission_id"]
        assert staged["attempts"] == 1
        with e.connect() as conn:
            stored = conn.execute(
                select(ProcessingJob.payload, ProcessingJob.upload_bytes).where(
                    ProcessingJob.id == UUID(job["job_id"])
                )
            ).one()
            assert stored.payload == {} and stored.upload_bytes is None
        # Replaying an accepted enqueue cannot create a second submission.
        assert queued(c, w, t["writer"], upload(ds, file, feed), key)["status"] == "succeeded"
        validation = queued(
            c, w, t["writer"], {"kind": "validate", "submission_id": sub, "contract_id": contract}
        )
        assert work(e, cfg, validation) == "succeeded"
        run = detail(c, w, t["writer"], validation)["result"]["validation_run_id"]
        comparison = queued(c, w, t["writer"], {"kind": "compare", "run_id": run})
        assert work(e, cfg, comparison) == "succeeded"
        comp = detail(c, w, t["viewer"], comparison)["result"]["comparison_id"]
        task = {"kind": "approve", "comparison_id": comp, "note": "QA review"}
        queued(c, w, t["writer"], task, status=403)
        queued(c, w, t["reviewer"], task, at=datetime.now(UTC), status=422)
        approval = queued(c, w, t["reviewer"], task)
        assert work(e, cfg, approval) == "succeeded"
        decision = detail(c, w, t["viewer"], approval)["result"]
        assert decision["snapshot_version"] == version
        head = call(c, "GET", f"{prefix}/datasets/{ds}/head", t["viewer"])
        assert head["snapshot_id"] == decision["snapshot_id"]
        report = call(c, "GET", f"{prefix}/decisions/{decision['decision_id']}", t["viewer"])
        assert report["actor"] == f"user:{ids['reviewer']}"
        if version == 2:
            changes = call(c, "GET", f"{prefix}/comparisons/{comp}", t["viewer"])
            assert changes["counts"]["carried"] == 2
    result = call(c, "GET", prefix + "/jobs/summary", t["viewer"])
    assert result["counts"] == {"succeeded": 8}
    assert result["oldest_due_at"] is None
    listing = call(c, "GET", prefix + "/jobs?status=succeeded&limit=2", t["viewer"])
    assert len(listing["items"]) == 2 and listing["next_offset"] == 2
    assert call(c, "GET", f"/v1/workspaces/{other}/jobs", t["outsider"])["items"] == []


def test_delayed_cancellation_capacity_and_validation(setup, pg, tmp_path):
    c, e, _, w, _, t, ds, _, cfg = context(setup, pg, tmp_path)
    future = datetime.now(UTC) + timedelta(minutes=5)
    job = queued(c, w, t["writer"], upload(ds), at=future)
    with e.begin() as conn:
        assert claim_next(conn, cfg) is None
    path = f"/v1/workspaces/{w}/jobs/{job['job_id']}/cancel"
    call(c, "POST", path, t["reviewer"], status=403)
    call(c, "POST", path, t["viewer"], status=403)
    assert call(c, "POST", path, t["writer"])["status"] == "cancelled"
    assert call(c, "POST", path, t["admin"])["status"] == "cancelled"
    with e.connect() as conn:
        assert (
            conn.scalar(
                select(ProcessingJob.upload_bytes).where(ProcessingJob.id == UUID(job["job_id"]))
            )
            is None
        )
    queued(c, w, t["writer"], upload(ds), at=datetime.now(UTC) + timedelta(days=31), status=422)
    malformed = upload(ds) | {"file_base64": "bad!"}
    queued(c, w, t["writer"], malformed, status=422)
    raw = b"SKU\nA\n"
    import hashlib

    from dataguard.ingestion.types import MappingSpec

    task = IngestTask(
        kind="ingest",
        dataset_id=UUID(ds),
        filename="small.csv",
        mapping=MappingSpec.model_validate(MAPPING),
        feed_mode="full",
        file_sha256=hashlib.sha256(raw).hexdigest(),
    )
    limited = cfg.model_copy(update={"job_max_pending_workspace": 1, "job_max_pending_global": 1})
    key = uuid4()
    with authorized(e, t["writer"], w, "write") as access:
        first = enqueue(access, limited, task, key, upload_bytes=raw)
    with authorized(e, t["writer"], w, "write") as access:
        assert enqueue(access, limited, task, key, upload_bytes=raw)["job_id"] == first["job_id"]
        with pytest.raises(AccessError, match="capacity"):
            enqueue(access, limited, task, uuid4(), upload_bytes=raw)
        with pytest.raises(AccessError, match="digest"):
            enqueue(access, limited, task, uuid4(), upload_bytes=b"wrong")
    assert work(e, cfg) == "failed"  # incomplete source mapping is a permanent business error
    assert detail(c, w, t["writer"], first)["attempts"] == 1


def test_concurrent_idempotency_and_distinct_claims(setup, pg, tmp_path):
    c, e, _, w, _, t, ds, _, cfg = context(setup, pg, tmp_path)
    key = uuid4()
    gate = Barrier(4)

    def submit(_):
        gate.wait(timeout=10)
        return queued(c, w, t["writer"], upload(ds), key)["job_id"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(submit, range(4)))) == 1
    jobs = [queued(c, w, t["writer"], upload(ds)) for _ in range(3)]
    gate = Barrier(4)

    def consume(_):
        gate.wait(timeout=10)
        with e.begin() as conn:
            claim = claim_next(conn, cfg)
        assert claim is not None
        return claim.job_id, executor.execute_claim(e, cfg, claim)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(consume, range(4)))
    assert len({r[0] for r in results}) == 4
    assert all(r[1] == "succeeded" for r in results)
    assert all(detail(c, w, t["writer"], j)["status"] == "succeeded" for j in jobs)
    with e.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(Submission)) == 4


def test_expired_claim_recovery_fencing_and_exhaustion(setup, pg, tmp_path):
    c, e, _, w, _, t, ds, _, cfg = context(setup, pg, tmp_path)
    job = queued(c, w, t["writer"], upload(ds))
    with e.begin() as conn:
        old = claim_next(conn, cfg)
    assert old
    expedite(e, job["job_id"], "lease_until")
    with e.begin() as conn:
        assert recover_expired(conn) == 1
        assert claim_next(conn, cfg) is None  # backoff
    assert executor.execute_claim(e, cfg, old) == "lost"
    expedite(e, job["job_id"])
    with e.begin() as conn:
        new = claim_next(conn, cfg)
    assert new and new.token != old.token
    assert executor.execute_claim(e, cfg, old) == "lost"
    assert executor.execute_claim(e, cfg, new) == "succeeded"
    assert detail(c, w, t["viewer"], job)["attempts"] == 2
    assert executor.execute_claim(e, cfg, new) == "lost"
    failed = queued(c, w, t["writer"], upload(ds))
    with e.begin() as conn:
        conn.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id == UUID(failed["job_id"]))
            .values(max_attempts=1)
        )
        assert claim_next(conn, cfg)
    expedite(e, failed["job_id"], "lease_until")
    with e.begin() as conn:
        assert recover_expired(conn) == 1
        assert (
            conn.scalar(
                select(ProcessingJob.upload_bytes).where(ProcessingJob.id == UUID(failed["job_id"]))
            )
            is None
        )
        assert conn.scalar(select(func.count()).select_from(Submission)) == 1
    assert detail(c, w, t["viewer"], failed)["error_code"] == "worker_lease_expired"
    assert detail(c, w, t["viewer"], failed)["status"] == "failed"


def test_expired_inflight_lock_cannot_be_stolen_or_cancelled(setup, pg, tmp_path, monkeypatch):
    c, e, _, w, _, t, ds, _, cfg = context(setup, pg, tmp_path)
    job = queued(c, w, t["writer"], upload(ds))
    with e.begin() as conn:
        claim = claim_next(conn, cfg)
        assert claim
        conn.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id == claim.job_id)
            .values(lease_until=func.clock_timestamp() + text("interval '2 seconds'"))
        )
    entered, release = Event(), Event()
    original = executor.run_task

    def slow(conn, row, settings):
        entered.set()
        assert release.wait(timeout=15)
        return original(conn, row, settings)

    monkeypatch.setattr(executor, "run_task", slow)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(executor.execute_claim, e, cfg, claim)
        try:
            assert entered.wait(timeout=10)
            sleep(2.1)
            with e.begin() as conn:
                assert recover_expired(conn) == 0 and claim_next(conn, cfg) is None
            call(
                c, "POST", f"/v1/workspaces/{w}/jobs/{job['job_id']}/cancel", t["admin"], status=409
            )
        finally:
            release.set()
        assert task.result(timeout=15) == "succeeded"
    assert detail(c, w, t["writer"], job)["status"] == "succeeded"


def test_transaction_rollback_retry_and_permanent_error(setup, pg, tmp_path, monkeypatch):
    c, e, _, w, _, t, ds, contract, cfg = context(setup, pg, tmp_path)
    job = queued(c, w, t["writer"], upload(ds))
    original = executor.run_task

    def fail_after_write(conn, row, settings):
        original(conn, row, settings)
        raise OperationalError("synthetic", None, Exception("private marker"))

    monkeypatch.setattr(executor, "run_task", fail_after_write)
    assert work(e, cfg, job) == "queued"
    with e.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(Submission)) == 0
        assert (
            conn.scalar(
                select(ProcessingJob.upload_bytes).where(ProcessingJob.id == UUID(job["job_id"]))
            )
            is not None
        )
    assert "private marker" not in str(detail(c, w, t["writer"], job))
    monkeypatch.setattr(executor, "run_task", original)
    expedite(e, job["job_id"])
    assert work(e, cfg, job) == "succeeded"
    sub = detail(c, w, t["writer"], job)["result"]["submission_id"]
    pipeline = queued(
        c, w, t["writer"], {"kind": "process", "submission_id": sub, "contract_id": contract}
    )

    def fail_comparison(*args, **kwargs):
        raise IngestionError("synthetic_comparison_failure", "private marker")

    monkeypatch.setattr(executor, "create_comparison", fail_comparison)
    assert work(e, cfg, pipeline) == "failed"
    assert detail(c, w, t["writer"], pipeline)["error_code"] == "synthetic_comparison_failure"
    with e.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(ValidationRun)) == 0
        assert (
            conn.scalar(select(Submission.status).where(Submission.id == UUID(sub))) == "received"
        )


def test_execution_rechecks_live_authority_not_login_session(setup, pg, tmp_path):
    c, e, ids, w, _, t, ds, _, cfg = context(setup, pg, tmp_path)
    job = queued(c, w, t["writer"], upload(ds))
    call(c, "POST", "/v1/auth/logout", t["writer"], status=204)
    assert work(e, cfg, job) == "succeeded"
    writer = token(c, "writer")
    job2 = queued(c, w, writer, upload(ds))
    with e.begin() as conn:
        set_member(conn, w, ids["writer"], "viewer")
    assert work(e, cfg, job2) == "failed"
    assert detail(c, w, t["admin"], job2)["error_code"] == "job_authorization_revoked"
    with e.begin() as conn:
        set_member(conn, w, ids["writer"], "contributor")
    job3 = queued(c, w, writer, upload(ds))
    with e.begin() as conn:
        set_active(conn, ids["writer"], False)
    assert work(e, cfg, job3) == "failed"
    assert detail(c, w, t["admin"], job3)["error_code"] == "job_authorization_revoked"


def test_recurring_scheduling_coalesces_and_prepares_only(setup, pg, tmp_path):
    c, e, ids, w, other, t, ds, _, cfg = context(setup, pg, tmp_path)
    prefix = f"/v1/workspaces/{w}"
    path = f"{prefix}/datasets/{ds}/schedule"
    settings = {"interval_minutes": 1, "enabled": True}
    call(c, "PUT", path, t["writer"], settings, 403)
    call(c, "PUT", path, t["outsider"], settings, 404)
    schedule = call(c, "PUT", path, t["admin"], settings)
    with e.begin() as conn:
        assert dispatch_due(conn, cfg)
    schedules = call(c, "GET", prefix + "/schedules", t["viewer"])["items"]
    assert schedules[0]["last_status"] == "no_pending"
    assert call(c, "GET", f"/v1/workspaces/{other}/schedules", t["outsider"])["items"] == []
    stage = queued(c, w, t["writer"], upload(ds))
    assert work(e, cfg, stage) == "succeeded"
    sub = detail(c, w, t["writer"], stage)["result"]["submission_id"]

    def due():
        with e.begin() as conn:
            conn.execute(
                update(JobSchedule)
                .where(JobSchedule.id == UUID(schedule["schedule_id"]))
                .values(next_run_at=func.clock_timestamp() - text("interval '3 hours'"))
            )

    due()
    gate = Barrier(2)

    def dispatch(_):
        gate.wait(timeout=10)
        with e.begin() as conn:
            return dispatch_due(conn, cfg)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(dispatch, range(2))) == [False, True]
    jobs = call(c, "GET", prefix + "/jobs?status=queued", t["viewer"])["items"]
    assert len(jobs) == 1 and jobs[0]["kind"] == "process"
    assert jobs[0]["target_submission_id"] == sub
    due()
    with e.begin() as conn:
        assert dispatch_due(conn, cfg)
    assert call(c, "GET", prefix + "/schedules", t["viewer"])["items"][0]["last_status"] == "busy"
    assert work(e, cfg, jobs[0]) == "succeeded"
    result = detail(c, w, t["viewer"], jobs[0])["result"]
    assert result["outcome"] == "pass" and result["comparison_id"]
    assert call(c, "GET", f"{prefix}/datasets/{ds}/snapshots", t["viewer"])["snapshots"] == []
    due()
    with e.begin() as conn:
        assert dispatch_due(conn, cfg)
    assert (
        call(c, "GET", prefix + "/schedules", t["viewer"])["items"][0]["last_status"]
        == "no_pending"
    )
    paused = call(c, "PUT", path, t["admin"], settings | {"enabled": False})
    assert not paused["enabled"]
    with e.begin() as conn:
        assert not dispatch_due(conn, cfg)
    call(c, "PUT", path, t["admin"], settings)
    with e.begin() as conn:
        set_member(conn, w, ids["writer"], "admin")
        set_member(conn, w, ids["admin"], "viewer")
        assert dispatch_due(conn, cfg)
    schedule = call(c, "GET", prefix + "/schedules", t["writer"])["items"][0]
    assert not schedule["enabled"] and schedule["last_status"] == "owner_revoked"


def test_processing_health_and_runtime_tick(setup, pg, tmp_path):
    c, e, _, w, _, t, ds, _, cfg = context(setup, pg, tmp_path)
    assert c.get("/health/processing").status_code == 503
    try:
        worker, scheduler = uuid4(), uuid4()
        touch_node(e, worker, "worker")
        assert c.get("/health/processing").status_code == 503
        touch_node(e, scheduler, "scheduler")
        assert c.get("/health/processing").status_code == 200
        job = queued(c, w, t["writer"], upload(ds))
        assert tick(e, cfg, "worker")
        assert detail(c, w, t["viewer"], job)["status"] == "succeeded"
        assert not tick(e, cfg, "worker")
        assert not tick(e, cfg, "scheduler")
        with e.begin() as conn:
            conn.execute(
                update(ProcessingNode)
                .where(ProcessingNode.id == worker)
                .values(last_seen_at=func.clock_timestamp() - text("interval '31 seconds'"))
            )
        assert c.get("/health/processing").status_code == 503
    finally:
        with e.begin() as conn:
            conn.execute(text("TRUNCATE processing_nodes"))


def test_process_death_after_business_writes_recovers_once(setup, pg, tmp_path):
    """A separate OS process dies with uncommitted domain effects and a durable claim."""
    import os
    import subprocess
    import sys

    c, e, _, w, _, t, ds, _, cfg = context(setup, pg, tmp_path)
    job = queued(c, w, t["writer"], upload(ds))
    program = """
import os
from dataguard.config import Settings
from dataguard.db import build_engine
from dataguard.jobs import executor
from dataguard.jobs.queue import claim_next
settings = Settings()
engine = build_engine(settings)
with engine.begin() as conn:
    claim = claim_next(conn, settings)
assert claim is not None
original = executor.run_task
def crash(conn, row, cfg):
    original(conn, row, cfg)
    os._exit(77)
executor.run_task = crash
executor.execute_claim(engine, settings, claim)
raise SystemExit(1)
"""
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", program],
        env={**os.environ, "DATAGUARD_STORAGE_DIR": str(tmp_path)},
        timeout=30,
        check=False,
    )
    assert result.returncode == 77
    assert detail(c, w, t["viewer"], job)["status"] == "running"
    with e.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(Submission)) == 0
    expedite(e, job["job_id"], "lease_until")
    with e.begin() as conn:
        assert recover_expired(conn) == 1
    expedite(e, job["job_id"])
    assert work(e, cfg, job) == "succeeded"
    assert detail(c, w, t["viewer"], job)["attempts"] == 2
    with e.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(Submission)) == 1


def test_production_metrics_and_original_archive_real_database(setup, pg, tmp_path):
    from io import BytesIO

    from dataguard.operations.metrics import operational_rows
    from dataguard.operations.storage import (
        check_originals,
        export_originals,
        references,
        restore_originals,
    )

    c, e, _, w, _, t, ds, _, cfg = context(setup, pg, tmp_path)
    finished = queued(c, w, t["writer"], upload(ds))
    assert work(e, cfg, finished) == "succeeded"
    queued(c, w, t["writer"], upload(ds))
    rows = "\n".join(operational_rows(e, tmp_path))
    assert "dataguard_database_ready 1" in rows
    assert 'dataguard_jobs{status="succeeded"} 1' in rows
    assert 'dataguard_jobs{status="queued"} 1' in rows
    assert "dataguard_storage_ready 1" in rows
    assert 'dataguard_processing_nodes{kind="worker"} 0' in rows
    assert str(w) not in rows and ds not in rows
    with e.connect() as conn:
        expected = references(conn)
    assert len(expected) == 1
    archive = BytesIO()
    export_originals(tmp_path, expected, archive)
    destination = tmp_path / "restore"
    destination.mkdir()
    archive.seek(0)
    restore_originals(destination, expected, archive)
    check_originals(destination, expected)
