"""End-to-end REST authorization on a disposable real PostgreSQL database."""

import base64
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update
from test_postgres import pg  # noqa: F401

from dataguard.api import create_app
from dataguard.auth.service import (
    AccessError,
    bootstrap_workspace,
    create_account,
    reset_password,
    set_active,
    set_member,
)
from dataguard.http.scope import authorized
from dataguard.models import Account, AuthSession, Workspace

pytestmark = pytest.mark.postgres
EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
PASSWORD = "synthetic-api-password-2026"  # noqa: S105
MAPPING = json.loads((EXAMPLES / "inventory-mapping.json").read_text())
CONTRACT = json.loads((EXAMPLES / "inventory-contract.json").read_text())


def token(client, username, password=PASSWORD):
    response = client.post("/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["token_type"] == "bearer"  # noqa: S105
    return result["access_token"]


def call(client, method, path, bearer, body=None, status=200):
    response = client.request(
        method, path, headers={"Authorization": "Bearer " + bearer}, json=body
    )
    assert response.status_code == status, (method, path, response.status_code, response.text)
    assert response.headers["cache-control"] == "no-store"
    return response.json() if response.content else None


@pytest.fixture
def setup(pg, tmp_path):  # noqa: F811
    engine, _, settings = pg
    with engine.begin() as conn:
        ids = {
            username: UUID(create_account(conn, username, username, PASSWORD)["account_id"])
            for username in ("admin", "writer", "reviewer", "viewer", "outsider")
        }
        w1 = UUID(bootstrap_workspace(conn, "team-a", "Team A", ids["admin"])["workspace_id"])
        w2 = UUID(bootstrap_workspace(conn, "team-b", "Team B", ids["outsider"])["workspace_id"])
        for username, role in (
            ("writer", "contributor"),
            ("reviewer", "reviewer"),
            ("viewer", "viewer"),
        ):
            set_member(conn, w1, ids[username], role)
        # One user with a different role in each workspace.
        set_member(conn, w2, ids["writer"], "viewer")
    try:
        cfg = settings.model_copy(
            update={"storage_dir": tmp_path, "login_attempts_per_minute": 600}
        )
        with TestClient(create_app(cfg, engine=engine)) as client:
            yield client, engine, ids, w1, w2
    finally:
        with engine.begin() as conn:
            conn.execute(text("TRUNCATE accounts, workspaces CASCADE"))


def make_dataset(client, workspace, bearer, slug="inventory"):
    prefix = f"/v1/workspaces/{workspace}"
    supplier = call(client, "POST", prefix + "/suppliers", bearer, {"name": slug}, 201)[
        "supplier_id"
    ]
    dataset = call(
        client,
        "POST",
        prefix + "/datasets",
        bearer,
        {"supplier_id": supplier, "name": slug, "slug": slug},
        201,
    )["dataset_id"]
    contract = call(client, "POST", f"{prefix}/datasets/{dataset}/contracts", bearer, CONTRACT)[
        "contract_id"
    ]
    return supplier, dataset, contract


def stage(client, prefix, dataset, contract, bearer, example="inventory-baseline.csv", mode="full"):
    raw = (EXAMPLES / example).read_bytes()
    upload = {
        "filename": example,
        "file_base64": base64.b64encode(raw).decode(),
        "feed_mode": mode,
        "mapping": MAPPING,
    }
    sub = call(client, "POST", f"{prefix}/datasets/{dataset}/submissions", bearer, upload, 201)[
        "submission_id"
    ]
    val = call(
        client,
        "POST",
        f"{prefix}/submissions/{sub}/validations",
        bearer,
        {"contract_id": contract},
        201,
    )["validation_run_id"]
    comp = call(client, "POST", f"{prefix}/validations/{val}/comparisons", bearer, {}, 201)[
        "comparison_id"
    ]
    return sub, val, comp, raw


def test_session_lifecycle(setup):
    client, engine, ids, _, _ = setup
    path = "/v1/auth"
    first = token(client, "ADMIN")
    second = token(client, "admin")
    assert call(client, "GET", path + "/me", first)["account_id"] == str(ids["admin"])
    with engine.connect() as conn:
        hashes = conn.execute(select(AuthSession.token_digest)).scalars().all()
        assert hashlib.sha256(first.encode()).hexdigest() in hashes
        assert first not in hashes
        assert PASSWORD not in conn.scalar(
            select(Account.password_hash).where(Account.id == ids["admin"])
        )
    call(client, "POST", path + "/logout", first, status=204)
    call(client, "GET", path + "/me", first, status=401)
    call(client, "GET", path + "/me", second)
    third = token(client, "admin")
    call(client, "POST", path + "/logout-all", second, status=204)
    call(client, "GET", path + "/me", third, status=401)
    fourth = token(client, "admin")
    with engine.begin() as conn:
        past = datetime.now(UTC) - timedelta(days=2)
        conn.execute(
            update(AuthSession)
            .where(AuthSession.account_id == ids["admin"])
            .values(created_at=past, expires_at=past + timedelta(hours=1))
        )
    call(client, "GET", path + "/me", fourth, status=401)
    fifth = token(client, "admin")
    new = "synthetic-replacement-password"
    call(
        client,
        "POST",
        path + "/password",
        fifth,
        {"old_password": PASSWORD, "new_password": new},
        204,
    )
    call(client, "GET", path + "/me", fifth, status=401)
    assert (
        client.post(path + "/login", json={"username": "admin", "password": PASSWORD}).status_code
        == 401
    )
    sixth = token(client, "admin", new)
    with engine.begin() as conn:
        set_active(conn, ids["admin"], False)
    call(client, "GET", path + "/me", sixth, status=401)
    assert (
        client.post(path + "/login", json={"username": "admin", "password": new}).status_code == 401
    )
    with engine.begin() as conn:
        reset_password(conn, ids["admin"], PASSWORD)
        set_active(conn, ids["admin"], True)
    token(client, "admin")
    call(client, "GET", path + "/me", "invalid", status=401)


def test_lockout_and_generic_failure(setup):
    client, engine, ids, _, _ = setup
    path = "/v1/auth/login"
    unknown = client.post(path, json={"username": "unknown", "password": PASSWORD})
    invalid = client.post(path, json={"username": "?", "password": PASSWORD})
    for _ in range(5):
        wrong = client.post(path, json={"username": "viewer", "password": "bad"})
        assert wrong.status_code == unknown.status_code == invalid.status_code == 401
        assert wrong.json() == unknown.json() == invalid.json()
    assert client.post(path, json={"username": "viewer", "password": PASSWORD}).status_code == 401
    with engine.begin() as conn:
        assert conn.scalar(select(Account.failed_attempts).where(Account.id == ids["viewer"])) == 5
        conn.execute(
            update(Account)
            .where(Account.id == ids["viewer"])
            .values(failure_window_at=datetime.now(UTC) - timedelta(minutes=16))
        )
    token(client, "viewer")


def test_workflow_roles_and_isolation(setup):
    client, engine, ids, w1, w2 = setup
    admin, writer, reviewer, viewer, outsider = [token(client, u) for u in ids]
    a, b = f"/v1/workspaces/{w1}", f"/v1/workspaces/{w2}"
    sa, da, ca = make_dataset(client, w1, admin)
    sb, db, cb = make_dataset(client, w2, outsider)
    sub, val, comp, raw = stage(client, a, da, ca, writer)
    foreign_sub, foreign_val, foreign_comp, _ = stage(client, b, db, cb, outsider)
    assert len(call(client, "GET", "/v1/workspaces", writer)["items"]) == 2
    assert len(call(client, "GET", "/v1/workspaces", viewer)["items"]) == 1
    assert call(client, "GET", a, viewer)["role"] == "viewer"
    assert call(client, "GET", b, writer)["role"] == "viewer"
    assert len(call(client, "GET", a + "/members", admin)["items"]) == 4
    call(client, "GET", a + "/members", viewer, status=403)
    call(client, "POST", a + "/suppliers", writer, {"name": "no"}, 403)
    call(client, "POST", a + "/suppliers", admin, {"name": "inventory"}, 409)
    call(
        client,
        "POST",
        a + "/datasets",
        admin,
        {"supplier_id": sa, "name": "inventory", "slug": "inventory"},
        409,
    )
    call(
        client,
        "POST",
        a + "/datasets",
        admin,
        {"supplier_id": sb, "name": "foreign", "slug": "foreign"},
        404,
    )
    call(client, "GET", a + "/datasets?supplier_id=" + sb, admin, status=404)
    call(client, "POST", f"{a}/submissions/{sub}/validations", writer, {"contract_id": cb}, 404)
    call(
        client,
        "POST",
        f"{a}/validations/{val}/comparisons",
        writer,
        {"reference_id": foreign_comp},
        404,
    )
    call(
        client,
        "POST",
        f"{b}/submissions/{foreign_sub}/validations",
        writer,
        {"contract_id": cb},
        403,
    )
    call(client, "POST", f"{a}/comparisons/{comp}/approve", writer, {}, 403)
    call(client, "POST", f"{a}/comparisons/{comp}/approve", viewer, {}, 403)
    call(client, "POST", f"{a}/comparisons/{comp}/approve", reviewer, {"actor": "forged"}, 422)
    call(client, "POST", f"{a}/submissions/{sub}/validations", reviewer, {"contract_id": ca}, 403)
    assert call(client, "GET", f"{a}/datasets/{da}/review-queue", reviewer)["pending"]
    decision = call(client, "POST", f"{a}/comparisons/{comp}/approve", reviewer, {})
    snap = decision["snapshot_id"]
    assert decision["actor"] == f"user:{ids['reviewer']}"
    foreign_decision = call(client, "POST", f"{b}/comparisons/{foreign_comp}/approve", outsider, {})
    foreign_snap, foreign_id = foreign_decision["snapshot_id"], foreign_decision["decision_id"]
    assert call(client, "GET", f"{a}/datasets/{da}/head", viewer)["snapshot_id"] == snap
    for suffix in (
        "/suppliers",
        f"/suppliers/{sa}",
        "/datasets",
        f"/datasets/{da}",
        f"/datasets/{da}/contracts",
        f"/contracts/{ca}",
        f"/datasets/{da}/submissions",
        f"/submissions/{sub}",
        f"/submissions/{sub}/report?include_values=true&limit=1",
        f"/submissions/{sub}/validations",
        f"/validations/{val}",
        f"/validations/{val}/comparisons",
        f"/comparisons/{comp}?include_values=true&limit=1",
        f"/decisions/{decision['decision_id']}",
        f"/datasets/{da}/decisions",
        f"/datasets/{da}/snapshots",
        f"/snapshots/{snap}?include_values=true&limit=1",
    ):
        call(client, "GET", a + suffix, viewer)
        call(client, "GET", a + suffix, outsider, status=404)
    result = client.get(
        f"{a}/submissions/{sub}/original", headers={"Authorization": "Bearer " + viewer}
    )
    assert result.status_code == 200 and result.content == raw
    assert "attachment" in result.headers["content-disposition"]
    for suffix in (
        f"/suppliers/{sb}",
        f"/datasets/{db}",
        f"/datasets/{db}/contracts",
        f"/contracts/{cb}",
        f"/datasets/{db}/submissions",
        f"/submissions/{foreign_sub}",
        f"/submissions/{foreign_sub}/report",
        f"/submissions/{foreign_sub}/original",
        f"/submissions/{foreign_sub}/validations",
        f"/validations/{foreign_val}",
        f"/validations/{foreign_val}/comparisons",
        f"/comparisons/{foreign_comp}",
        f"/decisions/{foreign_id}",
        f"/datasets/{db}/decisions",
        f"/datasets/{db}/snapshots",
        f"/datasets/{db}/head",
        f"/datasets/{db}/review-queue",
        f"/snapshots/{foreign_snap}",
    ):
        call(client, "GET", a + suffix, admin, status=404)
    call(client, "POST", f"{a}/comparisons/{foreign_comp}/approve", admin, {}, 404)
    call(client, "POST", f"{a}/comparisons/{foreign_comp}/reject", admin, {"note": "no"}, 404)
    call(client, "POST", f"{a}/validations/{foreign_val}/reject", admin, {"note": "no"}, 404)
    call(client, "GET", a + "/audit", viewer, status=403)
    events = call(client, "GET", a + "/audit?limit=100", reviewer)["items"]
    assert any(event["actor"] == f"user:{ids['reviewer']}" for event in events)
    assert all(event["entity_id"] != db for event in events)
    sub2, val2, comp2, _ = stage(client, a, da, ca, writer, "inventory-next-delta.csv", "delta")
    call(
        client,
        "POST",
        f"{a}/validations/{val2}/comparisons",
        writer,
        {"snapshot_id": foreign_snap},
        404,
    )
    # Same workspace but a different dataset must also be rejected.
    _, other, other_contract = make_dataset(client, w1, admin, "other")
    call(
        client,
        "POST",
        f"{a}/submissions/{sub2}/validations",
        writer,
        {"contract_id": other_contract},
        404,
    )
    assert call(client, "GET", a + "/datasets?limit=1", admin)["next_offset"] == 1
    decision2 = call(client, "POST", f"{a}/comparisons/{comp2}/approve", reviewer, {})
    assert decision2["snapshot_version"] == 2
    assert (
        call(client, "GET", f"{a}/datasets/{da}/head", viewer)["snapshot_id"]
        == decision2["snapshot_id"]
    )
    _, _, rejected_comp, _ = stage(client, a, other, other_contract, writer)
    assert (
        call(
            client,
            "POST",
            f"{a}/comparisons/{rejected_comp}/reject",
            reviewer,
            {"note": "Not needed"},
        )["decision"]
        == "rejected"
    )
    sub3 = call(
        client,
        "POST",
        f"{a}/datasets/{other}/submissions",
        writer,
        {
            "filename": "bad.csv",
            "file_base64": base64.b64encode(
                (EXAMPLES / "supplier-inventory.csv").read_bytes()
            ).decode(),
            "mapping": MAPPING,
            "feed_mode": "full",
        },
        201,
    )["submission_id"]
    val3 = call(
        client,
        "POST",
        f"{a}/submissions/{sub3}/validations",
        writer,
        {"contract_id": other_contract},
        201,
    )["validation_run_id"]
    assert (
        call(client, "POST", f"{a}/validations/{val3}/reject", reviewer, {"note": "Invalid rows"})[
            "decision"
        ]
        == "rejected"
    )
    member = f"{a}/members/{ids['writer']}"
    call(client, "PUT", member, viewer, {"role": "admin"}, 403)
    call(client, "PUT", member, admin, {"role": "viewer"})
    call(client, "POST", f"{a}/validations/{val}/comparisons", writer, {}, 403)
    call(client, "DELETE", member, admin, status=204)
    call(client, "GET", a, writer, status=404)
    call(client, "DELETE", member, admin, status=404)
    call(client, "PUT", f"{a}/members/{uuid4()}", admin, {"role": "viewer"}, 404)
    call(client, "DELETE", f"{a}/members/{ids['admin']}", admin, status=409)
    call(client, "PUT", f"{a}/members/{ids['admin']}", admin, {"role": "viewer"}, 409)
    # A legacy workspace is private until an operator intentionally grants membership.
    with engine.begin() as conn:
        legacy = uuid4()
        conn.execute(Workspace.__table__.insert().values(id=legacy, slug="legacy", name="Legacy"))
    call(client, "GET", f"/v1/workspaces/{legacy}", admin, status=404)
    with engine.begin() as conn:
        assert bootstrap_workspace(conn, "legacy", "Legacy", ids["admin"])["workspace_id"] == str(
            legacy
        )
    call(client, "GET", f"/v1/workspaces/{legacy}", admin)


def test_membership_revocation_serializes_with_write(setup):
    client, engine, ids, w1, _ = setup
    writer = token(client, "writer")
    acquired, release, mutation_started, completed = Event(), Event(), Event(), Event()

    def in_flight():
        with authorized(engine, writer, w1, "write"):
            acquired.set()
            assert release.wait(5)

    def remove():
        assert acquired.wait(5)
        mutation_started.set()
        with engine.begin() as conn:
            set_member(conn, w1, ids["writer"], None)
        completed.set()

    with ThreadPoolExecutor(2) as pool:
        ongoing = pool.submit(in_flight)
        change = pool.submit(remove)
        try:
            assert mutation_started.wait(5)
            assert not completed.wait(0.2)
        finally:
            release.set()
        ongoing.result(timeout=5)
        change.result(timeout=5)
    with pytest.raises(AccessError) as exc, authorized(engine, writer, w1, "write"):
        pass
    assert exc.value.status == 404


def test_dashboard_counts_and_preview_are_scoped_and_read_only(setup):
    import io

    import openpyxl

    client, engine, ids, w1, w2 = setup
    admin = token(client, "admin")
    writer = token(client, "writer")
    viewer = token(client, "viewer")
    outsider = token(client, "outsider")
    _, dataset_id, _ = make_dataset(client, w1, admin)
    _, foreign_id, _ = make_dataset(client, w2, outsider)
    a, b = f"/v1/workspaces/{w1}", f"/v1/workspaces/{w2}"
    file_data = (EXAMPLES / "inventory-baseline.csv").read_bytes()
    body = {
        "filename": "inventory.csv",
        "file_base64": base64.b64encode(file_data).decode(),
    }
    path = f"{a}/datasets/{dataset_id}/preview"
    baseline = call(client, "GET", a + "/overview", viewer)
    assert baseline == {
        "suppliers": 1,
        "datasets": 1,
        "snapshots": 0,
        "submissions": 0,
        "submission_counts": {},
        "recent": [],
    }
    result = call(client, "POST", path, writer, body)
    assert result["headers"] == ["SKU", "Unit price", "Stock", "Updated", "Note"]
    assert result["rows"] == 3 and result["format"] == "csv"
    assert "data" not in result
    call(client, "POST", path, viewer, body, 403)
    call(client, "POST", path, outsider, body, 404)
    call(client, "POST", f"{a}/datasets/{foreign_id}/preview", admin, body, 404)
    call(client, "POST", f"{b}/datasets/{foreign_id}/preview", writer, body, 403)
    call(client, "GET", a + "/overview", outsider, status=404)
    call(client, "POST", path, writer, {**body, "sheet": "not-csv"}, 422)
    workbook = openpyxl.Workbook()
    first = workbook.active
    first.title = "Inventory"
    first.append(["SKU", "Stock"])
    first.append(["001", 2])
    second = workbook.create_sheet("Other")
    second.append(["Code"])
    second.append(["002"])
    stream = io.BytesIO()
    workbook.save(stream)
    workbook.close()
    xlsx = {
        "filename": "workbook.xlsx",
        "file_base64": base64.b64encode(stream.getvalue()).decode(),
    }
    sheets = call(client, "POST", path, writer, xlsx)
    assert sheets["sheets"] == ["Inventory", "Other"] and sheets["rows"] is None
    selected = call(client, "POST", path, writer, {**xlsx, "sheet": "Other"})
    assert selected["headers"] == ["Code"] and selected["rows"] == 1
    call(client, "POST", path, writer, {**xlsx, "sheet": "Missing"}, 404)
    call(client, "POST", path, writer, {"filename": "bad.xlsx", "file_base64": "YWJj"}, 422)
    assert call(client, "GET", a + "/overview", viewer) == baseline
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM ingestion_batches")).scalar_one() == 0
    call(
        client,
        "POST",
        f"{a}/datasets/{dataset_id}/submissions",
        writer,
        {**body, "mapping": MAPPING, "feed_mode": "full"},
        201,
    )
    local = call(client, "GET", a + "/overview", viewer)
    assert local["submission_counts"] == {"received": 1} and local["submissions"] == 1
    assert local["recent"][0]["dataset_id"] == dataset_id
    assert "dataset_name" in local["recent"][0] and "storage_key" not in local["recent"][0]
    assert call(client, "GET", b + "/overview", outsider)["submissions"] == 0
