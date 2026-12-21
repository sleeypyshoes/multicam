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

### A take started or ended

A take is one recording: it starts when the first camera starts recording and ends when the last
one stops. Its marks and live switches are logged under its `id`.

```json
{"type": "take", "take": {"id": "20261221-173314", "started": {"at": "...", "ts": 1798047194215},
  "ended": null, "recording": true, "switches": 0, "marks": 0}}
```

When it ends, the same message comes with `recording: false` and `ended` filled in. The snapshot
carries the take in progress as `take` (or null).

### Mark: "that went wrong"

The Mark button (top bar, only while recording), X on a controller plugged into the multicam
computer while recording, `POST /api/mark`, or this message from any viewer on `/ws`:

```json
{"type": "freestyle_mark"}
```

goes to every viewer as:

```json
{"type": "freestyle_mark", "at": "...", "ts": 1798047201330, "take_id": "20261221-173314",
 "source": "page", "framed": false}
```

and is logged in the take (`take_id` is null when nothing was recording, and then nothing is
logged). `POST /api/mark` takes an optional `{"source": "remote"}`, which comes back as `source`.

Inside the PiPrompter, multicam's Mark button also posts this to the parent window straight away:

```json
{"type": "multicam-pad", "mark": true, "at": "2026-12-21T17:33:21.330Z"}
```

and its `/ws` copy has `framed: true`. So the prompter should take the postMessage and skip
`freestyle_mark` events with `framed: true`, or it will log the mark twice. The prompter's own X
(while recording) stays the prompter's: multicam ignores `x` from the frame. The prompter may
send `{type: "multicam-pad", action: "mark"}` to press multicam's Mark button.

## Takes, for the edit

- `GET /api/takes`: every take, newest first, as in the `take` message.
- `GET /api/takes/<id>.json`: one take: `{id, started, ended, cameras: [{id, name}], events: [...]}`.
  Each event has `kind` (`mark` or `switch`), `at` and `ts`, and the fields of its message.
- `GET /api/takes/<id>.csv`: the same, a row an event, with `seconds_in` (seconds since the take
  started) for lining up with the clips: `kind,at,seconds_in,camera_id,camera_name,source,countdown`.
  The first row is `start` and the last `end`.

Takes are kept in a `takes` folder next to multicam's config (the newest 200).

## Live switching

For a pre-recorded show cut as it is recorded. Nothing is mixed: a cut only notes the time and
the camera, so the edit can be cut from the cameras' own full-quality files to the same choices.

The Live button in the top bar turns it on for every viewer (phones and the PiPrompter's frame
see the same live camera). The live camera is shown large with a red border and a LIVE badge;
the others are thumbnails. To cut: tap a thumbnail, or LB / RB on a controller (the camera
before or after the live one). Tapping the live camera opens its settings. With **5 s
countdown** on, a cut happens 5 seconds after it is asked for: the camera about to go live gets
an amber border and the seconds left, and any tap or LB / RB during the countdown cancels it.

### Messages

Every cut, on `/ws`:

```json
{"type": "switch", "camera_id": "e5f6a7b8", "camera_name": "Close", "at": "...", "ts": 1798047230100,
 "take_id": "20261221-173314", "countdown": false, "source": "page"}
```

`take_id` is null when nothing is recording (the cut is then not logged). `countdown` is true for
a cut made at the end of a countdown, and `at` is then the moment of the cut, not of the press.
`source` is `page`, `pad` (LB / RB) or whatever was sent to `/api/switch`.

Inside the PiPrompter's frame, multicam's page also posts each cut to the parent window:

```json
{"type": "multicam-switch", "camera_id": "e5f6a7b8", "camera_name": "Close", "at": "...",
 "ts": 1798047230100, "countdown": false}
```

(The same cut arrives on `/ws` too: use one or the other, not both.)

The switcher's state, on `/ws` whenever it changes and as `switcher` in the snapshot:

```json
{"type": "switcher", "switcher": {"on": true, "camera_id": "a1b2c3d4", "camera_name": "Wide",
  "countdown": true, "countdown_seconds": 5.0,
  "pending": {"camera_id": "e5f6a7b8", "camera_name": "Close", "cut_at": "...", "cut_ts": 1798047235100,
              "remaining_ms": 4980}}}
```

`pending` is null unless a countdown is running. While `on` is true, LB and RB are multicam's
cut buttons, so the prompter should pass them on as it does today.

### HTTP

- `GET /api/switcher`: the state above.
- `POST /api/switcher` `{"on": true, "countdown": false}` (either or both).
- `POST /api/switch` `{"camera_id": "e5f6a7b8"}` or `{"step": 1}` / `{"step": -1}`, optionally
  `"countdown": false` to skip the countdown for this one cut, and `"source"`. Answers
  `{"ok": true, "result": "cut" | "counting" | "cancelled" | "already", "switcher": {...}}`.
  During a countdown any `/api/switch` cancels it. An error (400) when switching is off.

In the take's log the first `switch` entry has `source: "start"`: the camera that was live as the
take started (or `"on"` when switching was turned on during a take).

The switch log (Live > Switch log) lists every take with its cuts and marks, and downloads each
as CSV or JSON.
