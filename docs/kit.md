# Kit from plug-ins

A plug-in can add a camera, a light, a slider or any other device to Multicam. People make them in GORILLAGEAR Studio, under Plug-ins, with
their own AI, and switch them on there. The rules for writing one are what Studio gives that AI (`internal/plugins/kit.md` in the
gorillagear-studio repo). This page is how Multicam runs them.

| `device` | where it shows |
|---|---|
| `camera` | Cameras > Add camera, under Type |
| `light` | Lights, with the others: on, brightness, warmth, colour and looks, and the plug-in's own controls below |
| `slider`, `gimbal`, `other` | **Kit**, at the top. The button comes when such a plug-in is on. The main controls and Stop are also under the cameras |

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

A plug-in for a slider or a gimbal says which ways it can move (`axes`), where it is (`at`), and can do two things: go somewhere in so many
seconds, and stop. Multicam does the rest, the same for all of them (`moves.py`):

- **Speed**, for each one, in % of the fastest it can go. **− and +** move it while they are held.
- **Moving a camera on its picture** (`web/stick.js`): a camera that is on one of them ("Camera on it", under Set up) gets a button for it on its picture.
  It opens the camera large, with a stick on each side. The left stick slides, the right one pans and tilts. How far one is pushed is how fast it goes,
  up to the speed that is set, and both work at once. When a gimbal stands on a slider that pans by itself, it is the gimbal that pans. **Centre** is
  straight ahead and level. A gimbal or a slider also keeps four places to come back to: keys 1 to 4, and buttons once one is kept.
- **Its move**, under the picture (`web/timeline.js`): **Add this position** keeps where everything is now, with a small picture of what the camera sees.
  Positions stand as far apart as the time between them. Drag one (with a finger: tap it first) to change when it is reached: the ones beside it stay when
  they are. Tap one to change its time, its wait or its ease, swap it with the one beside it, go there, move it to where the camera is, put another one after it, or remove it. **Slower** and
  **Faster** change the whole move. It plays once, a number of times or on repeat, and there and back if you like. Without that, each round
  begins with going back to the start. The name at the top is for another move, a new one, or another name.
- The **Kit** page lists the moves, to play or open them. The parts themselves are under **Set up** there.
- **Keys** while it is open: the arrows pan and tilt, A and D slide, Space plays and stops, K adds a position, 1 to 4 are the places, + and − the speed,
  Esc closes it. **A controller**: the left stick slides, the right one pans and tilts, X adds a position (while recording it marks, as always), Y plays
  and stops, the D-pad goes from button to button. **A touchpad**: two fingers over a stick push it along.
- **With a scene**: a scene can start a move ("Then play", under Scenes) once everything is in its place. The next scene ends it.
- **Moves** are made of positions, each with the time to get there and a wait. One move can take several sliders and gimbals along, and they
  arrive together. Moves that share nothing can play at the same time.
  **Ease** is how many seconds it takes to slow down at a position and to pick up speed again (1 at first, 0 to 5). Where an axis goes on the same way without a
  wait it doesn't stop, its speed only changes. Multicam works out the speeds (`Moves._passing`), the plug-in follows the way it is given (`along`, in Studio's `prelude.js`). A plug-in that adds its place up can ask to stand still
  for a moment (`rest` with `device.at`): the move then waits for it at the next stop, up to 4 seconds. In a move that plays more than once, one that is lost is waited for,
  up to a minute, and then the move goes on (`Moves._back`). One whose motors are off (`off` with `device.note`) stops the move, and nothing sets off until they are on again (`Moves._can`). Moved by hand, it says where it is before a position is added (`Moves._by_hand`). One that can play positions by itself (`put`, `run` and `device.path` in its plug-in) does that where it can (`Moves._own`), and the others are told again and again how to keep up with what it says (`Moves._own_way`). The `OWN_` numbers were measured on one slider. **Go there** uses a position as a place to come back to, as on a PTZ.
- A move never asks anything to go faster than it can: the time gets longer instead. If one of them is lost or doesn't arrive, all of them stop.
- Moving one by hand while a move has it stops that move.
- **Camera on it** (under Set up): while live switching is on and that camera is live, another one is made live about a second before
  the slider or gimbal changes direction. With the presenter's countdown on, the cut begins early enough for the countdown to finish. A turn
  nobody could see coming, such as a button, cuts first and then turns. The other camera is the one that was live last and is connected.
  With none, it turns anyway. Multicam doesn't cut back by itself.
- **For the edit:** while a take records, each turn of something with a camera on it is noted in the take, whether that camera is live or not:
  `{"kind": "turn", "at", "ts", "camera_id", "camera_name", "source": "kit"}`, where `ts` is in ms, on the same clock as the cuts.
- **Moving a camera that's live** (under Set up), for when a person moves it by hand, sends it somewhere or starts a move: ask first (the
  setting it comes with, with a choice of camera to go to), go to another camera first, don't move it, or just move it. "Move it live" in the question
  counts until the next cut. Nothing that already moves is stopped when somebody makes its camera live.
- **Stop** is always there while a slider is connected, and "Stop everything" when there is more than one. Stopping one stops the whole move it is in.
- A held button says so twice a second. When that stops (the finger lifts, the page closes, the Wi-Fi drops) Multicam lets go after 1.2 seconds.
- The joystick says so eight times a second, and Multicam lets go after 0.6 seconds without it.
- A slider's position is sent once, where the finger lets go.
- Whether it stops when Multicam itself is closed is up to the device: Multicam tells it to stop, but can't after a crash or a power cut.

## Messages

`GET /api/kit` and the `kit` message on `/ws` give `plugins` and `devices`, each device with its `controls` and `values`.

| | |
|---|---|
| `POST /api/kit` | `{plugin, name, options}`: add one |
| `PATCH /api/kit` | `{live: "ask", "cut", "never" or "move"}`: moving a camera that's live |
| `POST /api/kit/live` | `{camera, to}`: the answer to a 409 with `live` and `cameras`. `to`: the camera to go to, or `null` to move it live. Then ask again |
| `POST /api/kit/find` | `{plugin}`: the Bluetooth devices near that fit it |
| `POST /api/kit/{id}/set` | `{key, value}`: use a control. A `hold` is `true` again every 500 ms, then `false` |
| `POST /api/kit/{id}/go` | `{to: {axis: where}}`, at its speed |
| `POST /api/kit/{id}/jog` | `{axis, way: -1 or 1, on}`: `on` is `true` again every 500 ms, then `false` |
| `POST /api/kit/{id}/drive` | `{ways: {axis: -1 to 1}}`: the joystick. Again several times a second, and all 0 to let go |
| `POST /api/kit/{id}/spot` | `{spot: 0 to 3, keep}`: go to that place, or with `keep: true` keep where it is now there |
| `POST /api/moves` | `{name, devices}`: a new move. `PATCH` `{name, back, runs, pace, seconds, order, ease}` (`runs`: 0 is until it is stopped; `seconds`: one for each position; `order`: the numbers they have now, in the new order; `ease`: for all of them) and `DELETE` on `/api/moves/{id}` |
| `POST /api/moves/{id}/frame` | `{}` adds a position where everything is, `{time}` puts it that many seconds from the start. `{at: {device: {axis: where}}}` gives the places as numbers. `{frame, here, seconds, hold, ease, remove}` changes one |
| `GET /api/moves/{id}/pictures/{pic}.jpg` | what the camera saw at a position (`pic` in it, if there was a picture) |
| `POST /api/moves/{id}/play`, `/stop`, `/go` | play it, stop it, or go to `{frame}` |
| `POST /api/kit/{id}/stop`, `POST /api/kit/stop` | stop one, or everything |
| `PATCH`, `DELETE /api/kit/{id}` | change it (`name`, `options`, `beside`, `speed`, `camera`), remove it |

They are kept in `kit.json` beside `config.json`. A field marked secret never leaves this computer again.

## Making one for a device with no published messages

Most sliders have only their own phone app. `python tools/ask_kit.py` shows what is near, and `python tools/ask_kit.py <name> --listen 60` what a
device offers and says, and sends it no commands. What the device's app sends can be recorded on an Android phone (Developer options >
Bluetooth HCI snoop log). Give both to your AI with the pretend slider: only its `move`, `stop` and `tick` parts change. Never send a slider guessed messages
with a camera on it.

## Trying one with its real device

`python tools/try_kit.py <kit.js> <Studio's program>` starts a second Multicam beside yours with only that plug-in (or several, one after the other), and `python tools/check_moves.py
http://127.0.0.1:8390 --far 10` moves what is on it a little and says how well that went. Stay beside it.

## Checked

With pretend kit and Studio's real runner: `tests/test_kit.py`, `tests/test_moves.py`, and `python tests/e2e_kit.py <Studio, built>` in a browser at computer, phone and
Raspberry Pi sizes. On real kit, over Bluetooth from a Windows laptop: one DJI RS 4 with the buttons, the joystick and the saved places, and one iFootage Shark Slider Nano II with the
joystick, and both together in a move with four positions. Not yet on real kit: moves from a scene, a controller, the choice for live cameras, a light or a camera, or
anything from a Mac or a Raspberry Pi.
