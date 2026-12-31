# ChatGPT Bridge Server (Anti Render Server edition)

This folder lets you run the **relay server** (`server.py`) of `chatgpt-termux-bridge` right inside **Anti Render Server** on Android/Termux — without modifying your existing `GAP2883/chatgpt-termux-bridge` repo or Render deployment.

## Setup (Termux)
1. Copy `.env.example` to `.env` and fill in your secrets:
   ```bash
   cp apps/chatgpt-bridge-server/.env.example apps/chatgpt-bridge-server/.env
   nano apps/chatgpt-bridge-server/.env
   ```
   *(Make sure `DEVICE_TOKEN` matches `apps/chatgpt-bridge/.env`.)*
2. Install Termux-compatible dependencies (no `uvicorn[standard]` extras):
   ```bash
   python -m pip install -r apps/chatgpt-bridge-server/requirements.txt
   ```
3. In **Anti Render Server** (`http://127.0.0.1:8765`), tap **+ Add Service** → **`Bridge Server`** → **Save Service** → **Start**.
4. Verify locally:
   - Dashboard: `http://127.0.0.1:8000/dashboard`
   - Health: `http://127.0.0.1:8000/health`

## Expose to ChatGPT over HTTPS (Cloudflare Tunnel)
### Option A — Quick tunnel with automatic sync (free, no domain needed)
```bash
pkg install cloudflared -y
bash apps/chatgpt-bridge-server/start-tunnel.sh
```
This automatically detects the new `https://....trycloudflare.com` URL, updates `ALLOWED_HOSTS` and `BRIDGE_URL`, restarts both `bridge-server` and `bridge-supervisor`, and prints your ready-to-copy ChatGPT MCP URL. *(Or run `python apps/chatgpt-bridge-server/sync-tunnel.py <hostname>` anytime.)*

### Option B — Permanent URL that never changes (Named Cloudflare Tunnel)
If you own a domain on a free Cloudflare account, create a named tunnel once (`cloudflared tunnel login` → `cloudflared tunnel create anti-render` → `cloudflared tunnel route dns anti-render bridge.yourdomain.com`). Point `ALLOWED_HOSTS`, `BRIDGE_URL`, and ChatGPT to `bridge.yourdomain.com` once and they never change across restarts.

## Security & uptime notes
- `server.py` binds to `127.0.0.1:8000` only; external traffic comes through the tunnel you explicitly start.
- Never commit `.env`, `bridge.db`, or `media/`.
- Note: quick `trycloudflare.com` URLs change each time `cloudflared` restarts. For a permanent URL (and 24/7 queuing when your phone sleeps), use a named Cloudflare Tunnel or keep `server.py` on Render.
