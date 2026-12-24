#!/usr/bin/env python3
"""Synthetic durable job workflow through a running API, worker and scheduler."""

import argparse
import base64
import json
import secrets
import ssl
import subprocess
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true", help="Use native uv CLI and direct API")
    parser.add_argument("--base-url", help="Loopback API URL including /v1")
    parser.add_argument("--production", action="store_true", help="Test an isolated TLS Compose deployment")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env.production")
    parser.add_argument("--project", default="dataguard-production")
    parser.add_argument("--ca-file", type=Path, help="Trust the test certificate without disabling TLS verification")
    parser.add_argument("--restart-worker", action="store_true",
                        help="Stop/start the local Compose worker to verify durable queued work")
    args = parser.parse_args()
    if args.native and args.production:
        parser.error("Choose native or production Compose mode")
    if args.native and args.restart_worker:
        parser.error("--restart-worker requires local Compose")
    base = (args.base_url or (
        "https://localhost:8443/api/v1" if args.production else
        "http://127.0.0.1:8000/v1" if args.native else "http://127.0.0.1:8080/api/v1"
    )).rstrip("/")
    url = urllib.parse.urlsplit(base)
    if (url.scheme != ("https" if args.production else "http")
        or url.hostname not in ({"localhost", "127.0.0.1"} if args.production else {"127.0.0.1"})
        or url.username or url.password or url.query or url.fragment
        or url.path not in {"/v1", "/api/v1"}):
        parser.error("Use the appropriate local API URL")
    handlers = [NoRedirect(), urllib.request.ProxyHandler({})]
    compose = ["docker", "compose"]
    if args.production:
        from production import Compose
        if args.ca_file is None:
            parser.error("Production smoke requires a trusted CA/certificate file")
        context = ssl.create_default_context(cafile=str(args.ca_file))
        handlers.append(urllib.request.HTTPSHandler(context=context))
        compose = Compose(args.env_file.resolve(), args.project).command
    opener = urllib.request.build_opener(*handlers)
    cli = ["uv", "run", "--locked", "dataguard"] if args.native else [
        *compose, "exec", "-T", "api", "dataguard"
    ]
    cwd = ROOT / "backend" if args.native else ROOT

    def provision(*arguments, password=None):
        result = subprocess.run(
            [*cli, *arguments], cwd=cwd, input=password + "\n" if password else "",
            text=True, capture_output=True, check=True
        )
        return json.loads(result.stdout)

    def request(method, path, token=None, body=None, status=200):
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
        try:
            response = opener.open(req, timeout=120)
        except urllib.error.HTTPError as err:
            response = err
        with response:
            content = response.read()
            if response.status != status:
                # Don't print a successful login response or a private body.
                raise RuntimeError(f"{method} {path}: expected {status}, got {response.status}")
            return json.loads(content) if content else None

    suffix = secrets.token_hex(4)
    tokens, ids = {}, {}
    for role in ("admin", "contributor", "reviewer", "viewer", "outsider"):
        username = f"jobs-{role}-{suffix}"
        password = secrets.token_urlsafe(24)
        ids[role] = provision(
            "create-user", "--username", username, "--display-name", f"Demo {role}",
            "--password-stdin", password=password
        )["account_id"]
        tokens[role] = request("POST", "/auth/login", body={
            "username": username, "password": password
        })["access_token"]
    workspace = provision(
        "bootstrap-workspace", "--workspace-slug", f"jobs-demo-{suffix}",
        "--workspace-name", f"Jobs Demo {suffix}", "--admin-user-id", ids["admin"]
    )["workspace_id"]
    prefix = f"/workspaces/{workspace}"
    for role in ("contributor", "reviewer", "viewer"):
        request("PUT", f"{prefix}/members/{ids[role]}", tokens["admin"], {"role": role})
    def until(read, predicate, timeout=90):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = read()
            if predicate(result):
                return result
            time.sleep(0.5)
        raise RuntimeError("Timed out waiting for durable processing")

    def processing_ready():
        try:
            with opener.open(base.removesuffix("/v1") + "/health/processing", timeout=3) as res:
                return res.status == 200
        except OSError:
            return False

    until(processing_ready, bool, timeout=90)
    supplier = request("POST", prefix + "/suppliers", tokens["admin"], {"name": "Supplier"}, 201)["supplier_id"]
    dataset = request("POST", prefix + "/datasets", tokens["admin"], {
        "supplier_id": supplier, "slug": "inventory", "name": "Inventory"
    }, 201)["dataset_id"]
    dataset_path = prefix + "/datasets/" + dataset
    contract = request("POST", dataset_path + "/contracts", tokens["admin"],
                       json.loads((EXAMPLES / "inventory-contract.json").read_text()))["contract_id"]
    mapping = json.loads((EXAMPLES / "inventory-mapping.json").read_text())
    jobs = prefix + "/jobs"

    def enqueue(task, role="contributor", key=None, at=None, expected=202):
        body = {"request_id": key or str(uuid4()), "task": task}
        if at:
            body["run_at"] = at
        return request("POST", jobs, tokens[role], body, expected)

    def fetch_job(ident):
        result = request("GET", jobs + "/" + ident, tokens["viewer"])
        assert not {"payload", "upload_bytes", "lease_token"} & result.keys()
        return result

    def finish(job):
        result = until(lambda: fetch_job(job["job_id"]),
                       lambda j: j["status"] in ("succeeded", "failed", "cancelled"))
        assert result["status"] == "succeeded", (result["kind"], result["error_code"])
        return result["result"]

    def source(file, mode="full"):
        return {"kind": "ingest", "dataset_id": dataset, "filename": file,
                "file_base64": base64.b64encode((EXAMPLES / file).read_bytes()).decode(),
                "mapping": mapping, "feed_mode": mode}

    request("GET", jobs, status=401)
    request("GET", jobs, tokens["outsider"], status=404)
    enqueue(source("inventory-baseline.csv"), role="viewer", expected=403)
    for version, (file, mode) in enumerate((
        ("inventory-baseline.csv", "full"), ("inventory-next-delta.csv", "delta")
    ), 1):
        upload = source(file, mode)
        key = str(uuid4())
        restarting = args.restart_worker and version == 1
        if restarting:
            subprocess.run([*compose, "stop", "worker"], cwd=ROOT, check=True)
        try:
            job = enqueue(upload, key=key)
            assert enqueue(upload, key=key)["job_id"] == job["job_id"]
            if restarting:
                assert fetch_job(job["job_id"])["status"] == "queued"
        finally:
            if restarting:
                subprocess.run([*compose, "start", "worker"], cwd=ROOT, check=True)
        submission = finish(job)["submission_id"]
        task = {"kind": "process", "submission_id": submission, "contract_id": contract}
        delayed = enqueue(task, at=(datetime.now(UTC) + timedelta(minutes=10)).isoformat())
        assert fetch_job(delayed["job_id"])["status"] == "queued"
        request("POST", jobs + "/" + delayed["job_id"] + "/cancel", tokens["viewer"], status=403)
        assert request("POST", jobs + "/" + delayed["job_id"] + "/cancel",
                       tokens["contributor"])["status"] == "cancelled"
        processed = finish(enqueue(task))
        assert processed["outcome"] == "pass" and processed["projection_outcome"] == "pass"
        if version == 2:
            comparison = request("GET", prefix + "/comparisons/" + processed["comparison_id"], tokens["viewer"])
            assert comparison["counts"] == {"added": 1, "modified": 1, "removed": 0, "unchanged": 0, "carried": 2}
        approval = {"kind": "approve", "comparison_id": processed["comparison_id"], "note": "Synthetic review"}
        enqueue(approval, expected=403)
        result = finish(enqueue(approval, role="reviewer"))
        assert result["snapshot_version"] == version

    blocked = finish(enqueue(source("supplier-inventory.csv")))["submission_id"]
    request("PUT", dataset_path + "/schedule", tokens["contributor"], {"interval_minutes": 1}, 403)
    schedule = request("PUT", dataset_path + "/schedule", tokens["admin"], {"interval_minutes": 1})
    scheduled = until(lambda: request("GET", jobs, tokens["viewer"])["items"],
                      lambda items: any(j["schedule_id"] == schedule["schedule_id"] for j in items))
    scheduled_job = next(j for j in scheduled if j["schedule_id"] == schedule["schedule_id"])
    outcome = finish(scheduled_job)
    assert outcome["submission_id"] == blocked and outcome["outcome"] == "block"
    assert "comparison_id" not in outcome
    request("PUT", dataset_path + "/schedule", tokens["admin"], {"interval_minutes": 1, "enabled": False})
    head = request("GET", dataset_path + "/head", tokens["viewer"])
    assert head["snapshot_id"] == result["snapshot_id"]
    summary = request("GET", jobs + "/summary", tokens["viewer"])
    assert summary["counts"] == {"succeeded": 8, "cancelled": 2}
    assert summary["nodes"]["worker"] >= 1 and summary["nodes"]["scheduler"] >= 1
    for bearer in tokens.values():
        request("POST", "/auth/logout", bearer, status=204)
    checked = ["worker and scheduler readiness", "durable enqueue and idempotency", "future jobs and cancellation",
               "full and delta pipeline", "reviewer approval", "recurring validation without auto-approval",
               "workspace and role isolation", "redacted job metadata", "immutable accepted head"]
    if args.restart_worker:
        checked.append("queued job survives worker stop/start")
    print(json.dumps({"status": "pass", "workspace_id": workspace, "dataset_id": dataset,
                      "snapshot_version": 2, "job_counts": summary["counts"], "checked": checked}, indent=2))


if __name__ == "__main__":
    main()
