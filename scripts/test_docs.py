"""Documentation release checks and disposable-capture guardrail tests."""

import copy
import importlib.util
import json
import os
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from docs_assets import ASSETS, CAPTURES, READY, ROOT, gallery, manifest_json, png_info, replace_block


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


capture = module("capture_docs", "capture-docs.py")
verifier = module("verify_docs", "verify-docs.py")


def fake_png():
    """Complete valid synthetic PNG solely for unit tests; never a product asset."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    width, height = 390, 844
    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(bytes((width + 1) * height))) +
            chunk(b"IEND", b""))


class DocumentationTests(unittest.TestCase):
    def test_repository_docs(self):
        self.assertIn("verified", verifier.verify())

    def test_png_integrity(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "capture.png"
            path.write_bytes(fake_png())
            self.assertEqual(png_info(path)["width"], 390)
            path.write_bytes(fake_png()[:-1])
            with self.assertRaises(ValueError):
                png_info(path)

    def test_marker_missing_or_duplicate(self):
        for readme in ("missing", "<!-- BEGIN GENERATED SCREENSHOTS -->" * 2):
            with self.assertRaises(ValueError):
                replace_block(readme, READY)

    def test_release_manifest_and_tampering(self):
        import shutil
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copytree(ROOT / "docs", root / "docs")
            for relative in ("README.md", "LICENSE", "CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md"):
                shutil.copyfile(ROOT / relative, root / relative)
            # Create only fixture targets required by local documentation links.
            for name in ("frontend", "backend", "examples", "scripts", "deploy"):
                (root / name).mkdir()
            (root / "frontend/public/brand").mkdir(parents=True)
            (root / "frontend/public/brand/rowtrellis-mark.svg").touch()
            (root / "examples/README.md").touch()
            # Force pending even when run after actual captures are committed.
            images = root / ASSETS
            if images.exists():
                shutil.rmtree(images)
            from docs_assets import PENDING
            readme = root / "README.md"
            readme.write_text(replace_block(readme.read_text(), PENDING))
            (root / "docs/screenshots.md").write_text("# Pending\n")
            with self.assertRaisesRegex(ValueError, "capture the real screenshots"):
                verifier.verify(root, release=True)
            images.mkdir(parents=True)
            for _, file, _, _ in CAPTURES:
                (images / file).write_bytes(fake_png())
            (images / "manifest.json").write_text(manifest_json(images))
            (root / "docs/screenshots.md").write_text(gallery())
            readme.write_text(replace_block(readme.read_text(), READY))
            self.assertIn("integrity verified", verifier.verify(root, release=True))
            (images / "dashboard.png").write_bytes(b"bad")
            with self.assertRaises(ValueError):
                verifier.verify(root, release=True)


class IsolationTests(unittest.TestCase):
    project = "rowtrellis-docs-test"
    ports = (55001, 55002, 55003)

    def config(self):
        services = {name: {} for name in capture.SERVICES}
        for name in capture.BACKEND:
            services[name]["image"] = self.project + "-backend:local"
        services["web"]["image"] = self.project + "-web:local"
        for name, published, target in zip(("db", "api", "web"), self.ports, (5432, 8000, 8080)):
            services[name]["ports"] = [{"host_ip": "127.0.0.1", "published": str(published), "target": target}]
        return {"name": self.project, "services": services,
                "volumes": {n: {"name": f"{self.project}_{n}"} for n in ("files", "pgdata")},
                "networks": {"default": {"name": self.project + "_default"}}}

    def test_config_and_adversarial_changes(self):
        valid = self.config()
        capture.validate_config(valid, self.project, self.ports)
        for mutate in (
            lambda c: c.update(name="dataguard"),
            lambda c: c["volumes"]["files"].update(external=True),
            lambda c: c["volumes"]["pgdata"].update(name="dataguard_pgdata"),
            lambda c: c["services"]["api"].update(volumes=[{"type": "bind", "source": "/tmp"}]),
            lambda c: c["services"]["web"]["ports"][0].update(host_ip="0.0.0.0"),
            lambda c: c["services"]["worker"].update(image="dataguard-backend:local"),
            lambda c: c["networks"]["default"].update(external=True),
        ):
            invalid = copy.deepcopy(valid)
            mutate(invalid)
            with self.assertRaises(ValueError):
                capture.validate_config(invalid, self.project, self.ports)

    def test_environment_drops_existing_project_values(self):
        with patch.dict(os.environ, {"COMPOSE_PROJECT_NAME": "dataguard",
                                     "COMPOSE_FILE": "compose.production.yaml",
                                     "COMPOSE_ENV_FILES": ".env.production",
                                     "DATAGUARD_DATABASE_URL": "secret",
                                     "POSTGRES_PASSWORD": "existing-password"}):
            env = capture.environment(self.project, ROOT / "override.json", self.ports)
        self.assertEqual(env["COMPOSE_PROJECT_NAME"], self.project)
        self.assertEqual(env["COMPOSE_DISABLE_ENV_FILE"], "1")
        self.assertNotIn("COMPOSE_ENV_FILES", env)
        self.assertNotIn("DATAGUARD_DATABASE_URL", env)
        self.assertNotEqual(env["POSTGRES_PASSWORD"], "existing-password")

    def test_build_failure_cleans_up_only_capture_project(self):
        calls = []
        def fake_run(command, env, **kwargs):
            calls.append((command, env["COMPOSE_PROJECT_NAME"]))
            if "config" in command:
                return json.dumps(self.config())
            if "up" in command:
                raise RuntimeError("build failed")
            return ""
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(capture.secrets, "token_hex", return_value="test"), \
             patch.object(capture, "free_ports", return_value=self.ports), \
             patch.object(capture, "run", side_effect=fake_run):
            with self.assertRaisesRegex(RuntimeError, "build failed"):
                capture.capture(Path(temp))
        self.assertEqual(
            [cmd for cmd, _ in calls if cmd[:2] == ["docker", "compose"]
             and cmd[2] in ("build", "up")],
            [["docker", "compose", "build", "api", "web"],
             ["docker", "compose", "up", "-d", "--no-build"]],
        )
        self.assertEqual(calls[-1], (["docker", "compose", "down", "--volumes", "--remove-orphans"], self.project))
        self.assertTrue(all(project == self.project for _, project in calls))


if __name__ == "__main__":
    unittest.main()
