from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
AGENT = ROOT / "agent.py"
PID_FILE = ROOT / ".bridge-agent.pid"
LOG_FILE = ROOT / "bridge-agent.log"
LOCK_FILE = ROOT / ".bridge-supervisor.lock"

BASE = ""
TOKEN = ""
HEADERS: dict[str, str] = {}
SESSION = requests.Session()
child: subprocess.Popen | None = None
_shutdown = False


def load_dotenv_if_present(env_path: Path | None = None) -> None:
    """Load simple KEY=VALUE pairs from a local .env file without overriding existing env vars."""
    path = env_path or (ROOT / ".env")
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


def start_agent() -> str:
    global child
    if child is not None and child.poll() is None:
        return "already running"
    if not AGENT.is_file():
        raise RuntimeError(f"Agent file not found: {AGENT}")
    with open(LOG_FILE, "a", encoding="utf-8") as log:
        child = subprocess.Popen(
            [sys.executable, str(AGENT)],
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env=os.environ.copy(),
        )
    PID_FILE.write_text(str(child.pid), encoding="ascii")
    time.sleep(1)
    if child.poll() is not None:
        raise RuntimeError(f"Agent exited during startup; inspect {LOG_FILE}")
    return f"started (pid {child.pid})"


def stop_agent() -> str:
    global child
    if child is None or child.poll() is not None:
        child = None
        PID_FILE.unlink(missing_ok=True)
        return "already stopped"
    pid = child.pid
    child.terminate()
    try:
        child.wait(timeout=8)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=3)
    child = None
    PID_FILE.unlink(missing_ok=True)
    return f"stopped (pid {pid})"


def agent_status() -> str:
    if child is not None and child.poll() is None:
        return f"running (pid {child.pid})"
    return "stopped"


def handle(action: str) -> str:
    if action == "status":
        return agent_status()
    if action == "start":
        return start_agent()
    if action == "stop":
        return stop_agent()
    if action == "restart":
        stop_agent()
        return start_agent()
    raise ValueError("Unsupported supervisor action")


def report(job_id: str, status: str, result: str) -> None:
    response = SESSION.post(
        f"{BASE}/supervisor/jobs/{job_id}/result",
        headers=HEADERS,
        json={"status": status, "result": str(result)[:3500]},
        timeout=30,
    )
    response.raise_for_status()


def _on_signal(_signum, _frame) -> None:
    global _shutdown
    _shutdown = True


def main() -> None:
    global BASE, TOKEN, HEADERS, _shutdown
    load_dotenv_if_present()
    BASE = os.environ.get("BRIDGE_URL", "").rstrip("/")
    TOKEN = os.environ.get("DEVICE_TOKEN", "")
    HEADERS = {"X-Device-Token": TOKEN}

    if not BASE.startswith("https://") or len(TOKEN) < 32:
        raise SystemExit(
            "BRIDGE_URL (https://...) and DEVICE_TOKEN (32+ chars) must be set in env or apps/chatgpt-bridge/.env"
        )

    ROOT.mkdir(parents=True, exist_ok=True)
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    try:
        subprocess.run(
            ["termux-wake-lock"],
            check=False,
            timeout=8,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass

    with open(LOCK_FILE, "w", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Bridge supervisor is already running")

        print("Anti Render Server bridge supervisor started.", flush=True)
        try:
            print(f"agent: {start_agent()}", flush=True)
        except Exception as exc:
            print(f"agent startup failed: {exc}", flush=True)

        try:
            while not _shutdown:
                try:
                    response = SESSION.get(f"{BASE}/supervisor/next", headers=HEADERS, timeout=45)
                    response.raise_for_status()
                    job = response.json().get("job")
                    if job:
                        try:
                            result = handle(job["action"])
                            report(job["id"], "completed", result)
                            print(f'{job["action"]}: {result}', flush=True)
                        except Exception as exc:
                            report(job["id"], "failed", str(exc))
                            print(f'{job["action"]}: failed: {exc}', flush=True)
                except Exception as exc:
                    if _shutdown:
                        break
                    print(f"Supervisor connection error: {str(exc)[:250]}", flush=True)
                time.sleep(4)
        finally:
            print(f"agent: {stop_agent()}", flush=True)
            try:
                subprocess.run(
                    ["termux-wake-unlock"],
                    check=False,
                    timeout=8,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass
            print("Bridge supervisor stopped.", flush=True)


if __name__ == "__main__":
    main()
