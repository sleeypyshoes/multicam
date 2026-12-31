# Working with the PiPrompter

Multicam and the PiPrompter are two programs that talk to each other. The prompter shows
multicam's page in a frame and listens to multicam's WebSocket. Everything below works the same
when multicam is open on its own, on the PC, a phone or an iPad.

Times are given twice: `at` is the time of day on the multicam computer, as ISO 8601 local time
with its UTC offset, to the millisecond (`2026-12-21T17:33:14.215+00:00`). `ts` is the same moment
in milliseconds since 1970 (UTC). Both are from multicam's clock, not the phone's.

## Which version of this

`GET /api/ping` answers:

```json
{"app": "multicam-viewer", "version": "0.21.1", "api": 7, "pid": 1062, "grants": true,
 "id": "multicam", "kind": "app", "suite": 1, "machine": "pi", "busy": [], "unsure": [], "ts": 1798137889687}
```

From 0.16.0 it answers without the PIN, then without `pid`. The second line is new there too: see [suite.md](suite.md).

`version` is the app's. `api` is the version of what this document describes, and is the same number
as `version` in the page's `ready` message (see "Captions from the prompter"). It goes up whenever
something here is added or changed, so a newer prompter can tell what an older multicam can do.
Multicam 0.11.0 and earlier don't send `api`, although their `ready` already says 1: they also ignore
the `source` of `/api/record_all`. `api` 2 added a camera's picture during a take, and RT passed up as `record`.
`api` 3 added the record button inside the frame, `fps` on the live pictures, and turned the pictures
during a take off until someone turns them on. `api` 4 added cameras that are turned off, cameras on hold,
turned pictures, `?view=` for the sizes and passing messages up to the prompter. `api` 5 added the clean view
and `guides`. `api` 6 (0.16.0) added `GET /api/suite` and the ping's new fields (`busy` from 0.16.1), `format` and `version` in a take, and
refusing commands and sockets from another website ([suite.md](suite.md), "Other websites are refused"). `api` 7 (0.17.0) added cameras
that may still be recording (below) and the ping's `unsure`.

## Starting and stopping every camera

`POST /api/record_all` `{"on": true, "source": "piprompter"}`. `on` false stops them; left out, it
stops them if any is recording and starts them if not. `source` is optional (up to 20 characters;
`all` when left out) and says who asked. It comes back as `source` in the `recording` event and in
the take, for the start and the stop separately. Don't send `camera`, which multicam uses for one
camera's own REC button. Answers `{"ok": true, "errors": {"a1b2c3d4": null}}`, an entry a connected camera.
From 0.17.0 a stop also has an entry, with an error, for a camera that dropped out while recording. It is told to stop as soon as it is back, if
that is within 30 minutes and nobody has started a new recording. That late stop is a `camera_alert`, not a `recording` event.

## Cameras that may still be recording (0.17.0)

A camera that drops out goes on recording, and an A7 III stops by itself at about 29 minutes. Each camera's `state` says what is known:

- `recording`: it is recording, as far as multicam knows. Stays true for 10 minutes after the camera could last be asked, then goes false.
- `recording_unsure`: null, `"lost"` (it dropped out while recording) or `"limit"` (it can't say, and its time limit has passed). It stays when
  `recording` goes false. Show such a camera as "may be recording", never as stopped.
- `recording_for`: seconds since it started, or null if the start wasn't seen.
- `recording_limit`: the seconds after which this camera stops by itself (1740 on the A7 III), or null.
- `recording_known`: whether the camera itself says that it is recording. False: this is what it was last told.
- `stop_due`: true while a stop waits for it to come back.

`POST /api/cameras/<id>/stopped` is a person saying that an unsure camera has stopped. One that can be reached is told to stop too, to be certain.
400 when nothing is unsure. Turning a camera off doesn't clear it.

What a person should hear about at once comes on `/ws`:

```json
{"type": "camera_alert", "camera_id": "a1b2c3d4", "camera_name": "Wide", "kind": "stopped", "level": "error",
 "text": "Wide has stopped recording. Nobody stopped it here", "at": "2026-12-24T23:14:15.120+00:00", "ts": 1798154055120}
```

| `kind` | When |
|---|---|
| `stopped` | it stopped without being told to: its limit, a full card, or its own button |
| `lost`, `stopped_away` | it dropped out while recording (told after 10 seconds); it is back and not recording |
| `soon`, `limit` | 2 minutes before its limit; past it, on a camera that can't say |
| `stop_due`, `late_stop`, `late_stop_failed` | a stop couldn't reach it; it is back and has been told; that failed |

## A still picture of a camera (0.15.3)

`GET /snapshot/<id>.jpg` is the camera's latest picture, or 404 when there is none yet. Its headers say how fresh it is:

- `X-Frame-Age-Ms`: how long ago that picture reached multicam, in milliseconds. The camera's own delay isn't in it, nor
  a relay box's.
- `X-Frame-Live`: `1` while the camera is connected and pictures keep coming; `0` when this is the frozen last one (the
  camera has dropped off, or nothing new for 2.5 s: when the screens say "NOT LIVE").

Older versions send neither. A page from another address can read the two headers only if it may read the answer at all;
multicam doesn't allow that itself, so fetch it through your own server.

## The cameras' own clocks

Not in `/api/state`: multicam doesn't read them. What looked possible on 22 December 2026, none of it tried on a camera:

- **A7 IV:** Sony's SDK can ask for date, time and area (`RequestTimeZoneSetting`, then `GetTimeZoneSetting`), and this
  camera lists `AreaTimeZoneSettingVersion` 100. It needs a change to `bridge/crsdk_bridge.cpp`. How exact the
  answer is isn't known.
- **A7 III over USB:** no. libgphoto2 marks Sony's date setting (0xD223) "write only", and `a7iii-gphoto2-config.txt`, read
  from the camera, has no date in it.
- **DJI:** no command for reading it is known to us, and the code we use has none.

A clip's own start time against the `recording` event's time shows how far a camera's clock is off, for every camera.

## Cameras turned off, cameras on hold

Every camera, in the snapshot, `/api/state` and each `camera` message, has:

- `enabled`: false when it is turned off. It keeps its place in the list and its setup, but multicam doesn't look for
  it or connect to it (`state.connected` is false). It is left out of `/api/record_all`, a new take's `cameras` and
  live switching, so don't count it as a camera that is missing. Left out by older versions: take that as true.
- `held`: true when it is on hold: nobody can change its settings, focus or preview quality on any screen, nor turn
  it off, edit or remove it, until it is released.

Both are kept between runs and are the same for every viewer. The snapshot's `hold_rec` says whether hold also locks
a camera's own REC button (false unless someone turns it on in Tools). `/api/record_all` always includes held cameras.

| Address | Does |
|---|---|
| `POST /api/cameras/<id>/enabled` `{"on": false}` | turns it off (or on). Can take some seconds to answer, while the camera is let go; viewers are told at once |
| `POST /api/cameras/<id>/hold` `{"on": true}` | puts it on hold (or releases it) |
| `POST /api/hold` `{"on": true}` | every camera. `{"rec": true}` locks the REC buttons of held cameras too |

A change to a camera on hold is refused with status 423 and
`{"ok": false, "held": true, "error": "Camera is on hold. Release it first (the padlock)"}`.

Turning off the live camera makes the first one left live: a `switch` like any other, with `source: "camera_off"`.
Turning one off here doesn't stop it if it is recording: it is then unsure, but nothing waits for it.

## Turned pictures

`rotation` on every camera: how far each screen turns its picture, in degrees clockwise (0, 90, 180 or 270; 0 when left
out). It is for viewing only: the camera, its recordings and the pictures multicam sends are never turned, so a page
that draws them itself has to turn them. `focus_boxes` and a `focus_point` stay in the camera's own frame.
It works on hold and during a take, and is kept between runs.

| Address | Does |
|---|---|
| `POST /api/cameras/<id>/rotation` `{"rotation": 90}` | turns one camera's picture |
| `POST /api/rotation` `{"rotation": 90}` | every camera |

## The WebSocket, `/ws`

Connect to `ws://<multicam>/ws`. The first message is a `snapshot` of everything. After that,
`camera` messages come when a camera changes, and the events below.

### Recording started or stopped

Sent as soon as the cameras have answered, after REC ALL (`source: "all"`), one camera's REC
button (`source: "camera"`) or `/api/record_all` with a `source` of its own (that `source`):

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
{"type": "take", "take": {"id": "20261221-173314", "started": {"at": "...", "ts": 1798047194215,
  "source": "piprompter"}, "ended": null, "recording": true, "switches": 0, "marks": 0}}
```

When it ends, the same message comes with `recording: false` and `ended` filled in, in the same shape
as `started`. `source` is who started (or stopped) it, as in the `recording` event, or null when
multicam wasn't asked (it was done on the camera itself, or the last camera dropped off). Takes recorded before this was added have no `source`. The snapshot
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
- `GET /api/takes/<id>.json`: one take: `{format, version, id, started, ended, cameras: [{id, name}], events: [...]}`.
  Each event has `kind` (`mark` or `switch`), `at` and `ts`, and the fields of its message.
- `GET /api/takes/<id>.csv`: the same, a row an event, with `seconds_in` (seconds since the take
  started) for lining up with the clips: `kind,at,seconds_in,camera_id,camera_name,source,countdown`.
  The first row is `start` and the last `end`, with who started and stopped it in `source`.

Takes are kept in a `takes` folder next to multicam's config (the newest 200).

### A camera's picture during a take

**Off unless turned on** (since 0.13): it slows a Raspberry Pi down. `on` in `GET /api/take_pictures` says
which, and is worth reading before offering a review with pictures. Takes already copied stay readable.

While it is on and anything records, multicam keeps a small copy of every connected camera's live picture, so a
take can be looked back at with a camera beside its sound. Pictures only, no sound. They are the
live view JPEGs as they come, never encoded again: up to 15 a second when the preview is phone-sized
(the Light preview), up to 10 when it is larger. Every time is `ts` as above, so to line one up with
a sound recording: `ts` = when the sound started + the position in it.

| Address | Gives |
|---|---|
| `GET /api/takes/<take_id>/cameras` | `{"ok": true, "take_id", "started", "ended", "recording", "cameras": [{"id", "name", "first_ts", "last_ts", "frames", "bytes"}]}`. Only cameras with pictures are listed, so an older take gives an empty list |
| `GET /api/takes/<take_id>/cameras/<camera_id>/proxy` | `{"ok": true, "take_id", "camera_id", "times": [1798047194215, ...]}`: when each picture was taken, in order. 404 if there are none |
| `GET /api/takes/<take_id>/cameras/<camera_id>/proxy/frame?ts=1798047200000` | the JPEG on screen at that moment (the nearest end, outside the take). `X-Frame-Ts` and `X-Frame-N` say which |
| `GET /api/takes/<take_id>/cameras/<camera_id>/proxy/frame?n=120` | picture number 120, counted from 0. May be cached, so better for playing |
| `GET /api/take_pictures` | the setting: `{"ok": true, "on": false, "keep_days": 7, "min_free_gb": 3, "paused": false, "used_bytes": 0}` |
| `POST /api/take_pictures` | changes `on`, `keep_days` (0: until the space is needed) or `min_free_gb` |

Pictures are written about once a second, so they can be read while the take is still going. They are
deleted after `keep_days`, and sooner, oldest first, if the disk has less than `min_free_gb` free. If
that isn't enough no more are saved (`paused`). They are in `take-pictures` next to multicam's config.
The setting is Review copies, in Tools and in Live > Cut log. A page from another address can show the pictures in an `<img>`,
but its scripts can't read the JSON (the browser stops that), so read the lists from a server.

## Live switching

For a pre-recorded show cut as it is recorded. Nothing is mixed: a cut only notes the time and
the camera, so the edit can be cut from the cameras' own full-quality files to the same choices.

The Live button in the top bar turns it on for every viewer (phones and the PiPrompter's frame
see the same live camera). The live camera is shown on the left with a red border and a LIVE
badge; on the right (below it on a phone) is the switcher: every camera in a fixed place with
its number, the countdown length, the last few cuts and **Back to grid**. To cut: tap a camera
in the switcher, press its number key (1 to 4), or with a controller move the highlight onto it
(d-pad, or LB / RB for the camera before or after) and press A. The highlight stays on that
camera after the cut. Under each camera, live or waiting, are its quick settings (ISO, shutter, aperture,
white balance, exposure compensation, focus, ⋯ for all): tap a value, or press Y. Tapping the live picture focuses there, on cameras that can; its ⋯ button opens its settings.

With a countdown set (Off, 2, 3, 5, 10 s, or any length from 0.5 to 60 s, kept between runs),
a cut happens that long after it is asked for: the camera about to go live gets an amber border
and NEXT with the seconds left, and any press or tap during the countdown cancels it.

**Auto** (next to **Me**, under the cameras) lets multicam choose the camera, in the style of AnySync's automatic cut. Under it:

- **Main camera** (the first one until another is chosen): live the longest, and most other shots go back to it.
- **How often it uses the others**, for each: Never, Rarely, Sometimes or Often. With only Rarely ones, the main camera usually stays on for another while instead. Never: only if nothing else has a picture.
- **How quickly it cuts**, in usual seconds for the main camera / the others / the shortest shot: Calm 15 / 9 / 6,
  Normal 10 / 7 / 5, Quick 6.5 / 4 / 3. One used Often stays half as long again.
- **Swing**, 0 (robotic) to 100 (human), 50 to begin with: how much shot lengths vary, how often the main camera is held twice as long,
  how loosely the next camera is drawn rather than taken in turn, how many sentence ends are let go by (up to half), and how long
  after one a cut lands (up to 0.5 seconds). Above 0 the same pattern of cameras isn't repeated while there is another choice (one used Rarely
  doesn't count).

With the prompter listening it cuts at the ends of sentences; otherwise it goes by time. It doesn't know what the script
says. While recording it only chooses cameras that record. It leaves out a camera whose slider or gimbal turns round within the
next few seconds. A tap on a camera takes over: that camera stays live for at least 15 seconds, and then Auto goes on. If the live
camera drops out, another one is live a second later.

A take notes how Auto chose, at its start and at every change, for AnySync to choose the same way:
`{"kind": "auto", "at", "ts", "on", "main": <camera id>, "pace": "normal", "swing": 50, "often": {<camera id>: "rarely"}}`.

### Messages

Every cut, on `/ws`:

```json
{"type": "switch", "camera_id": "e5f6a7b8", "camera_name": "Close", "at": "...", "ts": 1798047230100,
 "take_id": "20261221-173314", "countdown": false, "source": "page"}
```

`take_id` is null when nothing is recording (the cut is then not logged). `countdown` is true for
a cut made at the end of a countdown, and `at` is then the moment of the cut, not of the press.
`source` is `page`, `auto` (Auto chose it), `script` (a mark in the script), `pad` (LB / RB), `camera_off` (the live camera was turned off) or whatever was sent to `/api/switch`.

Inside the PiPrompter's frame, multicam's page also posts each cut to the parent window:

```json
{"type": "multicam-switch", "camera_id": "e5f6a7b8", "camera_name": "Close", "at": "...",
 "ts": 1798047230100, "countdown": false}
```

(The same cut arrives on `/ws` too: use one or the other, not both.)

The switcher's state, on `/ws` whenever it changes and as `switcher` in the snapshot:

```json
{"type": "switcher", "switcher": {"on": true, "auto": false,
  "auto_rules": {"main": "a1b2c3d4", "pace": "normal", "swing": 50, "often": {"e5f6a7b8": "sometimes"}}, "camera_id": "a1b2c3d4", "camera_name": "Wide",
  "countdown": true, "countdown_seconds": 5.0,
  "pending": {"camera_id": "e5f6a7b8", "camera_name": "Close", "cut_at": "...", "cut_ts": 1798047235100,
              "remaining_ms": 4980},
  "recent": [{"at": "...", "ts": 1798047230100, "camera_id": "a1b2c3d4", "camera_name": "Wide",
              "countdown": false}]}}
```

`pending` is null unless a countdown is running. `recent` is the last few cuts (up to 8, newest
first, since multicam started). LB and RB move multicam's highlight between the switcher's
cameras (and turn live switching on if it is off), so the prompter should pass them on as it
does today.

### HTTP

- `GET /api/switcher`: the state above.
- `POST /api/switcher` `{"on": true, "auto": true, "countdown": true, "countdown_seconds": 3}` (any of them).
  `countdown_seconds` is 0.5 to 60 (400 otherwise) and is kept in the config. How Auto chooses: `"auto_main": "a1b2c3d4"`,
  `"auto_pace": "calm" | "normal" | "quick"`, `"auto_swing": 0 to 100` and `"auto_often": {"e5f6a7b8": "never" | "rarely" | "sometimes" | "often"}` (only the
  cameras that change).
- `POST /api/switch` `{"camera_id": "e5f6a7b8"}` or `{"step": 1}` / `{"step": -1}`, optionally
  `"countdown": false` to skip the countdown for this one cut, and `"source"`. Answers
  `{"ok": true, "result": "cut" | "counting" | "cancelled" | "already", "switcher": {...}}`.
  During a countdown any `/api/switch` cancels it. An error (400) when switching is off. One exception: a `camera_id` other than
  the one Auto is counting down to is cut to, as the countdown isn't that person's.
- `POST /api/script_camera` `{"camera_id": "e5f6a7b8"}` or `{"auto": true}`: the reader got to a camera mark in the script
  (`[camera: Wide]`, `[camera: auto]`). Only counts while Auto chooses: it cuts at once, with no countdown and the source `script`, and
  Auto goes on after a shot of the usual length. `auto` lets Auto cut again at the next good moment. Answers `"result"`: `cut`,
  `already`, `auto`, or why nothing was done: `off` (Auto isn't on), `held` (a person chose the live camera in the last 15 seconds) or
  `not_now` (that camera has no picture, isn't recording while others are, or is about to turn round). From 0.32.0; 404 before.
- `POST /api/speech` `{"speaking": false, "quiet_for": 0.8}`: whether somebody is speaking, and if not, for how many seconds nobody has.
  Send it at every change, and again at least every 10 seconds, while `auto` is true: Auto then waits for a pause of 0.7 seconds.
  With a microphone for each person, `camera` is the one of whoever is talking (or talked last) and `wide` the one that shows
  everybody, both ids and both optional: Auto then follows `camera`, with `wide` for a moment in a long answer. Older versions ignore them.

In the take's log the first `switch` entry has `source: "start"`: the camera that was live as the
take started (or `"on"` when switching was turned on during a take).

The cut log (Live > Cut log) lists every take with its cuts and marks, and downloads each
as CSV or JSON.

## Captions from the prompter

Inside the PiPrompter's frame, multicam shows the prompter's live captions in a black bar under
the pictures (two lines at most, the newest words at the bottom, cleared 6 seconds after the last
message). The prompter posts them to the frame:

```js
frame.contentWindow.postMessage({type: "multicam-captions",
  phrases: [{at: 12.4, end: 14.1, text: "Welcome back to the workshop."},
            {at: 14.3, end: 16.0, text: "Today we are fitting the new bench vice"}]}, "*");
```

Newest last, a couple a second at most. Multicam shows the text of the last two phrases (`at` and
`end` are not used). Messages are taken only from the parent window, and only from its origin
(`location.ancestorOrigins`, else the referrer); they are ignored when multicam is the whole page.
Monitoring tools has a Captions On button (only inside the frame) to hide them.

The `ready` message multicam sends its parent now says what it can do, so the prompter knows it
can stop drawing its own captions:

```json
{"type": "multicam-pad", "ready": true, "version": 5, "captions": true, "switcher": true,
 "recordButton": true, "toasts": true, "theme": true, "clean": true, "focusPoint": true, "recordInClean": true}
```

## How big things are: `?view=`

The page that holds multicam in a frame says what kind of screen it is on, in the frame's address:

| Address | Sizes |
|---|---|
| `/?view=glass` | the prompter's own screen, read from metres away: the top bar as big as the prompter's pill (3.6vw), large values under the pictures |
| `/?view=remote` | a phone, tablet or computer window: the same sizes as multicam on its own, growing a little with the window |
| `/` in a frame | as `glass` (what a prompter that doesn't send it yet expects) |
| `/` on its own | as `remote` |

Only the sizes differ. The record button, captions, marks and controller work the same in both. The PIN page keeps `view`.

## Signing in from the prompter

*From 0.15.3; `GET /api/ping` then has `"grants": true`.* A device that the prompter has let in can be let into multicam
without the PIN. The PIN page stays as it is, for everything else.

From 0.19.0 this is only needed for the Pi's own screen and by a PiPrompter before 0.17.0. With both new, they share one list of
devices, so whoever is in one is in the other: [suite.md](suite.md), "One sign-in for all the apps".

1. The prompter's **server** reads multicam's host key: the file `host.key` beside multicam's config file (on the Pi
   `~/.config/multicam/host.key`), 64 characters, readable only by the user that runs multicam. It is made when
   multicam first starts. Never send the key to a page.
2. Once a person has let the device control the cameras, that server asks for a code:

   ```
   POST http://127.0.0.1:8080/api/auth/grant
   X-Multicam-Host-Key: <the key>
   {"device_id": "phone-7f3a", "device_name": "Pixel 9", "via": "wifi"}

   200 {"ok": true, "code": "…", "expires_in": 60}
   ```

   `device_id` is the prompter's own steady name for the device: up to 64 letters, digits and `_.:-`. `via` is `wifi`,
   `internet` or `kiosk` (below). For `internet`, also send `"internet_auth": true`, and only if the device signed in on the prompter's
   internet entrance: multicam takes the prompter's word for this.
3. The prompter's page hands the code to the frame, in one of two ways:
   - **A message (better):** the PIN page in the frame posts `{type: "multicam-needs-grant"}`. Answer with
     `{type: "multicam-grant", code}`, addressed to the frame's origin. If the code didn't work, the frame posts
     `{type: "multicam-grant-refused"}` and the PIN can still be typed. The page around it must have the same host name
     as the frame (another port is fine), or the message is ignored.
   - **The address:** `/?grant=<code>&view=remote`. Multicam swaps the code and sends the browser on to the address
     without it. It is hidden in multicam's own log; keep it out of the prompter's.

The browser then has a cookie of its own for a year. A code works once and for 60 seconds.

| Answer | Why |
|---|---|
| 403 | Wrong key; not asked from this computer; a forwarding header present (below); internet without `internet_auth: true` |
| 403 with `"removed": true` | A person removed this device in multicam. Ask a person again, then send `"approved_again": true` |
| 400 | `device_id`, `device_name` or `via` missing or wrong |
| 404 | No host key (a demo, a relay box, a folder that can't be written), or an older multicam |
| 409 | Phone access is turned off in multicam |
| 429 | More than 30 in a minute |

These devices are listed under *Cameras › Phones and tablets on this Wi-Fi* as "allowed in the PiPrompter", each with **Remove**, which
cuts it off at once. Changing the PIN signs them all out too, except the one that changed it, but doesn't count as removing them: the prompter may ask for a
new code. A device that came in from the internet can use the cameras but is never shown the PIN, and can't change it.

### Passing requests on

Multicam lets the computer it runs on in without a PIN: its own screen, and the prompter's server asking for itself. A
program there that passes on **someone else's** requests (a proxy, an internet entrance) must say so with any of `Forwarded`,
`X-Forwarded-For`, `X-Forwarded-Host` or `X-Real-IP`, on `/ws` and the pictures too. Multicam then treats the request as
coming from another device: it needs the cookie, whatever the header says. Without such a header multicam can't tell, and lets
it in, unless `trust_localhost` is off.

### `trust_localhost`

A line in multicam's config file, `"trust_localhost": false`. It is `true` when missing, and then nothing here applies. To
change it, stop multicam, edit the file and start it again: a running multicam writes the file itself. When it is `false`,
being on the same computer is no longer enough:

- **The prompter's server** sends `X-Multicam-Host-Key` with every request: the API, `/ws`, `/frames`, `/stream` and
  `/snapshot`. The key counts only from this computer, and never together with a forwarding header. **Never pass the key on
  in a request made for a browser.** `GET /api/ping` is still answered without it.
- **The Pi's own screen** gets in with a grant with `"via": "kiosk"`, handed to the frame like any other. That code and its
  cookie work only from this computer. The kiosk also works while phone access is off, counts as the own screen (it sees the
  PIN and the switch), has no **Remove**, and stays signed in when the PIN is changed. The page and the frame must use the
  same host name: `127.0.0.1` and `localhost` are not the same.
- Any other browser on this computer needs the PIN or a grant.
- `python -m multicam pin` reads the key file, so it keeps working for the user that runs multicam. A script that asks
  `http://127.0.0.1:8080/api/lan` without the key gets 401.

Turn it off only once the prompter sends the key and grants the kiosk. A screen that shows multicam by itself
(`scripts/kiosk.sh`, the Windows app) has nobody to grant it, so leave it on there. To go back, set it to `true`.

## Messages in the corner

"Marked", "Camera is on hold" and errors are cards in the bottom right corner, above any row of buttons there. Three at most,
newest lowest. A tap anywhere on a card closes it, as does B on a controller (or Escape) when nothing is open over the page. `ok`
and `info` go after 4 seconds, `warning` after 6, `error` stays until closed. The same message again keeps its card up longer.

A prompter that would rather show them with its own:

1. `toasts: true` in `ready` says this multicam can pass them up.
2. After `ready`, the prompter posts `{"type": "multicam-host", "toasts": true}`. Any card still up is passed up and closed. From
   the parent window only, as captions are. `false` gives them back.
3. From then on multicam draws none and posts each one:

   ```json
   {"type": "multicam-toast", "id": 7, "kind": "warning", "text": "Wide is on hold. Tap its padlock to release it"}
   ```

   `kind` is `ok`, `info`, `warning` or `error`. A repeat comes again with a new `id`: refreshing the card is up to the prompter.
4. B with nothing open in multicam then posts `{"type": "multicam-pad", "action": "toast-close"}` in place of `{"back": true}`: close
   the newest message or, when there is none, do what `back` does. In a camera's quick settings B still goes back to its picture.

Questions that need an answer (such as removing a camera) are not messages and stay in multicam.

## The theme

`theme: true` in `ready` says this multicam can take the prompter's theme. After `ready`, and whenever the theme changes, post
`{"type": "multicam-host", "theme": "midnight"}` from the parent window: `midnight`, `purple`, `dark`, `blue` or `light`. Multicam then uses
it and hides its own choice. `""`, or a name it doesn't know, gives the choice back. It can go in the same message as `toasts`.

## The clean view

Only the pictures, each with its small Turn off button, and a way to record: no top row, no settings. On each picture stay the camera's name and what needs someone: a
recording and its time, LIVE, low battery or card, on hold, not live. A tap on a picture (A on a controller) brings that
camera's controls over it for 5 seconds; a finger held on it opens the camera's settings. Each screen remembers its own
choice. Until somebody chose, phones and `?view=remote` start clean, everything else with the controls.

1. `clean: true` in `ready` says this multicam has it.
2. With every `ready`, and on each change, multicam posts both of these (each the opposite of the other):

   ```json
   {"type": "multicam-controls", "on": false}
   {"type": "multicam-clean", "on": true}
   ```

3. Left alone, multicam has a button for it in its top row, and in the clean view a small one in the top right corner.
4. A page that has its own button posts `{"type": "multicam-host", "clean": true}` after `ready` (it can go in the same message
   as `toasts` and `theme`). Multicam then hides both of its buttons and its Record all. The rest of its top row (layout, live
   switching, tools, cameras, Mark) shows with the controls only; on a phone it lies over the pictures, so they don't move.
5. That page changes it with `{"type": "multicam-set-clean", "on": true}` (or false). Multicam obeys, remembers it, and posts the
   two messages of step 2 if it changed.

All from the parent window only. Y on a controller changes it where the pictures are in a grid; in live switching Y keeps opening
the settings.

### Beside a script

A page that shows the clean view in a narrow column or strip next to something else posts `{"type": "multicam-host", "side": true}`
(and `false` when the pictures have the page to themselves). While the clean view is on, Multicam then has a slim row that turns
live switching and Auto on and off (Auto on turns live switching on too, Auto off leaves it on), and every picture has a button to that camera's settings, which stay where they always are.

Settings need more room than a row of pictures. Multicam posts `{"type": "multicam-settings", "on": true}` when a camera's settings
open and `false` when they close, so that page can make the frame larger meanwhile.

## The sound

`GET /api/sound` answers `{"sound": {"now", "peak", "clipping", "open", "missing", "state"}}`: how loud the microphone of the PiPrompter
on the same computer is, from its `GET /level`, or null where there is none. Multicam's own page draws it under its top row. Inside the
prompter's frame it doesn't: that page shows it. Asking keeps the microphone open for a few seconds, so pages ask only while looked at.

`GET /api/sound/listen` is that microphone live, passed on from the prompter's `GET /listen.pcm`: bare 16-bit mono sound, its rate in
`X-Rate`, or 404 where there is none. The Listen button beside the level plays it in the headphones of the device in front of you
(`listen.js`, the same file as in the PiPrompter). It changes nothing in what is recorded.

## Guides

`guides` of a camera, in the snapshot, `/api/state` and each `camera` message, are the lines every screen draws over its preview:
null, or `{"on", "thirds", "centre", "action", "title", "frames": ["9:16"], "own": [], "shade": 50, "lines": [{"dir": "h", "at": 33}],
"colour": "White", "width": "Thin"}`. Changed with `POST /api/cameras/{id}/guides` (or `/api/guides` for every camera)
`{"guides": {...}}`, always complete: what is left out goes back to its default. They are drawn by multicam's own page only, never
on the live pictures a prompter reads itself, and a screen can hide them for itself (Tools, or Guides).

## The record button in the frame

Inside the frame, multicam's Record all button is the prompter's own record button. Multicam starts
nothing itself: it tells the prompter, and shows what the prompter says.

1. `recordButton: true` in `ready` says this multicam has the button. Without it (0.12 and earlier) the
   prompter keeps a button of its own.
2. The prompter answers `ready`, and every change after it, with:

   ```json
   {"type": "multicam-record-state", "state": "recording", "started_at": 1798047194215, "take_label": "Take 3"}
   ```

   `state` is `idle`, `starting` or `recording`. `starting` is optional, for the time between the press and the first camera
   recording: the button says "Starting…" and never looks as if it records. Multicam 0.15.0 and earlier ignore it. `started_at` is milliseconds since 1970, for the running time (left
   out: no time shown). `take_label` is optional. Accepted from the parent window only, as captions are.
   The button stays hidden until the first of these arrives, so an older prompter never gets two buttons.
3. A press (tap, click, or A on it) posts `{"type": "multicam-pad", "action": "record", "press": true}`:
   start if idle, stop if recording. Multicam's button doesn't change until the prompter says so.
4. RT only moves the highlight to the button. Where the button isn't shown, multicam posts
   `{"type": "multicam-pad", "action": "record"}` without `press`: move to your own button, start nothing.

### In the clean view

Where multicam's own button hides its top row, a small round record button stays, low in the middle: a red ring when idle, filled
red with the running time while recording. It is the same button in another place: hidden until the first
`multicam-record-state`, showing only what that says, posting the same press, and RT goes to it. On a controller, down from the
lowest picture reaches it too.

A page that sent `clean: true` (it owns the clean view) keeps a way to start and stop of its own on screen, so there multicam shows none.

- `{"type": "multicam-host", "recordFloat": true}` shows it there too; `false` hides it everywhere.
- `{"type": "multicam-record-in-clean", "on": true}` comes from multicam each time it appears (`false`: it went).
- `recordInClean` in `ready` says beforehand whether it will be there in the clean view: true with `?view=glass` (or no `view`),
  false with `?view=remote`, whose page is expected to send `clean: true`. After a `recordFloat`, go by the message above.
- `{"type": "multicam-host", "recordBottom": 48}` keeps it that many pixels further from the bottom of the frame, for a page
  that draws something over the frame there. Not needed where the frame ends above the page's own strip.

Both can go in the same message as `toasts`, `theme` and `clean`. Multicam as a page of its own keeps its top row in the clean view,
Record all included, so there it has no second button.

### Full screen

If only the frame is full screen, the browser shows nothing of the prompter's page, its freestyle menu included. So when
Record would start something, multicam first leaves full screen, then posts the press. To stay full screen instead, the
prompter makes its own page full screen:

1. After `ready`, and on every `fullscreenchange`, post `{"type": "multicam-fullscreen-state", "on": false}` into the
   frame (`on`: whether the prompter's page is full screen). The first one tells multicam the prompter can do this.
2. Multicam's full screen button then posts `{"type": "multicam-fullscreen", "on": true}` (or false). Call
   `document.documentElement.requestFullscreen()` (or `document.exitFullscreen()`) straight from the message handler:
   the tap in the frame counts for the page around it. Make the whole page full screen, not the frame or the prompter
   part, or the menu is hidden again.
4. Alt+Enter in the frame posts `{"type": "multicam-full-key"}`, whether or not the first message was sent. Turn full
   screen on or off, for whatever page holds yours too.

## Fewer pictures a second

`/frames?...&fps=10` (WebSocket) and `/stream/<camera_id>?q=light&fps=10` (for an `<img>`) send at most
that many pictures a second of each camera, for small views on a slow machine. On an open `/frames`
the text message `fps=10` changes it, and `fps=0` takes the limit off.

## The focus point (0.15.2)

A button with a cross hair in each camera's strip, and "Focus point" under Focus in its settings, put a cross on that
camera's picture. The right stick moves it, the d-pad nudges it, A focuses there (as a tap does) and B leaves. The button
is there on the prompter's own screen (`view=glass`), and elsewhere once a controller has been used. `ready` says
`focusPoint: true`. Nothing starts it but that button.

1. A page that can lend its right stick says so, at any time after `ready`: `{"type": "multicam-host", "padStick": true}`.
   Without it the cross moves with the d-pad only, and its line of help says "D-pad".
2. Cross up: `{"type": "multicam-pad-capture", "stick": "right", "on": true}` to the parent. From then on send the stick as
   `{"type": "multicam-pad", "action": "stick", "x": 0.4, "y": -0.2}` and not as `scroll`. x is right, y is down, -1 to 1,
   0 at the edge of your dead zone. The last one counts until the next, so end with `0, 0`. Multicam sets the speed.
3. Cross gone, for whatever reason (B, RT, a tap, `leave`, the camera turned off, put on hold or gone to manual focus, the page
   hidden): the same message with `"on": false`. B only takes the cross away; no `{"back": true}` follows from that press.
   After a reload the cross is gone: count the loan as ended when `ready` arrives.
4. The parent can end it: `{"type": "multicam-pad-capture", "stick": "right", "on": false}` to multicam, which takes the cross
   away and answers as in 3.

The place sent to the camera is always in its own frame, whichever way the picture is turned.

## Controller buttons

The PiPrompter keeps View, Menu, X while recording, and both stick presses for itself. Multicam
uses:

| Button | Multicam |
|---|---|
| A | press the highlighted button. On a camera's picture: focus in the middle, and again to let go (⋯ in the strip under it opens its settings) |
| B | close the top layer (as Escape). With nothing open: close the newest message. In a camera's quick settings: back to its picture |
| D-pad, left stick | move the highlight |
| Right stick | scroll. While the focus point is up: move its cross (see "The focus point") |
| LB, RB | a camera's settings (⋯): the tab before or after. Otherwise: the camera before or after in the live switcher (A cuts to it), turning live switching on first if it is off |
| RT | straight to Record all / Stop all, closing anything open over the page (then A). In the prompter's frame, see "The record button in the frame" |
| X | mark, only while recording and only when multicam is the whole page |
| Y | into the highlighted camera's quick settings (on the grid, the live picture or a camera in the switcher), and again to come back |
| LT | free |

How the highlight moves: to the nearest control wholly in the direction pressed, and one in line
with the current control always wins over one off to the side. A camera tile counts as its
picture; the row of values and buttons under it is a row of its own. Each part of the page (top
bar, pictures, each camera's row, the switcher) remembers where you were, and coming back into
it returns there. Up from the top bar sends `{edge: "up"}`. Pop-ups wrap from bottom to top.
