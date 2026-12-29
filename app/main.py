from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "services.json"
LOGS = ROOT / "logs"
PUBLIC = ROOT / "public"
APPS = ROOT / "apps"
STATIC = ROOT / "app" / "static"
STATE = LOGS / "service-pids.json"

LOGS.mkdir(exist_ok=True)
CONFIG.parent.mkdir(exist_ok=True)
PUBLIC.mkdir(exist_ok=True)
APPS.mkdir(exist_ok=True)

children: dict[str, Any] = {}
runtime_meta: dict[str, dict[str, Any]] = {}
_state_lock = threading.RLock()
_stop_monitor = threading.Event()
_MAX_AUTO_RESTARTS = 3
_STABLE_SECONDS = 30.0
_MONITOR_INTERVAL = 5.0


class ServiceSpec(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    label: str = Field(min_length=1, max_length=80)
    command: list[str] = Field(min_length=1)
    cwd: str = Field(default="public", min_length=1)
    log_file: str = Field(min_length=1)
    port: int | None = Field(default=None, ge=1, le=65535)
    env_file: str | None = None
    build_command: list[str] | None = None
    auto_restart: bool = False


class ServiceCreate(ServiceSpec):
    log_file: str | None = None
    create_cwd: bool = True


class ServiceUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=80)
    command: list[str] | None = Field(default=None, min_length=1)
    cwd: str | None = Field(default=None, min_length=1)
    log_file: str | None = Field(default=None, min_length=1)
    port: int | None = Field(default=None, ge=1, le=65535)
    env_file: str | None = None
    build_command: list[str] | None = None
    auto_restart: bool | None = None


class DeployRequest(BaseModel):
    start_after: bool | None = None


class ProcessHandle:
    def __init__(self, pid: int, start_ticks: int):
        self.pid, self.start_ticks = pid, start_ticks

    def poll(self) -> int | None:
        return None if process_matches(self.pid, self.start_ticks) else 0

    def wait(self, timeout: float | None = None) -> int:
        deadline = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired("service", timeout)
            time.sleep(0.1)
        return 0


def read_state() -> dict[str, Any]:
    with _state_lock:
        try:
            data = json.loads(STATE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}


def write_state(data: dict[str, Any]) -> None:
    with _state_lock:
        LOGS.mkdir(exist_ok=True)
        temp = STATE.with_suffix(".tmp")
        temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(temp, STATE)


def proc_start_ticks(pid: int) -> int | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        tail = raw[raw.rfind(")") + 2 :].split()
        # Treat zombie and dead states as no longer running so stop() cannot hang.
        if not tail or tail[0] in {"Z", "X", "x"}:
            return None
        return int(tail[19])
    except (OSError, ValueError, IndexError):
        return None


def process_matches(pid: int, ticks: int) -> bool:
    current = proc_start_ticks(pid)
    return current is not None and current == ticks


def resolve_inside_root(raw_path: str, label: str) -> Path:
    configured = Path(raw_path).expanduser()
    resolved = (ROOT / configured).resolve() if not configured.is_absolute() else configured.resolve()
    if ROOT not in resolved.parents:
        raise HTTPException(400, f"{label} must be inside the project directory")
    return resolved


def load_env_file(spec: dict[str, Any]) -> dict[str, str]:
    env_file = spec.get("env_file")
    if not env_file:
        return {}
    path = resolve_inside_root(env_file, "Env file")
    if not path.is_file():
        return {}
    parsed: dict[str, str] = {}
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
        parsed[key] = val
    return parsed


def load_services() -> list[dict[str, Any]]:
    if not CONFIG.exists():
        return []
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8"))
        rows = data.get("services", [])
        if not isinstance(rows, list):
            raise ValueError("services must be a list")
        items = [ServiceSpec.model_validate(x).model_dump() for x in rows]
        names = [x["name"] for x in items]
        if len(names) != len(set(names)):
            raise ValueError("service names must be unique")
        return items
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, f"Invalid services.json: {exc}") from exc


def save_services(items: list[dict[str, Any]]) -> None:
    with _state_lock:
        CONFIG.parent.mkdir(exist_ok=True)
        temp = CONFIG.with_suffix(".json.tmp")
        temp.write_text(json.dumps({"services": items}, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, CONFIG)


def get_spec(name: str) -> dict[str, Any]:
    for item in load_services():
        if item["name"] == name:
            return item
    raise HTTPException(404, "Service is not configured")


def get_process(name: str):
    proc = children.get(name)
    if proc and proc.poll() is None:
        return proc
    children.pop(name, None)
    state = read_state()
    saved = state.get(name)
    if isinstance(saved, dict):
        try:
            pid, ticks = int(saved["pid"]), int(saved["start_ticks"])
        except (KeyError, TypeError, ValueError):
            pid, ticks = -1, -1
        if pid > 1 and process_matches(pid, ticks):
            handle = ProcessHandle(pid, ticks)
            children[name] = handle
            return handle
        state.pop(name, None)
        write_state(state)
    return None


def get_log_path(spec: dict[str, Any]) -> Path:
    path = resolve_inside_root(spec["log_file"], "Log file")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def tail_log_lines(spec: dict[str, Any], lines: int = 100) -> list[str]:
    path = get_log_path(spec)
    if not path.exists():
        return []
    content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return content[-max(1, min(lines, 500)) :]


def start_service_impl(spec: dict[str, Any], reset_restarts: bool = True) -> dict[str, Any]:
    name = spec["name"]
    existing = get_process(name)
    if existing:
        return {"ok": True, "pid": existing.pid, "message": "Already running"}

    cwd = resolve_inside_root(spec["cwd"], "Working directory")
    if not cwd.is_dir():
        raise HTTPException(
            400, f"Working directory does not exist inside project: {spec['cwd']}"
        )

    cmd = spec.get("command")
    if not cmd or not all(isinstance(x, str) and x.strip() for x in cmd):
        raise HTTPException(400, "Invalid command: provide non-empty string arguments")

    env = os.environ.copy()
    env.update(load_env_file(spec))
    if spec.get("port") is not None and "PORT" not in env:
        env["PORT"] = str(spec["port"])

    log_path = get_log_path(spec)
    log = log_path.open("ab")
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    except (FileNotFoundError, PermissionError, OSError) as exc:
        log.close()
        raise HTTPException(400, f"Could not start command '{cmd[0]}': {exc}") from exc
    log.close()

    # Wait briefly to catch immediate startup failures cleanly.
    time.sleep(0.15)
    exit_code = proc.poll()
    if exit_code is not None and exit_code != 0:
        recent = tail_log_lines(spec, lines=5)
        detail = recent[-1] if recent else f"Exited immediately with code {exit_code}"
        meta = runtime_meta.setdefault(name, {})
        meta["last_error"] = detail
        raise HTTPException(500, f"Service failed to start (code {exit_code}): {detail}")

    ticks = proc_start_ticks(proc.pid)
    if exit_code == 0 or ticks is None:
        return {"ok": True, "pid": proc.pid, "message": "Command finished immediately (exit 0)"}

    proc.start_ticks = ticks
    now = int(time.time())
    children[name] = proc
    state = read_state()
    state[name] = {"pid": proc.pid, "start_ticks": ticks, "started_at": now}
    write_state(state)

    meta = runtime_meta.setdefault(name, {})
    meta["desired_running"] = True
    meta["started_monotonic"] = time.monotonic()
    meta["last_error"] = None
    if reset_restarts:
        meta["restart_count"] = 0
    return {"ok": True, "pid": proc.pid}


def stop_service_impl(name: str, mark_stopped: bool = True) -> dict[str, Any]:
    if mark_stopped:
        meta = runtime_meta.setdefault(name, {})
        meta["desired_running"] = False

    proc = get_process(name)
    if not proc:
        children.pop(name, None)
        state = read_state()
        if name in state:
            state.pop(name, None)
            write_state(state)
        return {"ok": True, "message": "Not running"}

    try:
        if process_matches(proc.pid, proc.start_ticks):
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if process_matches(proc.pid, proc.start_ticks):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
    except ProcessLookupError:
        pass
    finally:
        # Ensure local Popen zombies are reaped if still attached.
        if isinstance(proc, subprocess.Popen):
            try:
                proc.poll()
            except Exception:
                pass

    children.pop(name, None)
    state = read_state()
    state.pop(name, None)
    write_state(state)
    return {"ok": True, "message": "Stopped"}


def _auto_restart_loop() -> None:
    while not _stop_monitor.wait(_MONITOR_INTERVAL):
        try:
            specs = load_services()
        except Exception:
            continue
        for spec in specs:
            name = spec["name"]
            if not spec.get("auto_restart"):
                continue
            meta = runtime_meta.get(name)
            if not meta or not meta.get("desired_running"):
                continue
            if get_process(name) is not None:
                if time.monotonic() - meta.get("started_monotonic", 0.0) >= _STABLE_SECONDS:
                    meta["restart_count"] = 0
                continue
            restarts = int(meta.get("restart_count", 0))
            if restarts >= _MAX_AUTO_RESTARTS:
                meta["desired_running"] = False
                meta["last_error"] = f"Stopped auto-restart after {_MAX_AUTO_RESTARTS} crashes"
                continue
            meta["restart_count"] = restarts + 1
            try:
                with get_log_path(spec).open("ab") as log:
                    log.write(
                        f"\n[dashboard] Auto-restarting {name} (attempt {restarts + 1}/{_MAX_AUTO_RESTARTS})\n".encode()
                    )
                start_service_impl(spec, reset_restarts=False)
            except HTTPException as exc:
                meta["last_error"] = str(exc.detail)
                meta["desired_running"] = False


@asynccontextmanager
async def lifespan(_: FastAPI):
    _stop_monitor.clear()
    thread = threading.Thread(target=_auto_restart_loop, daemon=True, name="mmrc-monitor")
    thread.start()
    try:
        yield
    finally:
        _stop_monitor.set()
        thread.join(timeout=1.0)


app = FastAPI(title="My Mobile Render Cloud", version="0.3.0", lifespan=lifespan)


def serialize_service(spec: dict[str, Any]) -> dict[str, Any]:
    name = spec["name"]
    proc = get_process(name)
    state = read_state().get(name) or {}
    meta = runtime_meta.get(name) or {}
    cwd_path = None
    has_git = False
    cwd_exists = False
    try:
        cwd_path = resolve_inside_root(spec["cwd"], "Working directory")
        cwd_exists = cwd_path.is_dir()
        has_git = cwd_exists and (cwd_path / ".git").exists()
    except HTTPException:
        pass
    has_env_file = False
    if spec.get("env_file"):
        try:
            has_env_file = resolve_inside_root(spec["env_file"], "Env file").is_file()
        except HTTPException:
            pass
    port = spec.get("port")
    return {
        "name": name,
        "label": spec["label"],
        "command": spec["command"],
        "cwd": spec["cwd"],
        "cwd_exists": cwd_exists,
        "log_file": spec["log_file"],
        "port": port,
        "url": f"http://127.0.0.1:{port}" if port else None,
        "env_file": spec.get("env_file"),
        "has_env_file": has_env_file,
        "build_command": spec.get("build_command"),
        "auto_restart": bool(spec.get("auto_restart", False)),
        "has_git": has_git,
        "running": proc is not None,
        "pid": proc.pid if proc else None,
        "started_at": state.get("started_at") if proc else None,
        "restart_count": int(meta.get("restart_count", 0)),
        "last_error": meta.get("last_error"),
    }


@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    return (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")


@app.get("/manifest.json")
def manifest():
    return FileResponse(STATIC / "manifest.json", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    return FileResponse(STATIC / "sw.js", media_type="application/javascript")


@app.get("/icon.svg")
def app_icon():
    return FileResponse(STATIC / "icon.svg", media_type="image/svg+xml")


@app.get("/api/health")
def health() -> dict[str, Any]:
    meminfo: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            key, value = line.split(":", 1)
            meminfo[key] = int(value.strip().split()[0]) * 1024
        total = meminfo.get("MemTotal", 0)
        available = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
        used = max(0, total - available)
        mem = {"total": total, "used": used, "percent": (used / total * 100) if total else 0}
    except (OSError, ValueError):
        mem = {"total": 0, "used": 0, "percent": 0}
    try:
        uptime = float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        uptime = 0
    disk = shutil.disk_usage(str(Path.home()))
    try:
        services = load_services()
        running_count = sum(1 for spec in services if get_process(spec["name"]) is not None)
        total_services = len(services)
    except HTTPException:
        running_count, total_services = 0, 0
    return {
        "status": "online",
        "version": app.version,
        "uptime_seconds": int(uptime),
        "memory": mem,
        "disk": {
            "total": disk.total,
            "used": disk.used,
            "percent": (disk.used / disk.total * 100) if disk.total else 0,
        },
        "services": {"running": running_count, "total": total_services},
    }


@app.get("/api/system/info")
def system_info() -> dict[str, Any]:
    prefix = os.environ.get("PREFIX", "")
    is_termux = "com.termux" in prefix or Path("/data/data/com.termux").exists()
    return {
        "is_termux": is_termux,
        "python": sys.version.split()[0],
        "has_wake_lock": shutil.which("termux-wake-lock") is not None,
        "has_open_url": shutil.which("termux-open-url") is not None,
        "has_shortcuts_dir": (Path.home() / ".shortcuts").is_dir(),
        "public_dir": "public",
        "apps_dir": "apps",
        "bind": "http://127.0.0.1:8765",
    }


@app.get("/api/services")
def list_services() -> list[dict[str, Any]]:
    return [serialize_service(spec) for spec in load_services()]


@app.post("/api/services", status_code=201)
def create_service(payload: ServiceCreate) -> dict[str, Any]:
    items = load_services()
    if any(item["name"] == payload.name for item in items):
        raise HTTPException(409, f"Service '{payload.name}' already exists")

    log_file = payload.log_file or f"logs/{payload.name}.log"
    spec = ServiceSpec(
        name=payload.name,
        label=payload.label,
        command=payload.command,
        cwd=payload.cwd,
        log_file=log_file,
        port=payload.port,
        env_file=payload.env_file or None,
        build_command=payload.build_command or None,
        auto_restart=payload.auto_restart,
    ).model_dump()

    cwd = resolve_inside_root(spec["cwd"], "Working directory")
    resolve_inside_root(spec["log_file"], "Log file")
    if spec["env_file"]:
        resolve_inside_root(spec["env_file"], "Env file")
    if not all(isinstance(x, str) and x.strip() for x in spec["command"]):
        raise HTTPException(400, "Invalid command: provide non-empty string arguments")
    if payload.create_cwd and not cwd.exists():
        cwd.mkdir(parents=True, exist_ok=True)
    elif not cwd.is_dir():
        raise HTTPException(400, f"Working directory does not exist: {spec['cwd']}")

    items.append(spec)
    save_services(items)
    return serialize_service(spec)


@app.put("/api/services/{name}")
def update_service(name: str, payload: ServiceUpdate) -> dict[str, Any]:
    items = load_services()
    for idx, item in enumerate(items):
        if item["name"] != name:
            continue
        merged = dict(item)
        updates = payload.model_dump(exclude_unset=True)
        merged.update(updates)
        spec = ServiceSpec.model_validate(merged).model_dump()
        resolve_inside_root(spec["cwd"], "Working directory")
        resolve_inside_root(spec["log_file"], "Log file")
        if spec["env_file"]:
            resolve_inside_root(spec["env_file"], "Env file")
        if not all(isinstance(x, str) and x.strip() for x in spec["command"]):
            raise HTTPException(400, "Invalid command: provide non-empty string arguments")
        items[idx] = spec
        save_services(items)
        return serialize_service(spec)
    raise HTTPException(404, "Service is not configured")


@app.delete("/api/services/{name}")
def delete_service(name: str) -> dict[str, Any]:
    items = load_services()
    remaining = [item for item in items if item["name"] != name]
    if len(remaining) == len(items):
        raise HTTPException(404, "Service is not configured")
    stop_service_impl(name)
    save_services(remaining)
    runtime_meta.pop(name, None)
    return {"ok": True, "deleted": name}


@app.post("/api/services/{name}/start")
def start_service(name: str) -> dict[str, Any]:
    return start_service_impl(get_spec(name))


@app.post("/api/services/{name}/stop")
def stop_service(name: str) -> dict[str, Any]:
    get_spec(name)
    return stop_service_impl(name)


@app.post("/api/services/{name}/restart")
def restart_service(name: str) -> dict[str, Any]:
    spec = get_spec(name)
    stop_service_impl(name)
    return start_service_impl(spec)


@app.post("/api/services/{name}/deploy")
def deploy_service(name: str, payload: DeployRequest | None = None) -> dict[str, Any]:
    spec = get_spec(name)
    cwd = resolve_inside_root(spec["cwd"], "Working directory")
    if not cwd.is_dir():
        raise HTTPException(400, f"Working directory does not exist inside project: {spec['cwd']}")

    was_running = get_process(name) is not None
    log_path = get_log_path(spec)
    steps: list[dict[str, Any]] = []

    def run_step(label: str, cmd: list[str]) -> None:
        with log_path.open("ab") as log:
            log.write(f"\n[deploy] $ {' '.join(cmd)}\n".encode("utf-8"))
            try:
                res = subprocess.run(
                    cmd,
                    cwd=str(cwd),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=300,
                )
            except (FileNotFoundError, PermissionError, OSError, subprocess.TimeoutExpired) as exc:
                log.write(f"[deploy] error: {exc}\n".encode("utf-8"))
                raise HTTPException(400, f"Deploy step '{label}' failed: {exc}") from exc
        steps.append({"step": label, "exit_code": res.returncode})
        if res.returncode != 0:
            raise HTTPException(
                500, f"Deploy step '{label}' exited with code {res.returncode}. Check service logs."
            )

    if (cwd / ".git").exists():
        run_step("git pull", ["git", "pull", "--ff-only"])
    build_cmd = spec.get("build_command")
    if build_cmd:
        if not all(isinstance(x, str) and x.strip() for x in build_cmd):
            raise HTTPException(400, "Invalid build_command")
        run_step("build", build_cmd)

    if not steps:
        with log_path.open("ab") as log:
            log.write(b"\n[deploy] No git repo or build_command configured; skipping build.\n")

    should_start = payload.start_after if payload and payload.start_after is not None else was_running
    start_result = None
    if should_start:
        stop_service_impl(name)
        start_result = start_service_impl(spec)

    return {
        "ok": True,
        "steps": steps,
        "restarted": bool(should_start),
        "pid": start_result.get("pid") if start_result else None,
    }


@app.get("/api/services/{name}/logs")
def service_logs(name: str, lines: int = 100) -> dict[str, Any]:
    return {"lines": tail_log_lines(get_spec(name), lines=lines)}


@app.post("/api/services/{name}/logs/clear")
def clear_service_logs(name: str) -> dict[str, Any]:
    path = get_log_path(get_spec(name))
    if path.exists():
        path.write_text("", encoding="utf-8")
    return {"ok": True}