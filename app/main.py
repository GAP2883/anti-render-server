from __future__ import annotations
import json, os, signal, subprocess, time
from pathlib import Path
from typing import Any
import psutil
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "services.json"
LOGS = ROOT / "logs"
LOGS.mkdir(exist_ok=True)
CONFIG.parent.mkdir(exist_ok=True)
app = FastAPI(title="My Mobile Render Cloud", version="0.1.0")
children: dict[str, subprocess.Popen] = {}

class ServiceSpec(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    label: str
    command: list[str] = Field(min_length=1)
    cwd: str
    log_file: str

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
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage(str(Path.home()))
    return {"status":"online","uptime_seconds":int(time.time()-psutil.boot_time()),
            "memory":{"total":mem.total,"used":mem.used,"percent":mem.percent},
            "disk":{"total":disk.total,"used":disk.used,"percent":disk.percent}}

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
    cwd=Path(spec["cwd"]).expanduser().resolve()
    if not cwd.is_dir():
        raise HTTPException(400,"Configured working directory does not exist")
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
    children[name]=proc
    return {"ok":True,"pid":proc.pid}

@app.post("/api/services/{name}/stop")
def stop_service(name: str):
    proc=get_process(name)
    if not proc:
        return {"ok":True,"message":"Not running"}
    try:
        os.killpg(proc.pid,signal.SIGTERM)
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid,signal.SIGKILL)
        proc.wait(timeout=2)
    except ProcessLookupError:
        pass
    children.pop(name,None)
    return {"ok":True,"message":"Stopped"}

@app.get("/api/services/{name}/logs")
def service_logs(name: str, lines: int=100):
    path=get_log_path(get_spec(name))
    if not path.exists():
        return {"lines":[]}
    content=path.read_text(encoding="utf-8",errors="replace").splitlines()
    return {"lines":content[-max(1,min(lines,500)):]}
