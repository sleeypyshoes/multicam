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

Useful commands:

```bash
journalctl -u multicam -f          # backend logs
sudo systemctl restart multicam    # restart backend
pkill chromium                     # leave kiosk mode
scripts/kiosk.sh --window          # open it in a normal window instead (run from the app's folder)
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

## Without a screen on the Pi

Phones and computers sign in with a PIN once, for all of the suite's apps on the Pi. A device that is already signed in shows it, and can change it, under
*Cameras › Phones and tablets on this Wi-Fi*. For the first device, or when the PIN is forgotten, ask the Pi over SSH, with
the Python that runs multicam:

```bash
python -m multicam pin            # shows the PIN and the address to open
python -m multicam pin --reset    # makes a new one; every phone then needs it, in PiPrompter too
python -m multicam pin --on       # turns phone access on, if it is off
python -m multicam pin --not-needed   # anyone on the network gets in without it (--needed: asks again)
```

In the pages, phone access can only be turned on or off on the Pi's own screen. While it is off, multicam answers no other
device at all, also when it was started with `--host 0.0.0.0`.
