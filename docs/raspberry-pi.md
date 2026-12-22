# Raspberry Pi setup

Tested target: Raspberry Pi 5 (or CM5), Raspberry Pi OS Bookworm 64-bit with
desktop, official 7" touch display or any HDMI/DSI touch panel.

1. Flash Raspberry Pi OS (64-bit, with desktop) and boot it.
2. Copy this folder onto the Pi (or `git clone` it).
3. Run `./scripts/install-pi.sh`. This:
   - installs Python, Chromium and build tools
   - installs the app into `.venv`
   - creates a `multicam` systemd service on `127.0.0.1:8080`
   - opens Chromium full screen at login (`scripts/kiosk.sh`)
4. Reboot. The viewer opens full screen. Tap **Cameras** to add your cameras.

Settings are saved in `~/.config/multicam/config.json`.

### Updates in folders of their own

`scripts/install-linux.py` installs each release in `~/multicam/releases/<version>` and keeps the one before, so going back is one command. See
"Updating multicam on a Pi" in [prompter.md](prompter.md). It needs Python 3.11 or later.

A Pi where multicam was installed with pip in `~/multicam-venv` moves over once, with a release newer than the one it runs:

```bash
python3 install-linux.py migrate multicam-viewer-vX.zip
```

That changes nothing that runs. It keeps the old venv as the version to go back to, writes the new service file to `~/multicam/multicam.service`
(only the program it starts differs), and prints the commands that put it in place:

```bash
sudo cp /etc/systemd/system/multicam.service /etc/systemd/system/multicam.service.before-releases
sudo install -m 644 ~/multicam/multicam.service /etc/systemd/system/multicam.service
sudo systemctl daemon-reload
sudo systemctl restart multicam
```

Useful commands:

```bash
journalctl -u multicam -f          # backend logs
sudo systemctl restart multicam    # restart backend
pkill chromium                     # leave kiosk mode
```

## Wi-Fi and the two camera generations

- **A7 IV (SDK)** joins *your* Wi-Fi network. Put the Pi and all A7 IVs on the
  same network (a small travel router works well on set), and give each camera
  a fixed IP in the router so the app can find it.
- **A7 III (older API)** makes its *own* hotspot, and the Pi has to join it.
  One Wi-Fi adapter can join one hotspot, so:
  - 1 × A7 III: the Pi's built-in Wi-Fi joins the camera; A7 IVs then need a
    second adapter (USB Wi-Fi dongle) on your network, or Ethernet/USB.
  - 2 × A7 III: one USB Wi-Fi dongle per extra camera.
  Each A7 III shows up at the same address (`192.168.122.1`), so with more
  than one you'll need per-adapter routing. This is a known V1 limit; see the
  open questions in the project.

Use NetworkManager (`nmtui`) to join networks. To join the A7 III's hotspot,
turn on *Menu › Network › Ctrl w/ Smartphone* on the camera and use the
SSID/password it shows.
