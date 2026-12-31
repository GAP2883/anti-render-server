from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BRIDGE_DIR = ROOT / "apps" / "chatgpt-bridge"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class BridgeIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.agent = _load_module("ars_bridge_agent", BRIDGE_DIR / "agent.py")
        cls.supervisor = _load_module("ars_bridge_supervisor", BRIDGE_DIR / "bridge_supervisor.py")

    def test_find_dashboard_root_via_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "config").mkdir()
            (root / "config" / "services.json").write_text('{"services": []}', encoding="utf-8")
            with mock.patch.dict("os.environ", {"ANTI_RENDER_HOME": str(root)}):
                self.assertEqual(self.agent.find_dashboard_root(), root)

    def test_allowlist_and_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "config").mkdir()
            (root / "config" / "services.json").write_text(
                json.dumps({"services": [{"name": "demo-app"}]}),
                encoding="utf-8",
            )
            calls: list[tuple[str, str]] = []

            def fake_api(method: str, path: str, timeout: int = 30):
                calls.append((method, path))
                return {"ok": True, "method": method, "path": path}

            with mock.patch.dict("os.environ", {"ANTI_RENDER_HOME": str(root)}), mock.patch.object(
                self.agent, "dashboard_api", side_effect=fake_api
            ):
                self.agent.execute("mobile_render_health")
                self.agent.execute("mobile_render_system_info")
                self.agent.execute("mobile_render_services")
                self.agent.execute("mobile_render_start:demo-app")
                self.agent.execute("mobile_render_stop:demo-app")
                self.agent.execute("mobile_render_restart:demo-app")
                self.agent.execute("mobile_render_deploy:demo-app")
                self.agent.execute("mobile_render_logs:demo-app")
                self.agent.execute("mobile_render_logs_clear:demo-app")
                with self.assertRaises(ValueError):
                    self.agent.execute("mobile_render_start:unlisted-app")
                with self.assertRaises(ValueError):
                    self.agent.execute("run_shell_command:id")

            self.assertIn(("GET", "/api/health"), calls)
            self.assertIn(("GET", "/api/system/info"), calls)
            self.assertIn(("POST", "/api/services/demo-app/restart"), calls)
            self.assertIn(("POST", "/api/services/demo-app/deploy"), calls)
            self.assertIn(("POST", "/api/services/demo-app/logs/clear"), calls)

    def test_supervisor_rejects_unknown_action(self) -> None:
        self.assertEqual(self.supervisor.handle("status"), "stopped")
        with self.assertRaises(ValueError):
            self.supervisor.handle("shell")

    def test_supervisor_auto_restart_and_stop_flag(self) -> None:
        sup = self.supervisor
        sup.child = None
        sup._shutdown = False
        sup._desired_running = True
        sup._restart_attempts = 0
        sup._next_restart_monotonic = 0.0

        with mock.patch.object(sup, "start_agent", return_value="started (pid 123)") as start_mock:
            msg = sup.ensure_agent_running(now=100.0)
            self.assertEqual(msg, "auto-restart #1: started (pid 123)")
            self.assertEqual(start_mock.call_count, 1)
            # Inside backoff window: should not restart again immediately.
            self.assertIsNone(sup.ensure_agent_running(now=102.0))
            self.assertEqual(start_mock.call_count, 1)
            # After backoff elapses: restarts again.
            msg2 = sup.ensure_agent_running(now=110.0)
            self.assertEqual(msg2, "auto-restart #2: started (pid 123)")
            self.assertEqual(start_mock.call_count, 2)

            # Explicit stop disables auto-restart.
            sup.stop_agent(mark_stopped=True)
            self.assertIsNone(sup.ensure_agent_running(now=500.0))
            self.assertEqual(start_mock.call_count, 2)

    def test_dashboard_includes_bridge_supervisor_preset(self) -> None:
        html = (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-preset="bridge"', html)
        self.assertIn("Bridge Supervisor", html)
        self.assertIn("bridge_supervisor.py", html)
        self.assertIn("apps/chatgpt-bridge/.env", html)


if __name__ == "__main__":
    unittest.main()
