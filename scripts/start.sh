#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

HOST="127.0.0.1"
PORT="${MMRC_PORT:-8765}"
URL="http://${HOST}:${PORT}"
PID_FILE="logs/dashboard.pid"
LOG_FILE="logs/dashboard.log"
BG_MODE=false
OPEN_BROWSER=false

for arg in "$@"; do
  case "$arg" in
    --bg) BG_MODE=true ;;
    --open) OPEN_BROWSER=true ;;
    -h|--help)
      echo "Usage: bash scripts/start.sh [--bg] [--open]"
      exit 0
      ;;
  esac
done

PY_BIN="python"
if ! command -v "$PY_BIN" >/dev/null 2>&1; then
  PY_BIN="python3"
fi

mkdir -p logs config public apps

is_running() {
  if [ -f "$PID_FILE" ]; then
    local pid
    pid=$(cat "$PID_FILE" 2>/dev/null || true)
    if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
      return 0
    fi
    rm -f "$PID_FILE"
  fi
  return 1
}

open_url() {
  if command -v termux-open-url >/dev/null 2>&1; then
    termux-open-url "$URL"
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$URL" >/dev/null 2>&1 || true
  fi
}

wait_ready() {
  for _ in $(seq 1 30); do
    if "$PY_BIN" -c "import urllib.request; urllib.request.urlopen('${URL}/api/health', timeout=1).read()" >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.25
  done
  return 1
}

if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock || true
fi

if is_running; then
  echo "Dashboard is already running at $URL (PID $(cat "$PID_FILE"))."
  if [ "$OPEN_BROWSER" = true ]; then
    open_url
  fi
  exit 0
fi

if [ "$BG_MODE" = true ]; then
  nohup "$PY_BIN" -m uvicorn app.main:app --host "$HOST" --port "$PORT" >>"$LOG_FILE" 2>&1 &
  echo $! >"$PID_FILE"
  if wait_ready; then
    echo "Dashboard started at $URL (PID $(cat "$PID_FILE"))."
  else
    echo "Dashboard launched (PID $(cat "$PID_FILE")). Check $LOG_FILE if it does not open."
  fi
  if [ "$OPEN_BROWSER" = true ]; then
    open_url
  fi
else
  echo "Starting My Mobile Render Cloud at $URL"
  if [ "$OPEN_BROWSER" = true ]; then
    (wait_ready && open_url) &
  fi
  exec "$PY_BIN" -m uvicorn app.main:app --host "$HOST" --port "$PORT"
fi
