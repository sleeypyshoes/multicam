# Cameras of your other devices

A camera that belongs to one machine with GORILLAGEAR Studio on it, such as an iPad's front camera, a laptop's webcam or a Sony plugged into the Pi, can be used in Multicam on another one, and the other way round. **Cameras, Add a camera, On your devices** lists them.

The first time, the device itself asks whether that machine may use its cameras. The answer counts for all its cameras and is kept; **Cameras** there lists the machines that may, with a button to take it back. While a camera is used from elsewhere, the device always says so: on its Cameras page, on every page of Studio, and over the script.

## What is needed

- Studio open on both machines, and the machine that uses the camera connected to the other one on Studio's Home. An iPad that is to use the computer's cameras needs the computer added on its own Home.
- The same home network.
- On an iPad or phone, Studio on the screen. Apple turns the camera off for an app that isn't.

## The films

The camera's own machine records, in full quality, so a weak Wi-Fi spoils the picture on the screen and never the film. A webcam's or an iPad's films then come over by themselves: they are checked against the original, land in `Videos/Multicam/<camera>` like a webcam's here, and the original stays where it was. It waits while anything records, and goes on where it stopped after a lost connection. A camera with a card, like a Sony, keeps its films on that card.

## How it works

    Multicam here -> Studio here (/api/borrow) -> Studio there (/api/lend) -> Multicam there (/lend)

The two Studios know each other already, so the sign-ins stay with them and Multicam never sees one. `/lend` only answers Studio on its own computer.

| File | |
|---|---|
| `multicam/lending.py` | The machine with the camera: who may, who asks, what is in use, and its films |
| `multicam/cameras/borrowed.py` | The machine that uses it: a relay camera (`docs/relay-box.md`) that goes through Studio |
| `multicam/borrowed_clips.py` | Brings the films. `clips-coming.json` in the suite's folder says how far it is, for PiPrompter's list |
| `multicam/web/borrow.js` | The page's part |
| `/api/lending` | `{asks, using, device, allowed}`, and `{do: allow, decline or forget, id}` |

`python tests/e2e_lending.py` tries it in a browser with a made-up iPad, and `internal/hub/lend.test.mjs` in Studio's repository with two real Studios, both ways. **Not tried yet:** a real iPad, a real webcam or Sony on the other side, and a real Wi-Fi.
