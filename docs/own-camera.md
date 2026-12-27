# The phone's or tablet's own camera

In the GORILLAGEAR Studio app on a phone or tablet, Multicam runs on the device itself, and the device's own camera is in its list from the first
start. It is off until someone turns it on. One that was removed can be added again: Cameras > Add > This device's own camera.

Only an app may use the camera there, so the Studio app opens it and answers Multicam as a [relay box](relay-box.md) does. The driver is
`cameras/device.py`. Two names in the environment tell Multicam about it:

| | |
|---|---|
| `GORILLAGEAR_OWN_CAMERA` | where the app answers, such as `127.0.0.1:8090`. Without it there is no such camera |
| `GORILLAGEAR_DEVICE` | what to call the device: `iPad`, `iPhone`, `phone` |

What the app must do, over HTTP on that address:

- `GET /api/state` and the first message on `/ws`: `{"type": "snapshot", "version", "cameras": [one camera]}`. The camera is as in Multicam's own state.
- `/ws` then sends `{"type": "camera", "camera": {...}}` at every change. **While at least one `/ws` is open, the camera is open.** When the last one
  closes, the camera is let go.
- `GET /stream/<id>`: the live picture, as `multipart/x-mixed-replace` JPEGs with a `Content-Length` each.
- `POST /api/cameras/<id>/record` with `{"on": true}` or `{"on": false}`. It answers once the recording has really started, or the file is finished.
- `POST /api/cameras/<id>/setting` with `{"key", "value"}`: `resolution`, `lens` and `preview_quality`.

Both commands answer `{"ok": true, "camera": {...}, "note"?}` or `{"ok": false, "error": "why, in plain words"}`.
