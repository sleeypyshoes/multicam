#!/usr/bin/env bash
# Turn a Raspberry Pi Zero (W or 2 W) into a camera relay box.
#   ./scripts/install-relay.sh camrelay1 "A7 III"
# Arguments: box hostname (default camrelay1), camera name shown on the monitor.
# Use Raspberry Pi OS Lite (Bookworm) and set up Wi-Fi in Raspberry Pi Imager.
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
BOX_NAME="${1:-camrelay1}"
CAM_NAME="${2:-$BOX_NAME}"
USER_NAME="${SUDO_USER:-$USER}"

echo "==> Installing system packages (this takes a while on a Pi Zero)"
sudo apt-get update
# aiohttp and Pillow come from apt so nothing has to compile on the Zero.
sudo apt-get install -y python3-venv python3-aiohttp python3-pil gphoto2 libgphoto2-dev pkg-config python3-dev

echo "==> Creating Python environment"
python3 -m venv --system-site-packages "$APP_DIR/.venv"
# gphoto2 has ready-made wheels for the Zero 2 W (64-bit OS); on the original
# Zero W it compiles from source, which can take 15-20 minutes.
"$APP_DIR/.venv/bin/pip" install --no-deps -e "$APP_DIR"
"$APP_DIR/.venv/bin/pip" install "gphoto2>=2.5"
# smbus2 reads a UPS HAT's power monitor (INA219) if one is fitted. The box works without it.
"$APP_DIR/.venv/bin/pip" install "smbus2>=0.4" || echo "smbus2 not installed: UPS HAT battery readings will use the built-in reader"

echo "==> Naming this box $BOX_NAME (reachable as $BOX_NAME.local)"
if [ "$(hostname)" != "$BOX_NAME" ]; then
  sudo hostnamectl set-hostname "$BOX_NAME"
  sudo sed -i "s/127.0.1.1.*/127.0.1.1\t$BOX_NAME/" /etc/hosts
fi

echo "==> Installing service"
sudo tee /etc/systemd/system/multicam-relay.service >/dev/null <<UNIT
[Unit]
Description=Multicam relay box
After=network-online.target
Wants=network-online.target

[Service]
User=$USER_NAME
SupplementaryGroups=plugdev
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/python -m multicam.relay --name "$CAM_NAME" --port 8080
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now multicam-relay.service

# Keep Wi-Fi awake: power saving on the Zero's Wi-Fi causes stutter and dropouts.
sudo tee /etc/NetworkManager/conf.d/multicam-wifi-powersave.conf >/dev/null <<'CONF'
[connection]
wifi.powersave = 2
CONF
sudo systemctl reload NetworkManager 2>/dev/null || true

echo
echo "Done. Plug in the camera (USB Connection: PC Remote) and open http://$BOX_NAME.local:8080/"
echo "On the monitor: Cameras > Add > Relay box > $BOX_NAME.local"
