# Working with the PiPrompter

Multicam and the PiPrompter are two programs that talk to each other. The prompter shows
multicam's page in a frame and listens to multicam's WebSocket. Everything below works the same
when multicam is open on its own, on the PC, a phone or an iPad.

Times are given twice: `at` is the time of day on the multicam computer, as ISO 8601 local time
with its UTC offset, to the millisecond (`2026-12-21T17:33:14.215+00:00`). `ts` is the same moment
in milliseconds since 1970 (UTC). Both are from multicam's clock, not the phone's.

## The WebSocket, `/ws`

Connect to `ws://<multicam>/ws`. The first message is a `snapshot` of everything. After that,
`camera` messages come when a camera changes, and the events below.

### Recording started or stopped

Sent as soon as the cameras have answered, after REC ALL (`source: "all"`) or one camera's REC
button (`source: "camera"`):

```json
{"type": "recording", "state": "started", "source": "all",
 "at": "2026-12-21T17:33:14.215+00:00", "ts": 1798047194215,
 "cameras": [
   {"id": "a1b2c3d4", "name": "Wide", "ok": true, "confirmed_at": "2026-12-21T17:33:14.402+00:00"},
   {"id": "e5f6a7b8", "name": "Close", "ok": false, "confirmed_at": null, "error": "Camera not connected"}
 ]}
```

`at` is when multicam gave the command. Each camera's `confirmed_at` is when that camera said it
had started (or stopped). REC ALL holds the quicker cameras back so they all start together, so
the `confirmed_at` times are close to one another. A camera that failed has `ok: false` and an
`error`. A camera started with its own button on the camera body sends no event (multicam only
sees it later, in a `camera` message).
