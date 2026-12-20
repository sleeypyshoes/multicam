# Relay box (A7 III over Wi-Fi without a second adapter)

The A7 III can only make its own hotspot. It can't join a shared Wi-Fi
network, and Sony's newer SDK doesn't support it. The relay box gets around
that: a Pi Zero sits on the camera, talks to it over **USB**, and joins the
**same Wi-Fi as the monitor**. On the monitor it shows up like any other
network camera, so you can use as many A7 IIIs as you like on one network.

```
A7 III ──USB──► Pi Zero (+ battery HAT) ──Wi-Fi──► your network ◄── monitor
                runs python -m multicam.relay
```

It works with any camera libgphoto2 can control over USB, not just the A7 III.

## What you need

- Raspberry Pi Zero 2 W (recommended) or Zero W, with a battery/UPS HAT
- A micro-USB OTG adapter or cable for the Pi's **USB** port (the inner one,
  not PWR), and a USB-C cable to the camera (the A7 III's USB-C port)
- A microSD card with **Raspberry Pi OS Lite** (Bookworm). In Raspberry Pi
  Imager, set a hostname such as `camrelay1`, your Wi-Fi name/password and SSH.

The Zero 2 W gives noticeably smoother live view. The original Zero W works
but expect a lower frame rate, and the first install takes longer.

## Camera settings (A7 III)

- *Menu › Setup › USB Connection › **PC Remote***
- *Menu › Setup › USB Power Supply › **Off*** (otherwise the camera charges from
  the Pi and drains its battery)
- *Menu › Setup › USB LUN Setting › Multi* (default)

## Install on the Pi Zero

Copy this folder to the Pi (or `git clone` it), then:

```bash
cd multicam-viewer
./scripts/install-relay.sh camrelay1 "A7 III"
```

This installs the app and gphoto2, names the box `camrelay1` (reachable as
`camrelay1.local`), starts the relay service at boot and turns off Wi-Fi
power saving (which otherwise causes stutter).

Check it works from any browser on the same network:
`http://camrelay1.local:8080/`. You should see the camera's live view and be
able to change settings.

To test the box before you have the camera to hand, run
`.venv/bin/python -m multicam.relay --simulate` and open the same address.

## Add it on the monitor

*Cameras › Add › **Relay box***, host `camrelay1.local` (or the box's IP
address). For a second A7 III, set up another box as `camrelay2`.

If your network doesn't resolve `.local` names, give each box a fixed IP in
your router and use that.

## Preview quality

The A7 III's full live view is about 12-14 Mbit/s, which a Pi Zero's Wi-Fi
can't always keep up with. Open the camera, then the **Preview** tab (in the
monitor app or on the box's own page, `http://camrelay1.local:8080/`) and pick:

| Preset   | Picture            | Frame rate | Measured (A7 III, Pi Zero 2 W) | Pi CPU |
|----------|--------------------|------------|--------------------------------|--------|
| Full     | 1024 x 576, as sent by the camera | 25 | 12.5 Mbit/s | 6% |
| Balanced | 1024 x 576, JPEG 70 | 20         | 6.2 Mbit/s                     | 23%    |
| Light    | 512 x 288, JPEG 85 | 15         | 2.4 Mbit/s                     | 10%    |
| Minimal  | 512 x 288, JPEG 70 | 10         | 1.1 Mbit/s                     | 7%     |

Size, frame rate and JPEG quality can also be set one by one ("Custom").
Balanced is the default. This only changes what the box sends; the camera
records as normal. The choice is saved in `~/.config/multicam-relay/settings.json`.

The monitor shows each box's version under the camera's name, in amber if it
differs from the monitor's own version (update the box to match).

## Troubleshooting

```bash
journalctl -u multicam-relay -f     # relay logs
gphoto2 --auto-detect               # does the Pi see the camera on USB?
gphoto2 --capture-preview           # can it grab a live view frame?
```

- *"No camera found on USB"*: check the OTG adapter is on the Pi's USB port
  (not PWR) and that USB Connection is PC Remote. Turn the camera off and on.
- Live view works but settings don't change: make sure the camera's mode dial
  allows it (e.g. ISO and shutter need M or S mode).
- Record button fails: the camera must be able to record movies in its
  current mode; some modes block remote movie start.

## Not done yet

- Battery level of the relay box itself (depends on the UPS HAT model).
- Lower-bandwidth stream options for very busy networks.
