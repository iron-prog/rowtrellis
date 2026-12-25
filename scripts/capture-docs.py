#!/usr/bin/env python3
"""Capture real screenshots in a fresh, isolated, disposable Compose project."""

import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import build_opener, ProxyHandler

from docs_assets import ASSETS, CAPTURES, READY, ROOT, gallery, manifest_json, replace_block

SERVICES = {"db", "migrate", "api", "worker", "scheduler", "web"}
BACKEND = {"migrate", "api", "worker", "scheduler"}


def free_ports():
    sockets = []
    try:
        for _ in range(3):
            sock = socket.socket()
            sockets.append(sock)
            sock.bind(("127.0.0.1", 0))
        return tuple(sock.getsockname()[1] for sock in sockets)
    finally:
        for sock in sockets:
            sock.close()


def environment(project, override, ports):
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("COMPOSE_", "DATAGUARD_"))
           and key != "POSTGRES_PASSWORD"}
    env.update(
        COMPOSE_PROJECT_NAME=project,
        COMPOSE_FILE=os.pathsep.join(map(str, (ROOT / "compose.yaml", override))),
        COMPOSE_DISABLE_ENV_FILE="1",
        POSTGRES_PASSWORD=secrets.token_hex(32),
        DATAGUARD_DB_PORT=str(ports[0]),
        DATAGUARD_API_PORT=str(ports[1]),
        DATAGUARD_WEB_PORT=str(ports[2]),
        NO_PROXY="127.0.0.1,localhost",
        no_proxy="127.0.0.1,localhost",
    )
    return env


def validate_config(config, project, ports):
    """Fail closed before starting or removing anything if isolation is different."""
    if config.get("name") != project or set(config["services"]) != SERVICES:
        raise ValueError("Unexpected Compose project or services")
    if set(config.get("volumes", {})) != {"files", "pgdata"}:
        raise ValueError("Unexpected volume set")
    for name, volume in config["volumes"].items():
        if volume.get("name") != f"{project}_{name}" or any(
            volume.get(key) for key in ("external", "driver_opts", "driver")
        ):
            raise ValueError("Storage is not a fresh project-local named volume")
    networks = config.get("networks", {})
    if set(networks) != {"default"} or networks["default"].get("name") != project + "_default" or networks["default"].get("external"):
        raise ValueError("Unexpected network")
    expected = {"db": (ports[0], 5432), "api": (ports[1], 8000), "web": (ports[2], 8080)}
    for name, service in config["services"].items():
        if service.get("container_name") or service.get("network_mode") or service.get("privileged"):
            raise ValueError("Unsafe service override")
        if name in BACKEND and service.get("image") != project + "-backend:local":
            raise ValueError("Backend image tag is not isolated")
        if name == "web" and service.get("image") != project + "-web:local":
            raise ValueError("Web image tag is not isolated")
        for mount in service.get("volumes", []):
            if mount.get("type") != "volume" or mount.get("source") not in ("pgdata", "files"):
                raise ValueError("Non-project mount")
        bindings = service.get("ports", [])
        if name in expected:
            published, target = expected[name]
            if len(bindings) != 1 or (
                bindings[0].get("host_ip"), str(bindings[0].get("published")),
                int(bindings[0]["target"]), bindings[0].get("protocol", "tcp")
            ) != ("127.0.0.1", str(published), target, "tcp"):
                raise ValueError("Unexpected port binding")
        elif bindings:
            raise ValueError("Unexpected published port")


def run(command, env, timeout=900):
    result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True,
                            text=True, timeout=timeout)
    if result.returncode:
        if command[:2] == ["docker", "compose"] and command[2] in ("build", "up", "down"):
            details = (result.stdout + "\n" + result.stderr)
            password = env.get("POSTGRES_PASSWORD")
            if password:
                details = details.replace(password, "[REDACTED]")
            print(details[-12000:], file=sys.stderr)
        # The raw CLI/browser error can contain invitation codes or passwords.
        raise RuntimeError(f"{command[0]} {command[1]} failed (exit {result.returncode})")
    return result.stdout


def capture(temp, browser_executable=None):
    project = "rowtrellis-docs-" + secrets.token_hex(8)
    ports = free_ports()
    override = temp / "compose.capture.json"
    override.write_text(json.dumps({"services": {
        **{name: {"image": project + "-backend:local"} for name in BACKEND},
        "web": {"image": project + "-web:local"},
    }}))
    env = environment(project, override, ports)
    # Child acceptance tests use the identical compose environment, including
    # the explicit file list and generated project name.
    compose = ["docker", "compose"]
    validate_config(json.loads(run(compose + ["config", "--format", "json"], env)),
                    project, ports)
    # Labels are checked even if a container/volume from a prior capture
    # remains. Never reuse an existing project.
    for kind in ("container", "volume", "network"):
        command = ["docker", kind, "ls", "-q"]
        if kind == "container":
            command.append("--all")
        if run(command + ["--filter",
                "label=com.docker.compose.project=" + project], env).strip():
            raise RuntimeError("Capture project already exists")
    readme = (ROOT / "README.md").read_text()
    updated_readme = replace_block(readme, READY)
    print(f"Starting isolated project {project} (loopback only)", flush=True)
    try:
        # Build the shared backend image once; all four backend services reuse it.
        run(compose + ["build", "api", "web"], env, timeout=1800)
        run(compose + ["up", "-d", "--no-build"], env, timeout=1800)
        url = f"http://127.0.0.1:{ports[2]}"
        opener = build_opener(ProxyHandler({}))
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            try:
                with opener.open(url + "/api/health/processing", timeout=3) as response:
                    if json.load(response).get("status") == "ok":
                        break
            except (OSError, ValueError):
                pass
            time.sleep(2)
        else:
            raise RuntimeError("Processing services did not become ready")
        for demo, version in (("dashboard", 3), ("onboarding", 1)):
            print(f"Running synthetic {demo} browser journey", flush=True)
            command = [sys.executable, str(ROOT / f"scripts/demo-{demo}.py"),
                       "--url", url, "--screenshots", str(temp / demo)]
            if browser_executable:
                command += ["--browser-executable", browser_executable]
            result = json.loads(run(command, env, timeout=900))
            if result.get("status") != "pass" or result.get("snapshot_version") != version:
                raise RuntimeError(f"{demo} acceptance checks did not pass")
        output = temp / "gallery"
        output.mkdir()
        for demo, file, _, _ in CAPTURES:
            shutil.copyfile(temp / demo / file, output / file)
        (output / "manifest.json").write_text(manifest_json(output))
    finally:
        print(f"Removing disposable project {project} and its volumes", flush=True)
        run(compose + ["down", "--volumes", "--remove-orphans"], env, timeout=240)
    # No repository writes until both journeys, validation and cleanup pass.
    target = ROOT / ASSETS
    target.mkdir(parents=True, exist_ok=True)
    for path in output.iterdir():
        staged = target / ("." + path.name + ".tmp")
        shutil.copyfile(path, staged)
        staged.replace(target / path.name)
    for path, content in ((ROOT / "README.md", updated_readme),
                          (ROOT / "docs/screenshots.md", gallery())):
        staged = path.with_suffix(".md.tmp")
        staged.write_text(content)
        staged.replace(path)
    print(f"Captured {len(CAPTURES)} genuine screenshots; review before publishing.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser-executable")
    args = parser.parse_args()
    try:
        import playwright  # noqa: F401
    except ImportError:
        parser.error("Install Playwright in the dashboard QA environment first")
    try:
        with tempfile.TemporaryDirectory(prefix="rowtrellis-docs-") as directory:
            capture(Path(directory), args.browser_executable)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        # Do not print potentially sensitive stdout/stderr or raw traceback.
        print(f"Capture failed: {error if isinstance(error, RuntimeError) else type(error).__name__}. No release verification was completed.",
              file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
