#!/usr/bin/env python3
"""Update ALLOWED_HOSTS, BRIDGE_URL, and restart bridge services in one step."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

HOSTNAME_RE = re.compile(r"^[A-Za-z0-9.-]+$")
ROOT = Path(__file__).resolve().parents[2]
SERVER_ENV = ROOT / "apps" / "chatgpt-bridge-server" / ".env"
AGENT_ENV = ROOT / "apps" / "chatgpt-bridge" / ".env"
DASHBOARD_URL = "http://127.0.0.1:8765"


def normalize_hostname(raw: str) -> str:
    value = raw.strip()
    if value.startswith("https://"):
        value = value[8:]
    elif value.startswith("http://"):
        value = value[7:]
    value = value.split("/", 1)[0].strip()
    if not value or not HOSTNAME_RE.fullmatch(value):
        raise ValueError(f"Invalid hostname: {raw!r}")
    return value


def set_env_key(env_path: Path, key: str, value: str) -> None:
    if not env_path.is_file():
        raise FileNotFoundError(f"Missing env file: {env_path}")
    lines = env_path.read_text(encoding="utf-8", errors="replace").splitlines()
    out: list[str] = []
    found = False
    for line in lines:
        if line.startswith(f"{key}="):
            out.append(f"{key}={value}")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"{key}={value}")
    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")


def get_env_key(env_path: Path, key: str) -> str:
    if not env_path.is_file():
        return ""
    for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def restart_service(name: str) -> str:
    req = Request(
        f"{DASHBOARD_URL}/api/services/{name}/restart",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read(4096).decode("utf-8", errors="replace"))
            return f"restarted (pid {data.get('pid', '?')})"
    except URLError as exc:
        return f"could not restart via dashboard ({exc})"
    except Exception as exc:
        return f"restart failed ({exc})"


def apply_hostname(raw_host: str, server_env: Path = SERVER_ENV, agent_env: Path = AGENT_ENV, restart: bool = True) -> str:
    host = normalize_hostname(raw_host)
    set_env_key(server_env, "ALLOWED_HOSTS", host)
    set_env_key(agent_env, "BRIDGE_URL", f"https://{host}")

    print(f"Updated ALLOWED_HOSTS={host}")
    print(f"Updated BRIDGE_URL=https://{host}")
    if restart:
        print(f"bridge-server: {restart_service('bridge-server')}")
        print(f"bridge-supervisor: {restart_service('bridge-supervisor')}")

    secret = get_env_key(server_env, "MCP_PATH_SECRET")
    if secret:
        print("")
        print("ChatGPT MCP connector URL (keep private):")
        print(f"  https://{host}/{secret}/mcp")
    return host


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python apps/chatgpt-bridge-server/sync-tunnel.py <hostname-or-url>", file=sys.stderr)
        return 1
    apply_hostname(sys.argv[1])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
