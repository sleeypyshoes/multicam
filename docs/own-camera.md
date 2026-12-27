# The phone's or tablet's own camera

In the GORILLAGEAR Studio app on a phone or tablet, Multicam runs on the device itself, and the device's own camera is in its list from the first
start. It is off until someone turns it on. One that was removed can be added again: Cameras > Add > This device's own camera.

Only an app may use the camera there, so the Studio app opens it and answers Multicam as a [relay box](relay-box.md) does. The driver is
`cameras/device.py`. Three names in the environment tell Multicam about it:

| | |
|---|---|
| `GORILLAGEAR_OWN_CAMERA` | where the app answers, such as `127.0.0.1:8090`. Without it there is no such camera |
| `GORILLAGEAR_DEVICE` | what to call the device: `iPad`, `iPhone`, `phone` |
| `GORILLAGEAR_OWN_LENSES` | the cameras there are, as JSON: `{"Front": [], "Back": ["0.5×", "1×", "3×"]}`. A side with one lens lists none. Asked for when it is added |

What the app must do, over HTTP on that address:

- `GET /api/state` and the first message on `/ws`: `{"type": "snapshot", "version", "cameras": [one camera]}`. The camera is as in Multicam's own state.
- `/ws` then sends `{"type": "camera", "camera": {...}}` at every change. **While at least one `/ws` is open, the camera is open.** When the last one
  closes, the camera is let go.
- `GET /stream/<id>`: the live picture, as `multipart/x-mixed-replace` JPEGs with a `Content-Length` each.
- `POST /api/cameras/<id>/record` with `{"on": true}` or `{"on": false}`. It answers once the recording has really started, or the file is finished.
- `POST /api/cameras/<id>/setting` with `{"key", "value"}`: `resolution`, `lens`, `lens_zoom` and `preview_quality`.

Both commands answer `{"ok": true, "camera": {...}, "note"?}` or `{"ok": false, "error": "why, in plain words"}`.

## Front, back and lenses

The app gives two extra settings (`extra` in the camera's state), both a `choice`:

- `lens`: which side, `Front` or `Back`. It is `readonly` with a `hint` while recording, because the recording would have to end.
- `lens_zoom`: the lens of that side, such as `0.5×`, `1×`, `3×`. Only there when that side has more than one, and only `readonly` while recording where
  the lens can't change in the middle of one.

They are on the picture as a flip button and a row of lenses (`fillLenses` in `web/app.js`), and Multicam keeps the choice with the camera and asks for it
again each time it opens. The app opens one camera at a time: a second one in the list says so until the first is turned off.

`tests/fake_phone.py` plays such a device, for `tests/test_own_camera.py` and `tests/e2e_lenses.py`.
