#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SHORTCUTS_DIR="${HOME}/.shortcuts"

mkdir -p "$SHORTCUTS_DIR"

cat >"${SHORTCUTS_DIR}/Start-Render-Cloud.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
bash "${PROJECT_DIR}/scripts/start.sh" --bg --open
EOF

cat >"${SHORTCUTS_DIR}/Stop-Render-Cloud.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
bash "${PROJECT_DIR}/scripts/stop.sh"
EOF

chmod +x "${SHORTCUTS_DIR}/Start-Render-Cloud.sh" "${SHORTCUTS_DIR}/Stop-Render-Cloud.sh"

echo "Created Termux:Widget shortcuts:"
echo "  - ${SHORTCUTS_DIR}/Start-Render-Cloud.sh"
echo "  - ${SHORTCUTS_DIR}/Stop-Render-Cloud.sh"
echo ""
echo "Install Termux:Widget from F-Droid, add its widget to your Android home screen,"
echo "and tap 'Start-Render-Cloud.sh' for one-click launch!"
