from __future__ import annotations
import json, os, signal, subprocess, time
from pathlib import Path
from typing import Any
import shutil
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "services.json"
LOGS = ROOT / "logs"
STATE = LOGS / "service-pids.json"
LOGS.mkdir(exist_ok=True)
CONFIG.parent.mkdir(exist_ok=True)
app = FastAPI(title="My Mobile Render Cloud", version="0.2.0")
children: dict[str, subprocess.Popen] = {}

class ServiceSpec(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    label: str
    command: list[str] = Field(min_length=1)
    cwd: str
    log_file: str

class ProcessHandle:
    def __init__(self, pid: int, start_ticks: int):
        self.pid, self.start_ticks = pid, start_ticks
    def poll(self):
        return None if process_matches(self.pid, self.start_ticks) else 0
    def wait(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired("service", timeout)
            time.sleep(0.1)
        return 0

def read_state():
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}

def write_state(data):
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(temp, STATE)

def proc_start_ticks(pid):
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
        tail = raw[raw.rfind(")") + 2:].split()
        return int(tail[19])
    except (OSError, ValueError, IndexError):
        return None

def process_matches(pid, ticks):
    current = proc_start_ticks(pid)
    return current is not None and current == ticks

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
    except Exception as exc:
        raise HTTPException(500, f"Invalid services.json: {exc}") from exc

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

def get_log_path(spec):
    path = (ROOT / spec["log_file"]).resolve()
    if ROOT not in path.parents:
        raise HTTPException(400, "Log file must be inside the project directory")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path

@app.get("/", response_class=HTMLResponse)
def dashboard():
    return (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")

@app.get("/api/health")
def health():
    meminfo = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, value = line.split(":", 1)
            meminfo[key] = int(value.strip().split()[0]) * 1024
        total = meminfo.get("MemTotal", 0)
        available = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
        used = max(0, total - available)
        mem = {"total": total, "used": used, "percent": (used / total * 100) if total else 0}
    except (OSError, ValueError):
        mem = {"total": 0, "used": 0, "percent": 0}
    try:
        uptime = float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        uptime = 0
    disk = shutil.disk_usage(str(Path.home()))
    return {"status":"online","uptime_seconds":int(uptime),"memory":mem,
            "disk":{"total":disk.total,"used":disk.used,"percent":disk.used / disk.total * 100 if disk.total else 0}}

@app.get("/api/services")
def list_services():
    out=[]
    for spec in load_services():
        proc=get_process(spec["name"])
        out.append({"name":spec["name"],"label":spec["label"],"running":proc is not None,
                    "pid":proc.pid if proc else None})
    return out

@app.post("/api/services/{name}/start")
def start_service(name: str):
    spec=get_spec(name)
    if get_process(name):
        return {"ok":True,"message":"Already running"}
    configured_cwd = Path(spec["cwd"]).expanduser()
    cwd = (ROOT / configured_cwd).resolve() if not configured_cwd.is_absolute() else configured_cwd.resolve()
    if ROOT not in cwd.parents or not cwd.is_dir():
        raise HTTPException(400,"Working directory must be an existing directory inside the project")
    if not spec["command"] or not all(isinstance(x,str) for x in spec["command"]):
        raise HTTPException(400,"Invalid command")
    log=get_log_path(spec).open("ab")
    try:
        proc=subprocess.Popen(spec["command"],cwd=str(cwd),stdin=subprocess.DEVNULL,
            stdout=log,stderr=subprocess.STDOUT,start_new_session=True,close_fds=True)
    except Exception:
        log.close()
        raise
    log.close()
    ticks=proc_start_ticks(proc.pid)
    if ticks is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        raise HTTPException(500,"Could not verify the new service process")
    proc.start_ticks=ticks
    children[name]=proc
    state=read_state()
    state[name]={"pid":proc.pid,"start_ticks":ticks,"started_at":int(time.time())}
    write_state(state)
    return {"ok":True,"pid":proc.pid}

@app.post("/api/services/{name}/stop")
def stop_service(name: str):
    proc=get_process(name)
    if not proc:
        return {"ok":True,"message":"Not running"}
    try:
        if not process_matches(proc.pid, proc.start_ticks):
            raise ProcessLookupError
        os.killpg(proc.pid,signal.SIGTERM)
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if process_matches(proc.pid, proc.start_ticks):
            os.killpg(proc.pid,signal.SIGKILL)
        proc.wait(timeout=2)
    except ProcessLookupError:
        pass
    children.pop(name,None)
    state=read_state()
    state.pop(name,None)
    write_state(state)
    return {"ok":True,"message":"Stopped"}

@app.get("/api/services/{name}/logs")
def service_logs(name: str, lines: int=100):
    path=get_log_path(get_spec(name))
    if not path.exists():
        return {"lines":[]}
    content=path.read_text(encoding="utf-8",errors="replace").splitlines()
    return {"lines":content[-max(1,min(lines,500)):]}