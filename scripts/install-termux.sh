#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
pkg update -y
pkg install python -y
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
mkdir -p logs config
if [ ! -f config/services.json ]; then
  cp config/services.example.json config/services.json
  echo "Created config/services.json. Review its sample service before starting."
fi
echo "Install complete. Run: bash scripts/start.sh"
