"""Customer enrollment, authorization, atomic setup and first accepted baseline."""
# ruff: noqa: F811

import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import UUID

import pytest
from alembic import command
from sqlalchemy import func, select, text, update
from test_http_postgres import PASSWORD, call, setup, token  # noqa: F401
from test_jobs_postgres import detail, queued, upload, work
from test_postgres import pg  # noqa: F401

from dataguard.auth.service import (
    AccessError,
    bootstrap_workspace,
    create_account,
    set_active,
    set_member,
)
from dataguard.models import Account, AuditEvent, ContractVersion, Dataset, Supplier, Workspace
from dataguard.models import WorkspaceInvitation as Invite
from dataguard.onboarding import invitations as enrollment

pytestmark = pytest.mark.postgres
ROOT = Path(__file__).resolve().parents[2]


def invite(client, workspace, admin, username="new-teammate", role="contributor", status=201):
    return call(
        client,
        "POST",
        f"/v1/workspaces/{workspace}/invitations",
        admin,
        {"username": username, "display_name": "New Teammate", "role": role},
        status,
    )


def activate(client, code, password=PASSWORD, status=201):
    response = client.post(
        "/v1/auth/activate", json={"activation_code": code, "password": password}
    )
    assert response.status_code == status, response.text
    assert response.headers["cache-control"] == "no-store"
    assert code not in response.text
    return response.json()


def test_additive_migration_preserves_phase9_identity_and_history(pg):
    engine, cfg, _ = pg
    command.downgrade(cfg, "20261224_0007")
    with engine.begin() as conn:
        account = UUID(
            create_account(conn, "phase9-admin", "Phase 9 Admin", PASSWORD)["account_id"]
        )
        workspace = UUID(bootstrap_workspace(conn, "phase9", "Phase 9", account)["workspace_id"])
        before = conn.execute(
            text("SELECT row_to_json(w)::text FROM workspaces w WHERE id = :id"), {"id": workspace}
        ).scalar_one()
        member = conn.execute(
            text("SELECT row_to_json(m)::text FROM workspace_members m WHERE workspace_id = :id"),
            {"id": workspace},
        ).scalar_one()
        audit_count = conn.scalar(select(func.count()).select_from(AuditEvent))
    try:
        command.upgrade(cfg, "head")
        command.check(cfg)
        with engine.begin() as conn:
            assert (
                conn.execute(
                    text("SELECT row_to_json(w)::text FROM workspaces w WHERE id = :id"),
                    {"id": workspace},
                ).scalar_one()
                == before
            )
            assert (
                conn.execute(
                    text(
                        "SELECT row_to_json(m)::text FROM workspace_members m "
                        "WHERE workspace_id = :id"
                    ),
                    {"id": workspace},
                ).scalar_one()
                == member
            )
            assert conn.scalar(select(func.count()).select_from(AuditEvent)) == audit_count
            assert conn.scalar(select(func.count()).select_from(Invite)) == 0
    finally:
        with engine.begin() as conn:
            conn.execute(text("TRUNCATE accounts, workspaces CASCADE"))


def test_operator_enrollment_atomic_password_and_single_use(setup):
    c, e, _, _, _ = setup
    with e.begin() as conn:
        new = enrollment.provision_customer(conn, "pilot", "Pilot", "new-admin", "Pilot Admin", 24)
        workspace, secret = UUID(new["workspace_id"]), new["activation_code"]
        assert conn.scalar(select(Account.id).where(Account.username == "new-admin")) is None
        assert (
            conn.scalar(select(Invite.token_digest).where(Invite.workspace_id == workspace))
            == hashlib.sha256(secret.encode()).hexdigest()
        )
    with pytest.raises(AccessError), e.begin() as conn:
        enrollment.provision_customer(conn, "pilot", "Duplicate", "different", "Duplicate", 24)
    with pytest.raises(AccessError), e.begin() as conn:
        enrollment.provision_customer(conn, "rollback", "Rollback", "admin", "Duplicate", 24)
    with e.connect() as conn:
        assert conn.scalar(select(Workspace.id).where(Workspace.slug == "rollback")) is None
    assert (
        c.post("/v1/auth/login", json={"username": "new-admin", "password": PASSWORD}).status_code
        == 401
    )
    activate(c, secret, "too-short", status=422)
    result = activate(c, secret)
    assert result == {"username": "new-admin", "workspace_id": str(workspace)}
    assert activate(c, secret, status=409)["error"] == "invitation_unavailable"
    bearer = token(c, "new-admin")
    membership = call(c, "GET", "/v1/workspaces", bearer)["items"]
    assert len(membership) == 1 and membership[0]["role"] == "admin"
    with pytest.raises(AccessError), e.begin() as conn:
        enrollment.reissue_initial(conn, workspace, "other-admin", "Other", 24)
    with e.connect() as conn:
        item = conn.execute(
            select(Invite.accepted_at, Invite.accepted_account_id).where(
                Invite.workspace_id == workspace
            )
        ).one()
        assert item.accepted_at and item.accepted_account_id


def test_invite_roles_tenant_redaction_revoke_and_duplicate(setup):
    c, e, _, w, other = setup
    admin, viewer, outsider = (token(c, name) for name in ("admin", "viewer", "outsider"))
    path = f"/v1/workspaces/{w}/invitations"
    call(c, "GET", path, viewer, status=403)
    call(c, "GET", path, outsider, status=404)
    invite(c, w, viewer, status=403)
    item = invite(c, w, admin)
    secret = item["activation_code"]
    listing = call(c, "GET", path, admin)["items"]
    assert len(listing) == 1 and listing[0]["status"] == "pending"
    assert "activation_code" not in listing[0] and "token_digest" not in listing[0]
    invite(c, w, admin, status=409)
    invite(c, w, admin, "admin", status=409)
    call(
        c,
        "DELETE",
        f"/v1/workspaces/{other}/invitations/{item['invitation_id']}",
        outsider,
        status=404,
    )
    call(c, "DELETE", path + "/" + item["invitation_id"], admin, status=204)
    activate(c, secret, status=409)
    again = invite(c, w, admin)
    activate(c, again["activation_code"])
    teammate = token(c, "new-teammate")
    assert call(c, "GET", "/v1/workspaces", teammate)["items"] == [
        {"workspace_id": str(w), "slug": "team-a", "name": "Team A", "role": "contributor"}
    ]
    call(c, "GET", path, teammate, status=403)
    call(c, "DELETE", path + "/" + again["invitation_id"], admin, status=404)
    with e.connect() as conn:
        records = conn.execute(
            select(AuditEvent.details, AuditEvent.action).where(AuditEvent.workspace_id == w)
        ).all()
        rendered = str(records)
        assert secret not in rendered and again["activation_code"] not in rendered
        assert hashlib.sha256(secret.encode()).hexdigest() not in rendered
        assert "invitation_accepted" in rendered and "invitation_revoked" in rendered


def test_expiry_and_initial_reissue(setup):
    c, e, _, _, _ = setup
    with e.begin() as conn:
        first = enrollment.provision_customer(
            conn, "expired-pilot", "Pilot", "expired-admin", "Admin", 1
        )
        workspace = UUID(first["workspace_id"])
        # Expire using the DB clock while preserving the expiry constraint.
        conn.execute(
            update(Invite)
            .where(Invite.workspace_id == workspace)
            .values(
                created_at=func.clock_timestamp() - text("interval '2 hours'"),
                expires_at=func.clock_timestamp() - text("interval '1 hour'"),
            )
        )
    activate(c, first["activation_code"], status=409)
    with e.begin() as conn:
        second = enrollment.reissue_initial(conn, workspace, "replacement", "Admin", 24)
        third = enrollment.reissue_initial(conn, workspace, "replacement", "Admin", 48)
    activate(c, second["activation_code"], status=409)
    with e.begin() as conn:
        enrollment.revoke_invitation(
            conn, workspace, UUID(third["invitation_id"]), "local-cli", initial_only=True
        )
    activate(c, third["activation_code"], status=409)
    with e.begin() as conn:
        fourth = enrollment.reissue_initial(conn, workspace, "replacement", "Admin", 24)
    activate(c, fourth["activation_code"])


def test_concurrent_redemption_at_most_once(setup):
    c, e, _, w, other = setup
    admin, other_admin = token(c, "admin"), token(c, "outsider")
    item = invite(c, w, admin, "concurrent", "reviewer")
    foreign = invite(c, other, other_admin, "concurrent", "admin")
    barrier = Barrier(2)

    def accept():
        barrier.wait(timeout=10)
        return c.post(
            "/v1/auth/activate",
            json={"activation_code": item["activation_code"], "password": PASSWORD},
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: accept(), range(2)))
    assert sorted(results) == [201, 409]
    # An invite issued elsewhere cannot attach the now-existing identity.
    activate(c, foreign["activation_code"], status=409)
    bearer = token(c, "concurrent")
    assert len(call(c, "GET", "/v1/workspaces", bearer)["items"]) == 1
    with e.connect() as conn:
        assert (
            conn.scalar(
                select(func.count()).select_from(Account).where(Account.username == "concurrent")
            )
            == 1
        )


def test_issuer_revocation_and_capacity(setup, monkeypatch):
    c, e, ids, w, _ = setup
    admin = token(c, "admin")
    with e.begin() as conn:
        set_member(conn, w, ids["reviewer"], "admin")
    secondary = token(c, "reviewer")
    a = invite(c, w, secondary, "revoke-on-demotion")
    with e.begin() as conn:
        set_member(conn, w, ids["reviewer"], "reviewer")
    activate(c, a["activation_code"], status=409)
    b = invite(c, w, admin, "revoke-on-disable")
    with e.begin() as conn:
        set_active(conn, ids["admin"], False)
        set_active(conn, ids["admin"], True)
    activate(c, b["activation_code"], status=409)
    admin = token(c, "admin")
    monkeypatch.setattr(enrollment, "MAX_PENDING", 1)
    invite(c, w, admin, "capacity-one")
    invite(c, w, admin, "capacity-two", status=409)
    invalid = call(
        c,
        "POST",
        f"/v1/workspaces/{w}/invitations",
        admin,
        {"username": "new", "display_name": "New", "role": "admin", "expires_hours": 169},
        422,
    )
    assert invalid["error"] == "invalid_request"


def test_setup_and_progress_through_durable_first_snapshot(setup, pg, tmp_path):
    c, e, _, w, other = setup
    admin, writer, reviewer, viewer, outsider = (
        token(c, n) for n in ("admin", "writer", "reviewer", "viewer", "outsider")
    )
    path = f"/v1/workspaces/{w}/onboarding"
    body = {
        "supplier_name": "Pilot Supplier",
        "name": "Inventory",
        "slug": "inventory",
        "template": "inventory",
    }

    def status(bearer=viewer, ds=None):
        return call(c, "GET", path + ("?dataset_id=" + ds if ds else ""), bearer)

    assert status()["dataset"] is None
    call(c, "GET", path, outsider, status=404)
    for bearer in (viewer, writer, reviewer):
        call(c, "POST", path + "/datasets", bearer, body, 403)
    result = call(c, "POST", path + "/datasets", admin, body, 201)
    ds, contract = result["dataset_id"], result["contract_id"]
    assert status()["contract_published"] and not status()["validation_completed"]
    call(c, "POST", path + "/datasets", admin, body, 409)
    custom = call(
        c,
        "POST",
        path + "/datasets",
        admin,
        body | {"name": "Custom", "slug": "custom", "template": "custom"},
        201,
    )
    assert not status(ds=custom["dataset_id"])["contract_published"]
    assert custom["supplier_id"] == result["supplier_id"] and custom["contract_id"] is None
    with e.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(Supplier)) == 1
        assert conn.scalar(select(func.count()).select_from(Dataset)) == 2
        assert conn.scalar(select(func.count()).select_from(ContractVersion)) == 1
    call(c, "GET", f"/v1/workspaces/{other}/onboarding?dataset_id={ds}", outsider, status=404)
    settings = pg[2].model_copy(update={"storage_dir": tmp_path})
    job = queued(c, w, writer, upload(ds))
    assert work(e, settings, job) == "succeeded"
    sub = detail(c, w, writer, job)["result"]["submission_id"]
    p = status(ds=ds)
    assert p["submission"]["submission_id"] == sub and not p["validation_completed"]
    job = queued(c, w, writer, {"kind": "validate", "submission_id": sub, "contract_id": contract})
    assert work(e, settings, job) == "succeeded"
    run = detail(c, w, writer, job)["result"]["validation_run_id"]
    assert status(ds=ds)["validation_completed"] and not status(ds=ds)["comparison_completed"]
    job = queued(c, w, writer, {"kind": "compare", "run_id": run})
    assert work(e, settings, job) == "succeeded"
    comp = detail(c, w, writer, job)["result"]["comparison_id"]
    assert status(ds=ds)["comparison_completed"] and status(ds=ds)["accepted_snapshot_id"] is None
    queued(c, w, writer, {"kind": "approve", "comparison_id": comp}, status=403)
    job = queued(c, w, reviewer, {"kind": "approve", "comparison_id": comp})
    assert work(e, settings, job) == "succeeded"
    snapshot = detail(c, w, reviewer, job)["result"]["snapshot_id"]
    assert status(ds=ds)["accepted_snapshot_id"] == snapshot
    assert status(ds=custom["dataset_id"])["accepted_snapshot_id"] is None
    # The accepted baseline is not lost by uploading an unreviewed next file.
    job = queued(c, w, writer, upload(ds, "inventory-next-delta.csv", "delta"))
    assert work(e, settings, job) == "succeeded"
    assert status(ds=ds)["accepted_snapshot_id"] == snapshot


def test_setup_rolls_back_on_contract_error(setup, monkeypatch):
    c, e, _, w, _ = setup
    admin = token(c, "admin")

    def fail(*args, **kwargs):
        raise AccessError(422, "invalid_contract", "Synthetic contract error")

    monkeypatch.setattr("dataguard.onboarding.setup.publish_contract", fail)
    call(
        c,
        "POST",
        f"/v1/workspaces/{w}/onboarding/datasets",
        admin,
        {
            "supplier_name": "Atomic Supplier",
            "name": "Inventory",
            "slug": "inventory",
            "template": "inventory",
        },
        422,
    )
    with e.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(Supplier)) == 0
        assert conn.scalar(select(func.count()).select_from(Dataset)) == 0
