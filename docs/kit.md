# Kit from plug-ins

A plug-in can add a camera, a light, a slider or any other device to Multicam. People make them in GORILLAGEAR Studio, under Plug-ins, with
their own AI, and switch them on there. The rules for writing one are what Studio gives that AI (`internal/plugins/kit.md` in the
gorillagear-studio repo). This page is how Multicam runs them.

| `device` | where it shows |
|---|---|
| `camera` | Cameras > Add camera, under Type |
| `light` | Lights, with the others: on, brightness, warmth, colour and looks, and the plug-in's own controls below |
| `slider`, `other` | **Kit**, at the top. The button comes when such a plug-in is on. The main controls and Stop are also under the cameras |

## How it runs

```
page  <->  Multicam (kit/)  <-- JSON lines -->  Studio's runner: kit.js, closed off
                |
                +-- the one device: HTTP, TCP, UDP or Bluetooth LE
```

- The plug-in's code runs in a program of its own, one for each device, that Studio brings (`kit_runner` in the shared folder's `apps/hub.json`).
  It can't open files, the network, Bluetooth or programs. It can only ask Multicam to pass a message on to its device.
- Multicam checks each thing it asks for (`worker.py`, `link.py`): the one address the person typed, or the one Bluetooth device they picked;
  only the ports, names and services the plug-in named and the person agreed to in Studio; only on the home network, never this computer
  itself, never the internet.
- A plug-in that changes what it may reach is off until the person agrees again (`plugins.py`, the same words as Studio's `kit.go`).
- Code that hangs or fails is stopped and started again, waiting longer each time. The rest of Multicam goes on.

## Things that move

- **Stop** is always there while a slider is connected, and "Stop everything" when there is more than one.
- A held button says so twice a second. When that stops (the finger lifts, the page closes, the Wi-Fi drops) Multicam lets go after 1.2 seconds.
- A slider's position is sent once, where the finger lets go.
- Whether it stops when Multicam itself is closed is up to the device: Multicam tells it to stop, but can't after a crash or a power cut.

## Messages

`GET /api/kit` and the `kit` message on `/ws` give `plugins` and `devices`, each device with its `controls` and `values`.

| | |
|---|---|
| `POST /api/kit` | `{plugin, name, options}`: add one |
| `POST /api/kit/find` | `{plugin}`: the Bluetooth devices near that fit it |
| `POST /api/kit/{id}/set` | `{key, value}`: use a control. A `hold` is `true` again every 500 ms, then `false` |
| `POST /api/kit/{id}/stop`, `POST /api/kit/stop` | stop one, or everything |
| `PATCH`, `DELETE /api/kit/{id}` | change it, remove it |

They are kept in `kit.json` beside `config.json`. A field marked secret never leaves this computer again.

## Making one for a device with no published messages

Most sliders have only their own phone app. `python tools/ask_kit.py` shows what is near, and `python tools/ask_kit.py <name> --listen 60` what a
device offers and says, and sends it no commands. What the device's app sends can be recorded on an Android phone (Developer options >
Bluetooth HCI snoop log). Give both to your AI with the pretend slider: only its `motor` part changes. Never send a slider guessed messages
with a camera on it.

## Checked

With pretend kit and Studio's real runner: `tests/test_kit.py`, and `python tests/e2e_kit.py <Studio, built>` in a browser at computer, phone and
Raspberry Pi sizes. Not yet with a real device, real Bluetooth, Windows, a Mac or a Raspberry Pi.
