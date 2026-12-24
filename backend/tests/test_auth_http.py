"""Authentication primitives, bounded requests, and API schema regression tests."""

import asyncio
from contextlib import ExitStack
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from dataguard.api import create_app
from dataguard.auth.service import (
    DUMMY_HASH,
    AccessError,
    hash_password,
    password_bytes,
    safe_name,
    user_name,
    verify_password,
)
from dataguard.http.guard import AUTH_LIMIT, LoginGate, RequestGuard
from dataguard.http.routes import Upload, decode_upload

PASSWORD = "synthetic-test-password-long"  # noqa: S105


def test_password_encoding():
    first = hash_password(PASSWORD)
    second = hash_password(PASSWORD)
    assert first != second
    assert PASSWORD not in first
    assert verify_password(PASSWORD, first)
    assert not verify_password(PASSWORD + "x", first)
    assert not verify_password(PASSWORD, "bad format")
    assert not verify_password(PASSWORD, DUMMY_HASH)
    assert not verify_password("x" * 129, first)
    assert password_bytes("\ud800") is None
    assert password_bytes("a\x00b") is None
    for invalid in ("short", "x" * 129, "\x00" * 16):
        with pytest.raises(AccessError):
            hash_password(invalid)


def test_names():
    assert user_name(" Alice-1 ") == "alice-1"
    assert safe_name("Supplier") == "Supplier"
    for invalid in ("x", "a/b", "a😀c"):
        with pytest.raises(AccessError):
            user_name(invalid)
    for invalid in ("", " x", "x\n", "x" * 161):
        with pytest.raises(AccessError):
            safe_name(invalid)


def test_login_gate():
    clock = [0.0]
    gate = LoginGate(5, lambda: clock[0])
    with ExitStack() as stack:
        for _ in range(4):
            stack.enter_context(gate.attempt())
        with pytest.raises(AccessError, match="capacity"), gate.attempt():
            pass
    with pytest.raises(AccessError, match="attempts"), gate.attempt():
        pass
    clock[0] = 60.0
    with gate.attempt():
        pass


@pytest.mark.parametrize(
    ("headers", "chunks", "status"),
    [
        ([(b"content-length", b"bad")], [b""], 400),
        ([(b"content-length", b"999999")], [b""], 413),
        ([(b"content-length", b"1"), (b"content-length", b"1")], [b"x"], 400),
        ([(b"content-length", b"3")], [b"{}"], 400),
        ([(b"content-encoding", b"gzip")], [b""], 415),
        ([], [b"{}"], 415),
        ([(b"content-type", b"application/json")], [b"x" * AUTH_LIMIT, b"x"], 413),
        ([(b"content-type", b"application/json; charset=utf-8")], [b"{", b"}"], 200),
    ],
)
def test_request_guard(headers, chunks, status):
    async def run():
        messages = []
        inputs = iter(chunks)

        async def receive():
            chunk = next(inputs)
            return {"type": "http.request", "body": chunk, "more_body": chunk is not chunks[-1]}

        async def send(message):
            messages.append(message)

        async def downstream(scope, receive, send):
            assert (await receive())["body"] == b"{}"
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        guard = RequestGuard(downstream)
        await guard(
            {"type": "http", "method": "POST", "path": "/v1/auth/login", "headers": headers},
            receive,
            send,
        )
        assert messages[0]["status"] == status
        assert (b"cache-control", b"no-store") in messages[0]["headers"]
        assert (b"x-content-type-options", b"nosniff") in messages[0]["headers"]

    asyncio.run(run())


def test_schema_errors_are_redacted():
    app = create_app(engine=Mock())
    with TestClient(app) as client:
        assert client.get("/health/live").headers["cache-control"] == "no-store"
        response = client.get("/v1/workspaces")
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        response = client.post("/v1/auth/login", json={"password": PASSWORD, "extra": PASSWORD})
        assert response.status_code == 422
        assert PASSWORD not in response.text
        assert client.post("/v1/auth/login", content=b"x").status_code == 415
        assert client.post("/v1/auth/login", content=b"x" * (AUTH_LIMIT + 1)).status_code == 413
        schema = client.get("/openapi.json").json()
        assert schema["components"]["securitySchemes"]["BearerSession"]["scheme"] == "bearer"
        for path, operations in schema["paths"].items():
            if path.startswith("/v1/") and path not in {"/v1/auth/login", "/v1/auth/activate"}:
                assert all("security" in operation for operation in operations.values())


@pytest.mark.parametrize(
    "filename,encoded,code",
    [
        ("../x.csv", "eA==", "invalid_filename"),
        ("x.txt", "eA==", "invalid_filename"),
        ("x.csv", "!!!!", "invalid_base64"),
    ],
)
def test_upload_rejects_invalid_input(filename, encoded, code):
    body = Upload.model_validate(
        {
            "filename": filename,
            "file_base64": encoded,
            "mapping": {"columns": [{"source": "SKU", "target": "sku", "kind": "string"}]},
            "feed_mode": "full",
        }
    )
    with pytest.raises(AccessError) as exc:
        decode_upload(body)
    assert exc.value.code == code
