# Multicam viewer (working name)

A free and open-source live viewer for **Sony and DJI cameras over Wi-Fi**, as many as your computer and Wi-Fi can handle, built
for a slim Raspberry Pi touchscreen monitor (Pi 5 / CM5 with a ~7" screen).

- Every camera in one grid, however many (or only the first 1, 2 or 4), with live view, camera name, battery, REC status, ISO,
  shutter, aperture and white balance on each tile
- Battery time left, recording time left on the card, and the relay box's own power
- Quick settings under each tile: tap ISO, shutter, aperture, white balance (with a
  typed Kelvin), exposure compensation or, on an action camera, stabilisation and field of view to change it right there; focus mode and a
  one-tap AF where the camera has them; a REC button per camera (tap twice)
- Tap a camera for a full-screen view with controls; swipe or use the arrows to
  move between cameras
- Change ISO, shutter, aperture and white balance from the touchscreen
- Change the recording mode, resolution, frame rate, field of view, stabilisation
  and colour on cameras that allow it (DJI Osmo Nano)
- **Record all** starts and stops recording on every camera at once, with timers
- **Clean view** (the eye button): only the pictures, as large as they can be. Tap one for its controls. Phones start with it
- **Guides**: thirds, safe areas, frame lines such as 9:16 on a wide picture, and your own. Set once, on every screen; any
  screen can hide them
- Monitoring tools: zebra, focus peaking, false colour, histogram, anamorphic desqueeze, and a viewing LUT that comes on by itself when a camera is in log (S-Log3 and S-Log2 built in, or load your own `.cube`)
- Copy ISO, shutter, aperture and white balance from one camera to the others
- If a camera drops out, its last picture stays up, clearly marked **NOT LIVE**,
  while the app reconnects
- Turn a camera off without removing it: nothing looks for it until you turn it on again
- **Rotate** a picture (⟳ under it, or every camera in Tools) to frame upright shots, alone or next to wide ones.
  For viewing only: the recording isn't changed
- **Preview fps** on each picture: how smoothly it reaches this screen (not the recording's frame rate)
- **Hold** a camera (the padlock): its settings and focus can't be changed from any screen
- **Lights**: SmallRig and Aputure Bluetooth lights on and off, brightness, warmth and colour, with looks to bring back. New, and not yet
  tried on a real light: see [docs/lights.md](docs/lights.md). Lights in your Home Assistant can join them, with its blinds, fans and air conditioning,
  and LED strips on a WLED controller, with their effects and slow animations that every light shares
- **Room**: a map of your room, from above, in 3D and from the side, with each light facing where it points, and the cameras
  and people in it. The cameras' live pictures are along its top, to judge a light by as you change it: see [docs/lights.md](docs/lights.md)
- **Scenes**: lights, gimbals, sliders and the live camera saved under one name, and brought back with one press. New, and tried
  with pretend kit only: see [docs/scenes.md](docs/scenes.md)
- **One set-up on two computers**, with GORILLAGEAR Studio: your cameras, lights and scenes come along. Tried with pretend kit only: see [docs/carry.md](docs/carry.md)
- Add, edit, reorder and remove cameras on the device; settings are saved
- A simulated camera so you can try everything without a camera
- **Kit from plug-ins**: add your own cameras, lights, sliders and other devices with
  plug-ins you can make with your own AI in GORILLAGEAR Studio. New, and tried
  on one real gimbal so far, a DJI RS 4: see [docs/kit.md](docs/kit.md)

| Camera | How it connects | Status |
|---|---|---|
| **A7 III** (and other older bodies with "Ctrl w/ Smartphone") | Sony Camera Remote API, built in, no SDK needed | Works on a real A7 III (live view, recording, changing settings). Shutter and aperture control still being checked. |
| **A7 IV** (and newer: A7S III, A7R V, FX3, A1, ...) | Sony Camera Remote SDK via a small C++ helper | Works on a real A7 IV from Windows (live view, settings, touch to focus). Not yet built on the Pi. Needs Sony's SDK (free sign-up). See [docs/sony-sdk.md](docs/sony-sdk.md). |
| **DJI Osmo Nano**, Osmo Action 5 Pro (experimental) | Bluetooth to pair, then Wi-Fi for the picture and controls. Unofficial, using the bundled [Osmo Client](https://github.com/luisreysan/osmo-client) library | Pairing, live view and changing settings work on a real Osmo Nano. New in 0.6 and still to be checked on a real camera: recording mode, resolution, frame rate, field of view, RockSteady and colour, and keeping the camera awake. The Action 5 Pro is untried. The Osmo 360 is not supported. See [DJI cameras](#dji-cameras-experimental). |
| **Webcams and USB cameras** (Windows, Mac and Raspberry Pi) | The computer's own: built in, on USB, or an HDMI capture stick. Multicam records them itself | See [docs/webcam.md](docs/webcam.md). |
| **Cameras of your other devices** (with Studio on both) | An iPad's, a laptop's or the Pi's, used here as if it were plugged in, once somebody there pressed Allow | See [docs/lending.md](docs/lending.md). |
| **A7 III on a relay box** (any USB camera libgphoto2 supports) | A Pi Zero on the camera talks to it over USB and joins your Wi-Fi, so any number of A7 IIIs share one network. See [docs/relay-box.md](docs/relay-box.md). | New in 0.5. Tested against a fake camera; needs a real A7 III test. |
| Simulated camera | Built in | Works |

![Four cameras](docs/screenshots/grid.png)

## Try it on any computer

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python -m multicam --demo 4          # four simulated cameras
# open http://127.0.0.1:8080/
```

Try the Sony drivers against fake cameras:

```bash
python tools/fake_sony_remote_api.py --port 8081 &      # a fake A7 III
MULTICAM_CRSDK_BRIDGE=tools/fake_crsdk_bridge.py python -m multicam
# then Cameras > Add: "Sony (older Wi-Fi API)" with http://127.0.0.1:8081/sony
#                  and "Sony (Camera Remote SDK)" with any IP
```

Run the tests: `pytest`

## Run on Windows (no Pi needed)

1. Download **MulticamViewer-Setup-X.exe** from the
   [latest release](https://github.com/sleeypyshoes/multicam/releases/latest) and run it.
   No admin rights or Python needed: it installs to your user folder, adds Multicam Viewer
   to the Start menu (and the desktop, if you tick it) and can open the app straight away.
   The installer isn't code-signed, so Windows may say *"Windows protected your PC"*:
   click **More info**, then **Run anyway**.
2. The app opens in its own window; closing the window quits it.
3. For the A7 IV and newer, build the Sony helper once: see [docs/sony-sdk.md](docs/sony-sdk.md).

Settings, cameras and the log are in `%USERPROFILE%\.multicam`; installing, updating or
uninstalling never touches them. The app updates itself from this repository's releases:
see [docs/updates.md](docs/updates.md). Uninstall from Settings > Apps.

Without installing: unzip **MulticamViewer-portable-X.zip** and run `Multicam Viewer.exe`,
or, with [Python 3.11+](https://www.python.org/downloads/), unzip the source zip and
double-click `start-windows.bat` (add `--demo 4` for simulated cameras). Once the
installed app is there, `start-windows.bat` opens that instead.

To build the app and installer yourself: `pip install pyinstaller pywebview`, install
[Inno Setup 6](https://jrsoftware.org/isinfo.php), then `python scripts/build-windows.py`.
Pushing a `v*` tag builds and publishes a release on GitHub (`.github/workflows/release.yml`).

## Run on a Mac

Needs macOS 11 or newer, and Google Chrome or Microsoft Edge, which shows Multicam's window.

1. Download **Multicam-X-mac-apple.dmg** (M1 and newer) or **Multicam-X-mac-intel.dmg** from the
   [latest release](https://github.com/sleeypyshoes/multicam/releases/latest), open it, and drag
   Multicam Viewer onto Applications.
2. The app isn't signed by Apple, so the first time macOS says it can't check it. Press **Done**, then in
   System Settings > Privacy & Security, near the bottom, press **Open Anyway**.
3. Allow Bluetooth and the local network when macOS asks: that is how it reaches your cameras.

Settings are in `~/.multicam`. The Mac app is new: it is tested on GitHub's Macs, but not with real cameras yet. It doesn't
update itself: download the new version and replace the old one. To build it: `scripts/build-video.py`, then `scripts/build-mac.py`.

## Phones and tablets

In the Studio app on an iPad, iPhone or Android device, its own camera is in the list by itself, turned off:
[docs/own-camera.md](docs/own-camera.md) says how the app and Multicam talk.

Cameras > **Phones and tablets on this Wi-Fi** (off by default) lets any phone
or tablet on the same Wi-Fi open the viewer in its browser: it shows the
address, a QR code and a PIN. Phones get a lighter copy of each picture, and
Add to Home Screen makes it look like an app. Nothing changes in Windows
Firewall by itself; the screen says what to allow if phones can't connect.

The full screen button (top bar, and next to the camera name in the single
camera view) hides the browser's bars on Android and iPad; it stays on while
you move between cameras, and after a reload the first tap brings it back.
iPhone Safari can't do this, so the button isn't shown there. On iPad, Add to
Home Screen opens without Safari's bars at all. On Android, Add to Home screen
over a plain `http://` address only makes a shortcut that opens in Chrome, so
use the button there.

## Show me how

The Show me how button (in the top bar, or under ⋯ where there is little room) opens `/practice/`: the same pages with four pretend cameras,
and a strip along the bottom that takes a new person through opening a camera, changing its ISO, recording on all of them, a camera that
drops out, and stopping. It is offered by itself the first time, while no camera is set up. Nothing in it reaches the real cameras, takes or
settings, and it can't be opened while they record. The pretend cameras run only while someone is in there. `practice.py` has the cameras,
`web/show-me.js` the steps and their words, `tests/e2e_show_me.py` goes through all of it in a browser.

## Preview quality

Tools > **Preview quality** (Full, Balanced, Light, Minimal) sets every camera
at once; each camera's Preview tab can differ. What it saves depends on the
camera, and the app says which for each one: a relay box and the Sony Wi-Fi
API's smaller live view reduce Wi-Fi data; on DJI cameras it only saves work
on this computer.

## Install on a Raspberry Pi

See [docs/raspberry-pi.md](docs/raspberry-pi.md). Short version:

```bash
git clone https://github.com/sleeypyshoes/multicam multicam-viewer && cd multicam-viewer
./scripts/install-pi.sh
sudo reboot
```

## DJI cameras (experimental)

DJI has no official way to get a live picture from its action cameras, so this
uses the connection worked out by the open-source
[Osmo Client](https://github.com/luisreysan/osmo-client) project. It is
unofficial, not affiliated with DJI, and a camera firmware update could break it.

1. Turn the camera on and keep it near the computer. Close the DJI Mimo app on
   your phone, because the camera only talks to one device at a time.
2. In **Cameras > Add**, choose **DJI Osmo**, then **Find DJI cameras**.
3. Choose how the picture travels:
   - **Your Wi-Fi** (choose it from the list and type its password): the
     camera joins your network, which can take a few minutes the first time. The computer keeps its internet and several cameras can be used.
     The network must allow WPA2, guest networks don't work, and a VPN must be off.
   - **The camera's own Wi-Fi** (choose **None** in the list): the computer's Wi-Fi moves to
     the camera, so it loses internet until the camera is removed or the app closes.
4. The first time, approve the prompt on the camera's screen.

The camera has a fixed aperture. Choosing an ISO or shutter speed switches it to
manual exposure; choosing AUTO for either puts both back to automatic.

On the Osmo Nano the **Recording** tab changes the mode, resolution, frame rate,
field of view, stabilisation and colour. The choices come from the camera, so they
change with the mode, and they can't be changed while recording.

Windows only lets apps list nearby Wi-Fi networks when Location is on. With it
off, the list shows the networks saved on the computer, and you can still type a name.

## How it's built

A Python backend talks to the cameras and serves a touch-friendly web page that
Chromium shows full screen. Each camera type is a driver plugin. See
[docs/architecture.md](docs/architecture.md).

## The look

The colours, fonts and logo come from the shared GorillaGear theme, in `multicam/web/gg-theme.css` and the other `gg-` files. They are copies: don't
edit them here (a test checks). `style.css` uses the theme's names, never a typed-in colour, and keeps plain black round the pictures so
that colours can be judged.

Cameras > Theme changes the colours on that screen only: Midnight (the default), Purple, Dark, Blue or Light. Anything that sits on the black
round a picture needs the class `gg-on-picture`, which keeps it readable in the light theme.

## Licence

MIT. The DJI connection library in `multicam/vendor/camlink` is from Osmo Client
(MIT, see its `LICENSE` and `NOTICE.md` there). Sony's Camera Remote SDK has its own licence and is **not** included; you
download it from Sony.

The Inter and Jost fonts are under the SIL Open Font Licence (`multicam/web/gg-LICENSE-*.txt`). The GorillaGear name and wordmark are not covered
by the MIT licence: if you fork this, replace them with your own.
