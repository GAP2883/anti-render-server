from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import requests

BASE = os.environ.get("BRIDGE_URL", "").rstrip("/")
TOKEN = os.environ.get("DEVICE_TOKEN", "")
POLL_SECONDS = max(2, int(os.environ.get("BRIDGE_POLL_SECONDS", "5")))
DASHBOARD_URL = os.environ.get("ANTI_RENDER_URL", "http://127.0.0.1:8765").rstrip("/")
HEADERS = {"X-Device-Token": TOKEN}
SESSION = requests.Session()
SERVICE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost"}


def load_dotenv_if_present(env_path: Path | None = None) -> None:
    """Load simple KEY=VALUE pairs from a local .env file without overriding existing env vars."""
    path = env_path or (Path(__file__).resolve().parent / ".env")
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        if not key or not key.replace("_", "").isalnum():
            continue
        val = value.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {'"', "'"}:
            val = val[1:-1]
        os.environ.setdefault(key, val)


def validate_runtime_config() -> None:
    parsed_dash = urlparse(DASHBOARD_URL)
    if parsed_dash.scheme != "http" or parsed_dash.hostname not in ALLOWED_LOCAL_HOSTS:
        raise SystemExit("ANTI_RENDER_URL must use http://127.0.0.1:<port> or http://localhost:<port>")
    if not BASE.startswith("https://"):
        raise SystemExit("BRIDGE_URL must begin with https://")
    if len(TOKEN) < 32:
        raise SystemExit("DEVICE_TOKEN must be a long random secret (at least 32 characters)")


def run_api(args: list[str], timeout: int = 15) -> str:
    proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "Command failed")[:1000])
    return proc.stdout.strip()


def find_dashboard_root() -> Path:
    candidates: list[Path] = []
    override = os.environ.get("ANTI_RENDER_HOME", "").strip()
    if override:
        candidates.append(Path(override).expanduser())
    here = Path(__file__).resolve()
    if len(here.parents) >= 3:
        candidates.append(here.parents[2])
    candidates.extend([
        Path.home() / "anti-render-server",
        Path.home() / "my-mobile-render-cloud",
    ])
    for candidate in candidates:
        resolved = candidate.resolve()
        if (resolved / "config" / "services.json").is_file():
            return resolved
    raise RuntimeError(
        "Anti Render Server config/services.json not found. Checked ANTI_RENDER_HOME, "
        "parent project folder, ~/anti-render-server, and ~/my-mobile-render-cloud."
    )


def load_service_allowlist() -> set[str]:
    project = find_dashboard_root()
    config = project / "config" / "services.json"
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
        rows = data.get("services", []) if isinstance(data, dict) else []
        if not isinstance(rows, list):
            raise ValueError("services must be a list")
        return {
            item["name"]
            for item in rows
            if isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and SERVICE_NAME_RE.fullmatch(item["name"])
        }
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise RuntimeError(f"Could not read service allowlist: {exc}") from exc


def dashboard_api(method: str, path: str, timeout: int = 30) -> dict | list:
    parsed = urlparse(DASHBOARD_URL)
    if parsed.scheme != "http" or parsed.hostname not in ALLOWED_LOCAL_HOSTS:
        raise RuntimeError("Refusing to call non-loopback dashboard URL")
    request = Request(
        DASHBOARD_URL + path,
        data=b"{}" if method == "POST" else None,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(131072).decode("utf-8", errors="replace")
            return json.loads(raw)
    except HTTPError as exc:
        detail = exc.read(2000).decode("utf-8", errors="replace")
        raise RuntimeError(f"Dashboard API returned HTTP {exc.code}: {detail}") from exc


def execute_mobile_render(action: str) -> str:
    if action == "mobile_render_health":
        return json.dumps(dashboard_api("GET", "/api/health"))
    if action == "mobile_render_services":
        return json.dumps(dashboard_api("GET", "/api/services"))
    if action == "mobile_render_system_info":
        return json.dumps(dashboard_api("GET", "/api/system/info"))
    if action == "mobile_render_diagnostics":
        return json.dumps({
            "health": dashboard_api("GET", "/api/health"),
            "system": dashboard_api("GET", "/api/system/info"),
            "services": dashboard_api("GET", "/api/services"),
        })

    prefix, separator, service_name = action.partition(":")
    allowed_service_actions = {
        "mobile_render_start",
        "mobile_render_stop",
        "mobile_render_restart",
        "mobile_render_deploy",
        "mobile_render_logs",
        "mobile_render_logs_clear",
    }
    if not separator or prefix not in allowed_service_actions:
        raise ValueError("Unsupported Anti Render Server action")
    if not SERVICE_NAME_RE.fullmatch(service_name):
        raise ValueError("Invalid configured service name")
    if service_name not in load_service_allowlist():
        raise ValueError("Service is not present in config/services.json")

    if prefix == "mobile_render_logs":
        return json.dumps(dashboard_api("GET", f"/api/services/{service_name}/logs?lines=100"))
    if prefix == "mobile_render_logs_clear":
        return json.dumps(dashboard_api("POST", f"/api/services/{service_name}/logs/clear"))
    if prefix == "mobile_render_start":
        return json.dumps(dashboard_api("POST", f"/api/services/{service_name}/start"))
    if prefix == "mobile_render_stop":
        return json.dumps(dashboard_api("POST", f"/api/services/{service_name}/stop"))
    if prefix == "mobile_render_restart":
        return json.dumps(dashboard_api("POST", f"/api/services/{service_name}/restart"))
    return json.dumps(dashboard_api("POST", f"/api/services/{service_name}/deploy", timeout=300))


def execute(action: str) -> str:
    # Fixed Anti Render Server (and compatible legacy mobile_render_*) actions.
    if action.startswith("mobile_render_"):
        return execute_mobile_render(action)

    # Core safe Termux / Android actions (no arbitrary shell execution).
    if action == "battery_status":
        data = json.loads(run_api(["termux-battery-status"]))
        return json.dumps({
            "percentage": data.get("percentage"),
            "status": data.get("status"),
            "health": data.get("health"),
            "plugged": data.get("plugged"),
        })

    if action == "device_time":
        return datetime.now().astimezone().isoformat()

    if action == "storage_summary":
        usage = shutil.disk_usage(str(Path.home()))
        return json.dumps({
            "total_bytes": usage.total,
            "used_bytes": usage.used,
            "free_bytes": usage.free,
            "percent_used": round(usage.used / usage.total * 100, 1) if usage.total else 0.0,
        })

    if action == "notify_test":
        run_api(["termux-notification", "--title", "Anti Render Server", "--content", "Bridge agent connected"])
        return json.dumps({"ok": True})

    if action == "thermal_status":
        base = Path("/sys/class/thermal")
        if not base.is_dir():
            raise RuntimeError("Android thermal sysfs is unavailable at /sys/class/thermal")
        zones = []
        for zone in sorted(base.glob("thermal_zone*"))[:64]:
            try:
                label = (zone / "type").read_text(encoding="utf-8").strip()[:100]
                raw = (zone / "temp").read_text(encoding="utf-8").strip()
                if not re.fullmatch(r"-?\d+(?:\.\d+)?", raw):
                    continue
                val = float(raw)
                celsius = val / 1000.0 if abs(val) >= 1000 else val
                if -20 <= celsius <= 200:
                    zones.append({"type": label, "celsius": round(celsius, 1)})
            except OSError:
                continue
        return json.dumps({"zones": zones})

    raise ValueError("Action is not allowlisted")


def main() -> None:
    global BASE, TOKEN, POLL_SECONDS, DASHBOARD_URL, HEADERS
    load_dotenv_if_present()
    BASE = os.environ.get("BRIDGE_URL", "").rstrip("/")
    TOKEN = os.environ.get("DEVICE_TOKEN", "")
    POLL_SECONDS = max(2, int(os.environ.get("BRIDGE_POLL_SECONDS", "5")))
    DASHBOARD_URL = os.environ.get("ANTI_RENDER_URL", "http://127.0.0.1:8765").rstrip("/")
    HEADERS = {"X-Device-Token": TOKEN}
    validate_runtime_config()

    print(f"Anti Render Server bridge agent started (dashboard: {DASHBOARD_URL}). Ctrl+C to stop.", flush=True)
    while True:
        try:
            response = SESSION.get(BASE + "/device/next", headers=HEADERS, timeout=60)
            response.raise_for_status()
            job = response.json().get("job")
            if job:
                job_id, action = job["id"], job["action"]
                try:
                    result = execute(action)
                    payload = {"status": "completed", "result": result}
                except Exception as exc:
                    payload = {"status": "failed", "result": str(exc)[:1000]}
                done = SESSION.post(
                    f"{BASE}/device/jobs/{job_id}/result",
                    headers=HEADERS,
                    json=payload,
                    timeout=60,
                )
                done.raise_for_status()
                print(f"{action}: {payload['status']}", flush=True)
        except KeyboardInterrupt:
            print("\nAgent stopped.", flush=True)
            break
        except Exception as exc:
            print(f"Connection/agent error: {str(exc)[:300]}", flush=True)
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
