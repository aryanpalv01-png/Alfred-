#!/usr/bin/env bash
set -euo pipefail

SERVICE_DIR="${HOME}/.config/systemd/user"
mkdir -p "${SERVICE_DIR}"

DISPLAY_VAL="${DISPLAY:-:0}"
XAUTH_VAL="${XAUTHORITY:-${HOME}/.Xauthority}"

cat > "${SERVICE_DIR}/butler.service" <<EOF
[Unit]
Description=Real-Time Streaming Desktop Butler
After=graphical-session.target pipewire.service pulseaudio.service

[Service]
Type=simple
WorkingDirectory=/home/aryan/.gemini/antigravity/scratch/butler
Environment=DISPLAY=${DISPLAY_VAL}
Environment=XAUTHORITY=${XAUTH_VAL}
ExecStart=/home/aryan/.gemini/antigravity/scratch/butler/.venv/bin/butler
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now butler.service
echo "Butler background service installed and started. Check logs with: journalctl --user -u butler -f"
