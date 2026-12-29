# ChatGPT Termux Bridge (Anti Render Server edition)

This folder runs the **phone-side** ChatGPT Termux Bridge (`bridge_supervisor.py` + `agent.py`) directly inside **Anti Render Server** while keeping your HTTPS relay (`server.py`) on Render so ChatGPT can always reach it.

## Quick setup (Termux)
1. Copy `.env.example` to `.env` inside `apps/chatgpt-bridge/` and set your real `BRIDGE_URL` and `DEVICE_TOKEN`:
   ```bash
   cp apps/chatgpt-bridge/.env.example apps/chatgpt-bridge/.env
   nano apps/chatgpt-bridge/.env
   ```
2. Install dependencies:
   ```bash
   python -m pip install -r apps/chatgpt-bridge/requirements.txt
   ```
3. Open **Anti Render Server** (`http://127.0.0.1:8765`) → **+ Add Service** → tap the **`Bridge Supervisor`** preset → **Save Service** → **Start**.

## What's improved for Anti Render Server
- Auto-discovers `config/services.json` from `ANTI_RENDER_HOME`, parent repo folder (`~/anti-render-server`), or legacy `~/my-mobile-render-cloud`.
- Supports loopback-only `ANTI_RENDER_URL` (default `http://127.0.0.1:8765`).
- Supports `mobile_render_health`, `mobile_render_services`, `mobile_render_system_info`, `mobile_render_diagnostics`, `mobile_render_start:<name>`, `mobile_render_stop:<name>`, `mobile_render_restart:<name>`, `mobile_render_deploy:<name>`, `mobile_render_logs:<name>`, and `mobile_render_logs_clear:<name>`.
- Includes clean `SIGTERM` handling in `bridge_supervisor.py` so clicking **Stop** in the dashboard cleanly stops both supervisor and `agent.py`.
- Loads `apps/chatgpt-bridge/.env` automatically even when launched outside the dashboard.
- Strictly allowlisted actions only — never exposes arbitrary shell execution.
