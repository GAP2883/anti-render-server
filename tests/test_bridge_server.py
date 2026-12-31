from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "apps" / "chatgpt-bridge-server"


class BridgeServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmpdir.name) / "test-bridge.db"
        cls.media_dir = Path(cls.tmpdir.name) / "media"
        os.environ["BRIDGE_API_KEY"] = "k" * 40
        os.environ["DEVICE_TOKEN"] = "t" * 40
        os.environ["MCP_PATH_SECRET"] = "secret-mcp-path-123"
        os.environ["DB_PATH"] = str(cls.db_path)
        os.environ["MEDIA_DIR"] = str(cls.media_dir)
        os.environ["ALLOWED_HOSTS"] = "demo.trycloudflare.com"

        spec = importlib.util.spec_from_file_location("ars_bridge_server", SERVER_DIR / "server.py")
        assert spec and spec.loader
        cls.server = importlib.util.module_from_spec(spec)
        sys.modules["ars_bridge_server"] = cls.server
        spec.loader.exec_module(cls.server)

        cls.client_cm = TestClient(cls.server.app)
        cls.client = cls.client_cm.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_cm.__exit__(None, None, None)
        cls.tmpdir.cleanup()

    def test_health_and_dashboard(self) -> None:
        h = self.client.get("/health")
        self.assertEqual(h.status_code, 200)
        self.assertEqual(h.json()["runtime"], "anti-render-server")
        d = self.client.get("/dashboard")
        self.assertEqual(d.status_code, 200)

    def test_allowed_hosts_includes_loopback_and_custom(self) -> None:
        hosts = self.server._build_allowed_hosts()
        self.assertIn("127.0.0.1", hosts)
        self.assertIn("localhost", hosts)
        self.assertIn("demo.trycloudflare.com", hosts)
        self.assertIn("demo.trycloudflare.com:*", hosts)

    def test_job_and_supervisor_round_trip(self) -> None:
        chat_h = {"X-Bridge-Key": "k" * 40}
        dev_h = {"X-Device-Token": "t" * 40}
        bad = self.client.get("/v1/auth-check", headers={"X-Bridge-Key": "wrong"})
        self.assertEqual(bad.status_code, 401)
        self.assertEqual(self.client.get("/v1/auth-check", headers=chat_h).status_code, 200)

        created = self.client.post(
            "/v1/jobs",
            headers=chat_h,
            json={"action": "mobile_render_deploy:demo-app"},
        )
        self.assertEqual(created.status_code, 200)
        jid = created.json()["job_id"]

        nxt = self.client.get("/device/next", headers=dev_h)
        self.assertEqual(nxt.status_code, 200)
        self.assertEqual(nxt.json()["job"]["id"], jid)

        fin = self.client.post(
            f"/device/jobs/{jid}/result",
            headers=dev_h,
            json={"status": "completed", "result": '{"ok": true}'},
        )
        self.assertEqual(fin.status_code, 200)
        self.assertEqual(self.client.get(f"/v1/jobs/{jid}", headers=chat_h).json()["status"], "completed")

        sc = self.client.post("/v1/supervisor/jobs", headers=chat_h, json={"action": "status"})
        self.assertEqual(sc.status_code, 200)
        sjid = sc.json()["job_id"]
        sn = self.client.get("/supervisor/next", headers=dev_h)
        self.assertEqual(sn.json()["job"]["id"], sjid)
        sf = self.client.post(
            f"/supervisor/jobs/{sjid}/result",
            headers=dev_h,
            json={"status": "completed", "result": "running"},
        )
        self.assertEqual(sf.status_code, 200)

    def test_mcp_secret_path_guard(self) -> None:
        self.assertEqual(self.client.get("/mcp").status_code, 404)
        self.assertEqual(self.client.get("/wrong/mcp").status_code, 404)

    def test_dashboard_includes_bridge_server_preset(self) -> None:
        html = (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-preset="bridgeserver"', html)
        self.assertIn("Bridge Server", html)
        self.assertIn("apps/chatgpt-bridge-server", html)

    def test_sync_tunnel_updates_both_env_files(self) -> None:
        spec = importlib.util.spec_from_file_location("ars_sync_tunnel", SERVER_DIR / "sync-tunnel.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            s_env = Path(tmp) / "server.env"
            a_env = Path(tmp) / "agent.env"
            s_env.write_text("ALLOWED_HOSTS=old.trycloudflare.com\nMCP_PATH_SECRET=sec123\n", encoding="utf-8")
            a_env.write_text("BRIDGE_URL=https://old.trycloudflare.com\nDEVICE_TOKEN=tok\n", encoding="utf-8")

            host = mod.apply_hostname("https://new-host.trycloudflare.com/", server_env=s_env, agent_env=a_env, restart=False)
            self.assertEqual(host, "new-host.trycloudflare.com")
            self.assertIn("ALLOWED_HOSTS=new-host.trycloudflare.com", s_env.read_text(encoding="utf-8"))
            self.assertIn("MCP_PATH_SECRET=sec123", s_env.read_text(encoding="utf-8"))
            self.assertIn("BRIDGE_URL=https://new-host.trycloudflare.com", a_env.read_text(encoding="utf-8"))
            self.assertIn("DEVICE_TOKEN=tok", a_env.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
