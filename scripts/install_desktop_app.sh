#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${HOME}/.local/share/applications"
ICON_DIR="${HOME}/.local/share/icons/hicolor/scalable/apps"
mkdir -p "${APP_DIR}" "${ICON_DIR}"

cat > "${ICON_DIR}/butler-ai.svg" <<'EOF'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect width="64" height="64" rx="14" fill="#111318"/>
  <circle cx="32" cy="32" r="18" fill="#2563eb"/>
  <circle cx="32" cy="32" r="7" fill="#ffffff"/>
</svg>
EOF

cat > "${APP_DIR}/butler.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Butler AI
Comment=Live voice and screen desktop assistant
Path=/home/aryan/.gemini/antigravity/scratch/butler
Exec=/home/aryan/.gemini/antigravity/scratch/butler/.venv/bin/butler-app
Icon=butler-ai
Terminal=false
Categories=Utility;
StartupNotify=true
EOF

chmod +x "${APP_DIR}/butler.desktop"
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${APP_DIR}" || true
fi

echo "Desktop app installed! Search 'Butler AI' in your app launcher or pin it to your dock."
