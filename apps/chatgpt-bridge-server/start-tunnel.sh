#!/usr/bin/env bash
set -euo pipefail

PORT="${BRIDGE_SERVER_PORT:-8000}"
TARGET="http://127.0.0.1:${PORT}"

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "cloudflared is not installed."
  echo "Install it on Termux with:"
  echo "  pkg install cloudflared -y"
  exit 1
fi

echo "Starting Cloudflare HTTPS tunnel to ${TARGET} ..."
echo "Copy the printed https://....trycloudflare.com hostname into:"
echo "  1. apps/chatgpt-bridge-server/.env  -> ALLOWED_HOSTS=<hostname>"
echo "  2. apps/chatgpt-bridge/.env         -> BRIDGE_URL=https://<hostname>"
echo "  3. ChatGPT MCP connector            -> https://<hostname>/<MCP_PATH_SECRET>/mcp"
echo ""
exec cloudflared tunnel --url "$TARGET"
