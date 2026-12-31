#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PORT="${BRIDGE_SERVER_PORT:-8000}"
TARGET="http://127.0.0.1:${PORT}"

PY_BIN="python"
if ! command -v "$PY_BIN" >/dev/null 2>&1; then
  PY_BIN="python3"
fi

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "cloudflared is not installed."
  echo "Install it on Termux with:"
  echo "  pkg install cloudflared -y"
  exit 1
fi

echo "Starting Cloudflare HTTPS tunnel to ${TARGET} ..."
echo "As soon as the URL appears, ALLOWED_HOSTS + BRIDGE_URL will update and both services will restart automatically."
echo ""

UPDATED=false
cloudflared tunnel --url "$TARGET" 2>&1 | while IFS= read -r line; do
  echo "$line"
  if [ "$UPDATED" = false ]; then
    if [[ "$line" =~ (https://[a-zA-Z0-9-]+\.trycloudflare\.com) ]]; then
      TUNNEL_URL="${BASH_REMATCH[1]}"
      echo ""
      echo "=== Auto-syncing tunnel URL across Anti Render Server ==="
      "$PY_BIN" "${SCRIPT_DIR}/sync-tunnel.py" "$TUNNEL_URL" || true
      echo "========================================================="
      echo ""
      UPDATED=true
    fi
  fi
done
