#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
pkg update -y
pkg install python python-pip -y
# Do not upgrade pip with pip: Termux manages it through its package manager.
python -m pip install -r requirements.txt
mkdir -p logs config
if [ ! -f config/services.json ]; then
  cp config/services.example.json config/services.json
  echo "Created config/services.json. Review its sample service before starting."
fi
echo "Install complete. Run: bash scripts/start.sh"
