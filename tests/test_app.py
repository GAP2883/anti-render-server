from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app import main as mmrc


class MobileRenderCloudTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name).resolve()
        (self.root / "config").mkdir()
        (self.root / "logs").mkdir()
        (self.root / "public").mkdir()
        (self.root / "apps").mkdir()
        (self.root / "public" / "index.html").write_text("<h1>OK</h1>", encoding="utf-8")
        # Copy real UI and static assets into temp root.
        real_root = Path(__file__).resolve().parents[1]
        shutil.copytree(real_root / "app" / "templates", self.root / "app" / "templates")
        shutil.copytree(real_root / "app" / "static", self.root / "app" / "static")

        self.patches = [
            mock.patch.object(mmrc, "ROOT", self.root),
            mock.patch.object(mmrc, "CONFIG", self.root / "config" / "services.json"),
            mock.patch.object(mmrc, "LOGS", self.root / "logs"),
            mock.patch.object(mmrc, "PUBLIC", self.root / "public"),
            mock.patch.object(mmrc, "APPS", self.root / "apps"),
            mock.patch.object(mmrc, "STATIC", self.root / "app" / "static"),
            mock.patch.object(mmrc, "STATE", self.root / "logs" / "service-pids.json"),
        ]
        for p in self.patches:
            p.start()
        mmrc.children.clear()
        mmrc.runtime_meta.clear()
        self.client = TestClient(mmrc.app)

    def tearDown(self) -> None:
        for name in list(mmrc.children.keys()):
            try:
                mmrc.stop_service_impl(name)
            except Exception:
                pass
        mmrc.children.clear()
        mmrc.runtime_meta.clear()
        for p in reversed(self.patches):
            p.stop()
        self.tmpdir.cleanup()

    def test_dashboard_and_pwa_assets(self) -> None:
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertIn("My Mobile Render Cloud", self.client.get("/").text)
        m = self.client.get("/manifest.json")
        self.assertEqual(m.status_code, 200)
        self.assertIn("application/manifest+json", m.headers["content-type"])
        sw = self.client.get("/sw.js")
        self.assertEqual(sw.status_code, 200)
        icon = self.client.get("/icon.svg")
        self.assertEqual(icon.status_code, 200)
        self.assertIn("image/svg+xml", icon.headers["content-type"])

    def test_health_and_system_info(self) -> None:
        h = self.client.get("/api/health")
        self.assertEqual(h.status_code, 200)
        data = h.json()
        self.assertEqual(data["status"], "online")
        self.assertEqual(data["services"], {"running": 0, "total": 0})
        info = self.client.get("/api/system/info")
        self.assertEqual(info.status_code, 200)
        self.assertIn("python", info.json())

    def test_crud_and_env_isolation(self) -> None:
        app_dir = self.root / "apps" / "env-demo"
        app_dir.mkdir(parents=True)
        (app_dir / ".env").write_text("DEMO_SECRET=top-secret-value\n", encoding="utf-8")

        payload = {
            "name": "env-demo",
            "label": "Env Demo",
            "command": [
                sys.executable,
                "-c",
                "import os, time; print(os.environ.get('DEMO_SECRET'), flush=True); time.sleep(20)",
            ],
            "cwd": "apps/env-demo",
            "port": 9012,
            "env_file": "apps/env-demo/.env",
        }
        r = self.client.post("/api/services", json=payload)
        self.assertEqual(r.status_code, 201)
        self.assertTrue(r.json()["has_env_file"])
        self.assertNotIn("top-secret-value", r.text)

        dup = self.client.post("/api/services", json=payload)
        self.assertEqual(dup.status_code, 409)

        upd = self.client.put("/api/services/env-demo", json={"label": "Env Demo Updated"})
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.json()["label"], "Env Demo Updated")

        start = self.client.post("/api/services/env-demo/start")
        self.assertEqual(start.status_code, 200)
        time.sleep(0.25)
        logs = self.client.get("/api/services/env-demo/logs").json()["lines"]
        self.assertTrue(any("top-secret-value" in line for line in logs))

        clear = self.client.post("/api/services/env-demo/logs/clear")
        self.assertEqual(clear.status_code, 200)
        self.assertEqual(self.client.get("/api/services/env-demo/logs").json()["lines"], [])

        delete = self.client.delete("/api/services/env-demo")
        self.assertEqual(delete.status_code, 200)
        self.assertEqual(self.client.get("/api/services").json(), [])

    def test_restart_and_recovered_stop_ignores_zombie(self) -> None:
        self.client.post(
            "/api/services",
            json={
                "name": "sleeper",
                "label": "Sleeper",
                "command": [sys.executable, "-c", "import time; time.sleep(30)"],
                "cwd": "public",
            },
        )
        r1 = self.client.post("/api/services/sleeper/start")
        self.assertEqual(r1.status_code, 200)
        pid1 = r1.json()["pid"]

        rst = self.client.post("/api/services/sleeper/restart")
        self.assertEqual(rst.status_code, 200)
        pid2 = rst.json()["pid"]
        self.assertNotEqual(pid1, pid2)

        # Simulate dashboard restart so stop() goes through ProcessHandle.
        mmrc.children.clear()
        s = self.client.get("/api/services").json()
        self.assertTrue(s[0]["running"])
        self.assertEqual(s[0]["pid"], pid2)

        stopped = self.client.post("/api/services/sleeper/stop")
        self.assertEqual(stopped.status_code, 200)
        self.assertEqual(stopped.json()["message"], "Stopped")
        self.assertFalse(self.client.get("/api/services").json()[0]["running"])

    def test_missing_command_and_immediate_crash(self) -> None:
        self.client.post(
            "/api/services",
            json={
                "name": "missing-bin",
                "label": "Missing Bin",
                "command": ["nonexistent_bin_xyz_999"],
                "cwd": "public",
            },
        )
        r_miss = self.client.post("/api/services/missing-bin/start")
        self.assertEqual(r_miss.status_code, 400)
        self.assertIn("Could not start command", r_miss.json()["detail"])

        self.client.post(
            "/api/services",
            json={
                "name": "crasher",
                "label": "Crasher",
                "command": [sys.executable, "-c", "import sys; print('boom', flush=True); sys.exit(2)"],
                "cwd": "public",
            },
        )
        r_crash = self.client.post("/api/services/crasher/start")
        self.assertEqual(r_crash.status_code, 500)
        self.assertIn("boom", r_crash.json()["detail"])

    def test_path_traversal_blocked(self) -> None:
        bad_cwd = self.client.post(
            "/api/services",
            json={"name": "bad-cwd", "label": "Bad", "command": [sys.executable], "cwd": "/tmp"},
        )
        self.assertEqual(bad_cwd.status_code, 400)
        bad_log = self.client.post(
            "/api/services",
            json={
                "name": "bad-log",
                "label": "Bad",
                "command": [sys.executable],
                "cwd": "public",
                "log_file": "../escape.log",
            },
        )
        self.assertEqual(bad_log.status_code, 400)
        bad_env = self.client.post(
            "/api/services",
            json={
                "name": "bad-env",
                "label": "Bad",
                "command": [sys.executable],
                "cwd": "public",
                "env_file": "../secret.env",
            },
        )
        self.assertEqual(bad_env.status_code, 400)

    def test_deploy_runs_build_command_and_restarts(self) -> None:
        self.client.post(
            "/api/services",
            json={
                "name": "builder",
                "label": "Builder",
                "command": [sys.executable, "-c", "import time; time.sleep(30)"],
                "cwd": "apps/builder",
                "build_command": [sys.executable, "-c", "print('build-ok', flush=True)"],
            },
        )
        self.assertEqual(self.client.post("/api/services/builder/start").status_code, 200)
        dep = self.client.post("/api/services/builder/deploy")
        self.assertEqual(dep.status_code, 200)
        data = dep.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["restarted"])
        self.assertEqual(data["steps"][0], {"step": "build", "exit_code": 0})
        logs = "\n".join(self.client.get("/api/services/builder/logs").json()["lines"])
        self.assertIn("build-ok", logs)


if __name__ == "__main__":
    unittest.main()
