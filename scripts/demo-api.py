#!/usr/bin/env python3
"""Synthetic authenticated workflow through the real API. Local development only."""

import argparse
import base64
import json
import secrets
import subprocess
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
    args = parser.parse_args()
    base = (args.base_url or (
        "http://127.0.0.1:8000/v1" if args.native else "http://127.0.0.1:8080/api/v1"
    )).rstrip("/")
    url = urllib.parse.urlsplit(base)
    if url.scheme != "http" or url.hostname != "127.0.0.1" or url.username or url.password:
        parser.error("Use a local http://127.0.0.1 URL")
    opener = urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}))
    cli = ["uv", "run", "--locked", "dataguard"] if args.native else [
        "docker", "compose", "exec", "-T", "api", "dataguard"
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
        username = f"api-{role}-{suffix}"
        password = secrets.token_urlsafe(24)
        ids[role] = provision(
            "create-user", "--username", username, "--display-name", f"Demo {role}",
            "--password-stdin", password=password
        )["account_id"]
        tokens[role] = request("POST", "/auth/login", body={
            "username": username, "password": password
        })["access_token"]
    workspace = provision(
        "bootstrap-workspace", "--workspace-slug", f"api-demo-{suffix}",
        "--workspace-name", f"API Demo {suffix}", "--admin-user-id", ids["admin"]
    )["workspace_id"]
    prefix = f"/workspaces/{workspace}"
    for role in ("contributor", "reviewer", "viewer"):
        request("PUT", f"{prefix}/members/{ids[role]}", tokens["admin"], {"role": role})
    request("GET", prefix, status=401)
    request("GET", prefix, tokens["outsider"], status=404)
    request("GET", prefix + "/members", tokens["viewer"], status=403)
    supplier = request("POST", prefix + "/suppliers", tokens["admin"], {"name": "Supplier"}, 201)["supplier_id"]
    dataset = request("POST", prefix + "/datasets", tokens["admin"], {
        "supplier_id": supplier, "slug": "inventory", "name": "Inventory"
    }, 201)["dataset_id"]
    contract = request("POST", f"{prefix}/datasets/{dataset}/contracts", tokens["admin"],
                       json.loads((EXAMPLES / "inventory-contract.json").read_text()))["contract_id"]
    mapping = json.loads((EXAMPLES / "inventory-mapping.json").read_text())
    empty = request("GET", prefix + "/overview", tokens["viewer"])
    assert empty["suppliers"] == empty["datasets"] == 1
    assert empty["submissions"] == empty["snapshots"] == 0
    request("GET", prefix + "/overview", tokens["outsider"], status=404)
    for version, (file, mode) in enumerate(
        (("inventory-baseline.csv", "full"), ("inventory-next-delta.csv", "delta")), 1
    ):
        source = {"filename": file, "file_base64": base64.b64encode((EXAMPLES / file).read_bytes()).decode()}
        preview = request("POST", f"{prefix}/datasets/{dataset}/preview", tokens["contributor"], source)
        assert preview["headers"] == ["SKU", "Unit price", "Stock", "Updated", "Note"]
        assert preview["rows"] == (3 if version == 1 else 2)
        request("POST", f"{prefix}/datasets/{dataset}/preview", tokens["viewer"], source, 403)
        before = request("GET", prefix + "/overview", tokens["viewer"])
        assert before["submissions"] == before["snapshots"] == version - 1
        submission = request("POST", f"{prefix}/datasets/{dataset}/submissions", tokens["contributor"], {
            **source, "feed_mode": mode, "mapping": mapping
        }, 201)["submission_id"]
        validation = request("POST", f"{prefix}/submissions/{submission}/validations",
                             tokens["contributor"], {"contract_id": contract}, 201)
        assert validation["outcome"] == "pass"
        comparison = request("POST", f"{prefix}/validations/{validation['validation_run_id']}/comparisons",
                             tokens["contributor"], {}, 201)
        if version == 2:
            assert comparison["counts"] == {
                "added": 1, "modified": 1, "removed": 0, "unchanged": 0, "carried": 2
            }
        decision_path = f"{prefix}/comparisons/{comparison['comparison_id']}/approve"
        request("POST", decision_path, tokens["contributor"], {}, 403)
        decision = request("POST", decision_path, tokens["reviewer"], {"note": "Synthetic demo"})
        assert decision["snapshot_version"] == version
        assert decision["actor"] == f"user:{ids['reviewer']}"
        head = request("GET", f"{prefix}/datasets/{dataset}/head", tokens["viewer"])
        assert head["snapshot_id"] == decision["snapshot_id"]
        overview = request("GET", prefix + "/overview", tokens["viewer"])
        assert overview["submissions"] == overview["snapshots"] == version
        assert overview["submission_counts"] == {"accepted": version}
        assert overview["recent"][0]["submission_id"] == submission
    request("GET", f"{prefix}/datasets/{dataset}/head", tokens["outsider"], status=404)
    request("DELETE", f"{prefix}/members/{ids['contributor']}", tokens["admin"], status=204)
    request("GET", prefix, tokens["contributor"], status=404)
    for bearer in tokens.values():
        request("POST", "/auth/logout", bearer, status=204)
        request("GET", "/auth/me", bearer, status=401)
    print(json.dumps({
        "status": "pass", "workspace_id": workspace, "dataset_id": dataset,
        "head_snapshot_id": head["snapshot_id"], "snapshot_version": 2,
        "checked": ["401 unauthenticated", "403 role denial", "404 tenant isolation",
                    "authenticated approval", "full and delta history", "membership removal",
                    "session revocation", "read-only file preview", "workspace overview counts"]
    }, indent=2))


if __name__ == "__main__":
    main()
