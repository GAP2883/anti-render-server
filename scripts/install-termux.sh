#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if command -v pkg >/dev/null 2>&1; then
  pkg update -y
  pkg install python python-pip -y
fi

PY_BIN="python"
if ! command -v "$PY_BIN" >/dev/null 2>&1; then
  PY_BIN="python3"
fi

# Do not upgrade pip with pip: Termux manages it through its package manager.
"$PY_BIN" -m pip install -r requirements.txt

mkdir -p logs config public apps

if [ ! -f config/services.json ]; then
  cp config/services.example.json config/services.json
  echo "Created config/services.json from services.example.json."
fi

chmod +x scripts/*.sh

echo "Install complete!"
echo "  Start dashboard:      bash scripts/start.sh"
echo "  Start + open browser: bash scripts/start.sh --bg --open"
echo "  1-tap phone widget:   bash scripts/setup-shortcuts.sh"
