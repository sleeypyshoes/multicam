# Architecture

```
 Sony A7 IV ──Wi-Fi──► multicam-crsdk-bridge (C++, Sony SDK) ─stdin/stdout─┐
 Sony A7 III ─Wi-Fi──► (JSON-RPC over HTTP, pure Python) ──────────────────┤
 Simulated ───────────────────────────────────────────────────────────────┤
                                                                           ▼
                                   Python backend (aiohttp, asyncio)
                                   multicam/manager.py   cameras + config
                                   multicam/server.py    HTTP API, MJPEG, WebSocket
                                                                           │
                                         http://127.0.0.1:8080             ▼
                                   Chromium kiosk  ◄── multicam/web/ (HTML/CSS/JS)
```

## Pieces

- `multicam/cameras/base.py`: the driver interface. A driver keeps
  `state` up to date (connected, settings, options, battery, recording) and
  pushes JPEG frames into a `FrameBuffer` (latest frame wins, so slow screens
  skip frames instead of lagging). The base class reconnects: almost at once after a
  working link drops, then every few seconds while the camera can't be reached.
- `multicam/cameras/simulated.py`: test-pattern camera.
- `multicam/cameras/sony_remote_api.py`: older Sony Wi-Fi API (A7 III).
- `multicam/cameras/sony_crsdk.py` + `bridge/crsdk_bridge.cpp`: Sony Camera
  Remote SDK (A7 IV). One helper process per camera, so one misbehaving camera
  can't freeze the rest.
- `multicam/server.py`: endpoints
  - `GET /stream/{id}`: MJPEG live view (works in an `<img>`)
  - `GET /snapshot/{id}.jpg`: latest frame. `?view=1` puts the viewing LUT on it while the camera is in log,
    so a person or an AI can judge the light; otherwise it's the same picture
  - `GET /ws`: WebSocket with camera state changes
  - `GET /api/state`, `GET /api/drivers`
  - `POST /api/cameras/{id}/setting` `{"key":"iso","value":"800"}`
  - `POST /api/cameras/{id}/record` `{"on":true}`, `POST /api/record_all`
  - `POST /api/cameras/{id}/copy_settings` `{"to":["id"],"keys":["iso"]}`
    (see `multicam/copy_settings.py`)
  - `GET /api/luts`, `GET|PUT|DELETE /api/luts/{name}`: `.cube` files, kept in
    `luts/` next to the config. The answer's `built_in` lists the ones in `multicam/viewlut.py`, which can be read
    but not replaced
  - `POST /api/cameras`, `PATCH /api/cameras/{id}`, `DELETE /api/cameras/{id}`
  - `POST /api/cameras/{id}/enabled`, `POST /api/cameras/{id}/hold` `{"on":true}`,
    `POST /api/hold`: cameras turned off, and cameras nobody can change (see `docs/prompter.md`)
  - `POST /api/cameras/{id}/rotation`, `POST /api/rotation` `{"rotation":90}`: how far every screen turns the picture
  - `POST /api/layout`, `GET /api/discover`, `GET /api/wifi` (see `multicam/wifi_list.py`)
- `multicam/web/`: the touchscreen UI. Plain JS, no build step.
  - `picture.js`: reads each stream, keeps the last picture, and draws it with
    the monitoring tools on the GPU (WebGL2). Tools measure the picture as the
    camera sends it, before any LUT. Without WebGL2 the plain picture still shows.
  - `app.js`: everything else on screen

## Adding a camera brand

1. Add `multicam/cameras/<brand>.py` with a `Camera` subclass implementing
   `_run()`, `set_setting()` and `set_recording()`.
2. Register it in `DRIVERS` and its form fields in `DRIVER_FIELDS` in
   `multicam/cameras/__init__.py`.

## Later: phone / browser viewers

The UI is already a web page talking to an HTTP API, so remote viewers mostly
need: a role check beside the PIN in
`server.py` (e.g. "viewer" can watch, "operator" can change settings), and
probably a lower-bandwidth stream option. Nothing in the camera drivers needs
to change.

## Performance notes (Pi 5)

MJPEG frames are passed straight from camera to screen without re-encoding, so
CPU use is mostly JPEG decoding in Chromium. In the full-screen view the other
streams are paused. If 4 streams at full rate are too heavy, lower the
`fps` option on the SDK cameras.
