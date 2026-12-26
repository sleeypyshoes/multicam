#!/usr/bin/env bash
# Install the multicam viewer on Raspberry Pi OS (Bookworm or later, 64-bit) and
# make it start full screen at boot.
#   cd multicam-viewer && ./scripts/install-pi.sh
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME="${SUDO_USER:-$USER}"

echo "==> Installing system packages"
sudo apt-get update
sudo apt-get install -y python3-venv python3-pip chromium-browser unclutter cmake g++ || \
sudo apt-get install -y python3-venv python3-pip chromium unclutter cmake g++

echo "==> Creating Python environment"
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -e "$APP_DIR[lights]"

mkdir -p "$HOME/.config/multicam"
CONFIG="$HOME/.config/multicam/config.json"

echo "==> Installing service (backend)"
sudo tee /etc/systemd/system/multicam.service >/dev/null <<UNIT
[Unit]
Description=Multicam viewer backend
After=network-online.target
Wants=network-online.target

[Service]
User=$USER_NAME
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/python -m multicam --config $CONFIG --host 127.0.0.1 --port 8080
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now multicam.service

echo "==> Setting up full-screen kiosk at login"
mkdir -p "$HOME/.config/autostart"
cat > "$HOME/.config/autostart/multicam-kiosk.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Multicam kiosk
Exec=$APP_DIR/scripts/kiosk.sh
X-GNOME-Autostart-enabled=true
DESK
chmod +x "$APP_DIR/scripts/kiosk.sh"

echo
echo "Done. Reboot, or run $APP_DIR/scripts/kiosk.sh now."
echo "For the A7 IV, also build the Sony SDK helper: see docs/sony-sdk.md"
