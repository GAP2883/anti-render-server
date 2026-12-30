# Anti Render Server (`my-mobile-render-cloud`)

A local-first, Render-inspired hosting dashboard for Android using Termux. Turn your phone into a clean, one-click control panel for your local Python, Node.js, and static web apps.

> Octop and Termux Bridge are treated as existing external services. This project does not modify their files or settings.

## What's included (v0.3.0)
- **Mobile-first PWA dashboard** — installable to your Android home screen (*Add to Home screen*)
- **One-click launcher scripts** — `Termux:Widget` home-screen shortcuts (`Start-Render-Cloud.sh` / `Stop-Render-Cloud.sh`) with automatic `termux-wake-lock` and browser launch
- **Full service lifecycle** — Start, Stop, **Restart**, **Deploy** (`git pull --ff-only` + optional `build_command`), and **Open ↗** port links
- **Add / Delete services from the UI** — includes quick presets for Python Static, FastAPI, and Node.js
- **Per-app `.env` support** — secrets are loaded into the process only and never returned by the API
- **Crash recovery** — optional `auto_restart` (capped at 3 attempts) and zombie-safe PID tracking across dashboard restarts
- **Live logs** — selectable line count, auto-refresh toggle, and Clear Logs
- **Loopback-only by default** — binds strictly to `127.0.0.1:8765` with strict path confinement inside the project folder

## Install in Termux
```bash
pkg update
pkg install python git -y
git clone https://github.com/GAP2883/anti-render-server.git
cd anti-render-server
bash scripts/install-termux.sh
```

The installer creates `logs/`, `config/`, `public/`, and `apps/`, installs `requirements.txt`, and initializes `config/services.json` from `config/services.example.json` if missing.

## Start the dashboard
```bash
# Foreground
bash scripts/start.sh

# Background + open in your Android browser
bash scripts/start.sh --bg --open

# Stop background dashboard + release wake-lock
bash scripts/stop.sh
```

Open **http://127.0.0.1:8765** on your phone.

## Run as a 1-click app on your phone
You have two options (they work great together):

1. **One-tap launcher with Termux:Widget**
   - Install **Termux:Widget** from F-Droid.
   - Run:
     ```bash
     bash scripts/setup-shortcuts.sh
     ```
   - Add the **Termux:Widget** shortcut to your Android home screen.
   - Tap **`Start-Render-Cloud.sh`** to start the dashboard in the background, enable wake-lock, and open it in one tap. Tap **`Stop-Render-Cloud.sh`** when done.
2. **Installable Dashboard App (PWA)**
   - With the dashboard open in Chrome on Android, tap menu (**⋮**) → **Add to Home screen** / **Install app**.
   - It opens full-screen as a standalone **RenderCloud** app.

## Service configuration
Use **+ Add Service** in the dashboard, or edit `config/services.json`:
```json
{
  "services": [
    {
      "name": "sample-web",
      "label": "Sample Python web server",
      "command": ["python", "-m", "http.server", "9000", "--bind", "127.0.0.1"],
      "cwd": "public",
      "log_file": "logs/sample-web.log",
      "port": 9000,
      "env_file": "apps/sample-web/.env",
      "build_command": ["python", "-m", "pip", "install", "-r", "requirements.txt"],
      "auto_restart": false
    }
  ]
}
```
Only `name`, `label`, `command`, `cwd`, and `log_file` are required. Put secrets in a gitignored `.env` file, never in `services.json`.

## ChatGPT Termux Bridge preset (`apps/chatgpt-bridge/`)
This repo includes a standalone phone-side [`agent.py`](apps/chatgpt-bridge/agent.py) and [`bridge_supervisor.py`](apps/chatgpt-bridge/bridge_supervisor.py) built for Anti Render Server (your existing Render relay setup stays untouched):
```bash
cp apps/chatgpt-bridge/.env.example apps/chatgpt-bridge/.env
nano apps/chatgpt-bridge/.env   # set BRIDGE_URL and DEVICE_TOKEN
python -m pip install -r apps/chatgpt-bridge/requirements.txt
```
Then open the dashboard → **+ Add Service** → tap **`Bridge Supervisor`** → **Save Service** → **Start**.

### Optional: run `server.py` locally (`apps/chatgpt-bridge-server/`)
To run the bridge relay server itself inside Anti Render Server (paired with an optional Cloudflare HTTPS Tunnel for ChatGPT access), see [`apps/chatgpt-bridge-server/README.md`](apps/chatgpt-bridge-server/README.md) and use the **`Bridge Server`** preset in **+ Add Service**.

## Android reliability tips
- Disable battery optimization for **Termux** and **Termux:Widget** in Android settings.
- `scripts/start.sh` runs `termux-wake-lock` automatically when available.
- Keep the dashboard on `127.0.0.1`; do not expose it publicly without authentication, HTTPS, and reviewed access controls (for private remote access, prefer Tailscale).

## Run tests
```bash
python -m unittest discover -s tests -v
```

## Roadmap
1. Local host dashboard and service lifecycle *(done)*
2. Persistent process tracking, zombie-safe stop, and live logs *(done)*
3. PWA dashboard & one-click Termux:Widget launcher *(done)*
4. GitHub-based app clone/import directly from the UI
5. Authenticated remote access (Tailscale / Cloudflare Tunnel guide)
6. Octop and Termux Bridge integration after verifying their live interfaces

License: MIT
