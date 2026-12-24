"""Customer-facing release safeguards exercised against real PostgreSQL."""
# ruff: noqa: F811

import hashlib
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_http_postgres import call, make_dataset, setup, stage, token  # noqa: F401
from test_jobs_postgres import queued, upload, work
from test_postgres import pg  # noqa: F401
from test_production_operator import ops

from dataguard.api import create_app
from dataguard.jobs.queue import claim_next
from dataguard.models import AuditEvent, ProcessingJob, Submission
from dataguard.operations.quota import usage

pytestmark = pytest.mark.postgres


def test_workspace_caps_are_atomic_and_isolated(setup, pg, tmp_path):
    c, engine, _, w, other = setup
    admin = token(c, "admin")
    outsider = token(c, "outsider")
    _, ds, _ = make_dataset(c, w, admin)
    cfg = pg[2].model_copy(
        update={
            "storage_dir": tmp_path,
            "workspace_max_artifacts": 4,
            "workspace_max_source_bytes": 1,
            "workspace_max_jobs": 1,
        }
    )
    prefix = f"/v1/workspaces/{w}"
    with TestClient(create_app(cfg, engine=engine)) as limited:

        def add_supplier(i):
            return limited.post(
                prefix + "/suppliers",
                json={"name": f"Extra {i}"},
                headers={"Authorization": "Bearer " + admin},
            )

        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(add_supplier, range(2)))
        assert sorted(r.status_code for r in replies) == [201, 409]
        counts = call(limited, "GET", prefix + "/usage", admin)
        assert counts["artifacts"] == {"used": 4, "limit": 4}
        call(limited, "GET", prefix + "/usage", outsider, status=404)
        assert (
            call(limited, "GET", f"/v1/workspaces/{other}/usage", outsider)["artifacts"]["used"]
            == 0
        )
        payload = upload(ds)
        sync = {k: v for k, v in payload.items() if k not in ("kind", "dataset_id")}
        assert (
            call(limited, "POST", f"{prefix}/datasets/{ds}/submissions", admin, sync, 409)["error"]
            == "workspace_quota"
        )
        key = uuid4()
        first = queued(limited, w, admin, payload, key)
        assert queued(limited, w, admin, payload, key)["job_id"] == first["job_id"]
        assert work(engine, cfg, first) == "failed"
        detail = call(limited, "GET", prefix + "/jobs/" + first["job_id"], admin)
        assert detail["error_code"] == "workspace_quota"
        queued(limited, w, admin, payload, status=429)
    with engine.connect() as conn:
        assert conn.scalar(select(Submission.id)) is None
        assert usage(conn, w, cfg)["source_bytes"]["used"] == 0
    assert not (tmp_path / "sha256").exists()


def test_export_and_recovered_approval_intent(setup, pg, tmp_path):
    c, engine, _, w, other = setup
    admin, reviewer, outsider = (token(c, x) for x in ("admin", "reviewer", "outsider"))
    _, ds, contract = make_dataset(c, w, admin)
    prefix = f"/v1/workspaces/{w}"
    _, _, comp, _ = stage(c, prefix, ds, contract, admin)
    decision = call(c, "POST", f"{prefix}/comparisons/{comp}/approve", reviewer, {})
    snap = decision["snapshot_id"]
    url = f"{prefix}/snapshots/{snap}/export"
    headers = {"Authorization": "Bearer " + reviewer}
    response = c.get(url, headers=headers)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert (
        response.headers["x-dataguard-export-sha256"]
        == hashlib.sha256(response.content).hexdigest()
    )
    assert response.json()["row_count"] == 3
    assert response.json()["version"] == 1
    csv_response = c.get(url + "?format=csv", headers=headers)
    assert csv_response.status_code == 200 and b"'000101" in csv_response.content
    assert c.get(url).status_code == 401
    call(c, "GET", url, outsider, status=404)
    call(c, "GET", f"/v1/workspaces/{other}/snapshots/{snap}/export", outsider, status=404)

    _, _, comp2, _ = stage(c, prefix, ds, contract, admin, "inventory-next-delta.csv", "delta")
    task = {"kind": "approve", "comparison_id": comp2}
    cfg = pg[2].model_copy(update={"storage_dir": tmp_path})
    running = queued(c, w, reviewer, task)
    with engine.begin() as conn:
        claim = claim_next(conn, cfg)
        assert str(claim.job_id) == running["job_id"]
    waiting = queued(c, w, reviewer, task)
    pending_ingest = queued(c, w, admin, upload(ds))
    with engine.begin() as conn:
        conn.exec_driver_sql(ops.RECOVERY_RESET_SQL)
        for job in (running, waiting):
            row = conn.execute(
                select(
                    ProcessingJob.status,
                    ProcessingJob.payload,
                    ProcessingJob.error_code,
                    ProcessingJob.lease_token,
                ).where(ProcessingJob.id == UUID(job["job_id"]))
            ).one()
            assert tuple(row) == ("cancelled", {}, "recovery_review_required", None)
        assert (
            conn.scalar(
                select(ProcessingJob.status).where(
                    ProcessingJob.id == UUID(pending_ingest["job_id"])
                )
            )
            == "queued"
        )
        assert (
            len(
                conn.execute(
                    select(AuditEvent.id).where(AuditEvent.actor == "restore-operator")
                ).all()
            )
            == 2
        )
    call(c, "GET", "/v1/auth/me", reviewer, status=401)
    fresh = token(c, "reviewer")
    assert call(c, "GET", f"{prefix}/datasets/{ds}/head", fresh)["snapshot_id"] == snap
    assert c.get(url, headers={"Authorization": "Bearer " + fresh}).content == response.content


def test_production_heavy_writes_require_jobs(setup, pg, tmp_path):
    c, engine, _, w, _ = setup
    admin = token(c, "admin")
    viewer = token(c, "viewer")
    _, ds, contract = make_dataset(c, w, admin)
    prefix = f"/v1/workspaces/{w}"
    sub, val, comp, _ = stage(c, prefix, ds, contract, admin)
    metrics = tmp_path / "metrics-token"
    metrics.write_text("a" * 64)
    cfg = pg[2].model_copy(
        update={
            "storage_dir": tmp_path,
            "metrics_token_file": metrics,
            "mode": "production",
            "db_user": "dataguard_app",
            "public_host": "testserver",
        }
    )
    with TestClient(create_app(cfg, engine=engine)) as prod:
        payload = upload(ds)
        sync = {k: v for k, v in payload.items() if k not in ("kind", "dataset_id")}
        for path, body in [
            (f"/datasets/{ds}/submissions", sync),
            (f"/submissions/{sub}/validations", {"contract_id": contract}),
            (f"/validations/{val}/comparisons", {}),
            (f"/comparisons/{comp}/approve", {}),
        ]:
            assert call(prod, "POST", prefix + path, admin, body, 409)["error"] == "async_required"
            call(prod, "POST", prefix + path, viewer, body, 403)
        call(prod, "POST", f"{prefix}/comparisons/{uuid4()}/approve", admin, {}, 404)
        assert queued(prod, w, admin, payload)["status"] == "queued"


def test_row_cap_blocks_ingest_and_approval_without_side_effects(setup, pg, tmp_path):
    c, engine, _, w, _ = setup
    admin = token(c, "admin")
    _, ds, contract = make_dataset(c, w, admin)
    prefix = f"/v1/workspaces/{w}"
    payload = upload(ds)
    sync = {k: v for k, v in payload.items() if k not in ("kind", "dataset_id")}
    cfg = pg[2].model_copy(update={"storage_dir": tmp_path, "workspace_max_retained_rows": 2})
    with TestClient(create_app(cfg, engine=engine)) as limited:
        assert (
            call(limited, "POST", f"{prefix}/datasets/{ds}/submissions", admin, sync, 409)["error"]
            == "workspace_quota"
        )
        job = queued(limited, w, admin, payload)
        assert work(engine, cfg, job) == "failed"
    assert not (tmp_path / "sha256").exists()
    _, _, comp, _ = stage(c, prefix, ds, contract, admin)
    before = call(c, "GET", prefix + "/usage", admin)
    cfg = cfg.model_copy(
        update={"workspace_max_retained_rows": before["retained_rows"]["used"] + 2}
    )
    with TestClient(create_app(cfg, engine=engine)) as limited:
        assert (
            call(limited, "POST", f"{prefix}/comparisons/{comp}/approve", admin, {}, 409)["error"]
            == "workspace_quota"
        )
        job = queued(limited, w, admin, {"kind": "approve", "comparison_id": comp})
        assert work(engine, cfg, job) == "failed"
        assert call(limited, "GET", f"{prefix}/datasets/{ds}/head", admin)["snapshot_id"] is None
        assert (
            call(limited, "GET", prefix + "/usage", admin)["retained_rows"]["used"]
            == before["retained_rows"]["used"]
        )
    accepted = call(c, "POST", f"{prefix}/comparisons/{comp}/approve", admin, {})
    assert accepted["snapshot_version"] == 1
    assert (
        call(c, "GET", prefix + "/usage", admin)["retained_rows"]["used"]
        == before["retained_rows"]["used"] + 3
    )
