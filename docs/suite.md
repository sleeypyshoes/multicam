# Multicam in the GORILLAGEAR Studio suite

Multicam works on its own. When other apps of the suite are on the same computer, they can find it, see what it can do and use it. This is
contract version 1. The messages themselves are in [prompter.md](prompter.md).

## The manifest

`suite-app.json` says what multicam is. It is in the repo's top folder, and a copy is in the app (`multicam/suite-app.json`; a test keeps the
two the same). `GET /api/suite` returns it as it holds on that computer. That needs the PIN, like everything but the ping.

| field | |
|---|---|
| `suite` | the contract's version: 1 |
| `id` | `multicam`. It never changes |
| `kind` | `app` |
| `api` | the version of multicam's own messages (prompter.md, "Which version of this") |
| `serves` | the usual port and page. The real port is in the running file |
| `provides` | what it can do, each with its version: see below |
| `uses` | empty: multicam needs no other app |
| `updates` | `self`: multicam updates itself. `piprompter` on a Raspberry Pi where the PiPrompter is installed (its file is in `apps/`) |
| `runs_on` | what it is released for: `pi` and `windows`. `mac` is added when there is a Mac app |
| `version` | the app's version (only in `/api/suite` and the installed file) |

Ignore fields you don't know.

| ability | |
|---|---|
| `record.all` 1 | `POST /api/record_all` |
| `switch.live` 1 | `/api/switcher` and `/api/switch`: which camera is live |
| `take.log` 1 | `GET /api/takes` and `GET /api/takes/<id>.json`: each take's cuts and marks |
| `view.frame` 1 | multicam's page in a frame, with its `ready` message |

## Is it running?

Ask `GET /api/ping`. It answers without the PIN:

```json
{"app": "multicam-viewer", "version": "0.21.1", "api": 7, "pid": 1062, "grants": true,
 "id": "multicam", "kind": "app", "suite": 1, "machine": "pi", "busy": ["recording"], "unsure": [], "ts": 1798137889687}
```

- `busy` (from 0.16.1) says what must not be disturbed: `["recording"]` or an empty list. Ask before heavy work and every few seconds during it, and
  pause while it isn't empty. It is there from the moment a start is asked for until the last camera has stopped, whoever started it, on the camera
  too. A camera that drops out while it records still counts for 10 minutes, because it goes on recording. After that nothing waits for it.
- `unsure` (from 0.17.0) is `["recording"]` while a camera may be recording and nobody can tell: it dropped out while recording, or it can't say
  and has passed its time limit (29 minutes on the A7 III). It stays after `busy` has let go, until the camera is back and says how it is, is
  removed, or a person says that it has stopped. So an empty `busy` with `unsure` means "carry on", never "everything has stopped": say so if you
  show it.

- `ts` is the computer's clock as it answers, in ms since 1970, for working out how far two clocks are apart.
- `machine` is `pi`, `windows`, `mac` or `linux`.
- `pid` is left out for a device that hasn't signed in.
- With phone access off, other devices get 403 here too. This computer always gets an answer.

## The shared folder

| | |
|---|---|
| Windows | `%LOCALAPPDATA%\GorillaGear\Studio\` |
| Mac | `~/Library/Application Support/GorillaGear/Studio/` |
| Raspberry Pi, Linux | `~/.local/share/gorillagear/studio/` |

- **`apps/multicam.json`**: the manifest, with `installed_at` and `launch`. `launch` is the program and its arguments, as a list. It is empty where
  multicam runs as a service: there is nothing to start, so ping it. Written at every start of the Windows app and of the Pi's service, and
  removed by the Windows uninstaller. A copy run from source doesn't write it.
- **`running/multicam.json`**: `{"port": 8080, "pid": 1062}`, from when multicam answers until it closes.

- Multicam also reads `plugins/`, `switches.json` and `kit_runner` in `apps/hub.json`, which Studio writes: see [kit.md](kit.md).

Every app changes a shared file the same way: it holds a lock on `<file>.lock` beside it (`multicam.json.lock`) while it reads, writes or removes the
file, and writes in one step (a temporary file, then a rename). The lock is `fcntl.flock`, exclusive, on the Pi and the Mac (`fcntl.lockf` doesn't see
the others), and `msvcrt.locking` on the first byte on Windows. The `.lock` files stay. Only reading a file needs no lock. Multicam waits up to 3
seconds, then leaves the file as it is and says so in its log. Use `locked()` in `multicam/suite.py` for any new shared file.

A file left behind proves nothing (a power cut, a crash), so always ping before relying on one. Demos write neither file. If the folder can't be
written, multicam runs as usual.

For tests, `GORILLAGEAR_STUDIO_DIR` names another folder. A second copy (`MULTICAM_INSTANCE`) writes nothing without it.

## The window

Multicam opens in a normal window that remembers its size, on Windows, a Mac, a Raspberry Pi and other Linux computers. On Windows it is a window
of its own and remembers its place and screen too. Elsewhere it is a Chrome, Edge or Chromium window without the browser's bars.

- `--window` opens it in a normal window, `--fullscreen` fills the screen: `"Multicam Viewer.exe" --fullscreen`, or `python -m multicam --window`.
- F11 or the button in the top row makes it full screen. The same again goes back, and so does Esc once nothing else is open. On a Mac, F11 belongs
  to the Mac itself: use the button, or Ctrl+Cmd+F.
- If it is already running, a second start brings that window back, full screen or not if one of the two was given. Outside Windows the open window
  closes and opens again.

On a Pi, Multicam runs as a service, and `scripts/kiosk.sh` shows it on the Pi's own screen: alone it is full screen for good, with `--fullscreen` it
can be made a window, with `--window` it starts as one. The last two have their own browser profile, so they ask for their own settings once.

## Take files

A take file starts with `"format": "take", "version": 1`. A file without them is from before 0.16 and is read the same. A file with a higher
version was made by a newer multicam: it is listed with "Made by a newer version, please update", asking for it gives 409, and it is never
changed or deleted.

## Other websites are refused

A web page can send requests to any address its visitor can reach, multicam's included. So commands (anything but GET) and `/ws` and the other
sockets are refused with 403 when the browser says (`Origin`) that they come from another host name than the one multicam was opened on. Another
port of the same host is fine: that is how the PiPrompter's page works. `127.0.0.1` and `localhost` count as one. A program's own requests have no
`Origin` and aren't affected. A proxy in front should pass on `X-Forwarded-Host`. The PiPrompter's server must not pass on a browser's
`Origin` when that names a different host.

## Names this computer answers to

A website can point its own name at `127.0.0.1` or a private address, and its page would then pass for ours. So multicam looks at the name the
browser asked for (`Host`) and answers 421 unless it is an IP address, `localhost`, this computer's name, or that name with a local ending
(`.local`, `.lan`, `.home`, `.home.arpa`, `.internal`, `.localdomain`). A request counts as coming from this computer, without a PIN, only when
the name is `127.0.0.1`, `[::1]` or `localhost`. For any other name, such as one from Tailscale or a tunnel, add it to config.json and start
multicam again:

```json
"allowed_hosts": ["my-pi.example.ts.net"]
```

## Wrong PINs

Five wrong PINs a minute from one address, and 20 in 10 minutes from all addresses together. After those 20 nobody new gets in with the PIN for 10
minutes, not even with the right one. Every signed-in screen says so (`{"type": "pin_locked", "seconds": 600}` on `/ws`), and Cameras shows it.
Signed-in devices, the computer itself and grants from the PiPrompter carry on. Changing the PIN ends the wait.

## One sign-in for all the apps

*From 0.19.0, with PiPrompter 0.17.0 and the hub 0.3.4.* A device let in by one app on a computer is let in by all of them, and one removed anywhere is
out everywhere within a second or so. Two files in the shared folder, readable only by the user, hold it (`multicam/signin.py`):

| File | What's in it |
|---|---|
| `pin.json` | `{"version": 1, "pin": "…", "set_at": 1798137889687}`. Readable text, because a signed-in screen shows it |
| `devices.json` | `{"version": 1, "devices": […], "removed": […]}`. Each device has `id`, `name`, `token_sha256`, `via` (`pin`, `allowed`, `ssh` or `internet`), `added` and `seen` |

- The device keeps a random key in the cookie `gg_device` (HttpOnly, SameSite=Lax). A cookie counts for every port of a host name, so all the apps get
  it. The file has only its SHA-256, so the file lets nobody in. There is no signing key.
- Change either file only while holding a lock on `<file>.lock`, then put the new one in its place in one step.
- One device can have more than one line with the same `id`. **Remove** takes them all.
- A new PIN empties the list, except for the device that changed it.
- A list that is missing or can't be read lets nobody in, and only a person at the computer itself, or over SSH, starts a new one.
- PiPrompter's internet entrance is not part of this. It has its own PIN and its own cookie, and a device let in at home isn't in there.
- What isn't shared: the Pi's own screen (`via: kiosk`), which stays in multicam's config file, and the keys of phone cameras, which stay with PiPrompter.

The first start of 0.19.0 moves multicam's own PIN and devices there, once. If another app has set a PIN already, that one stays. A phone that typed the
PIN before then stays in for 30 days, and gets its own line the next time it opens multicam's page. That ends sooner if any device is removed or the PIN is
changed, because all those phones had the same cookie. Multicam's config file keeps a copy for an older version, should one be put back.

The PIN page offers **Ask to come in instead** while a PiPrompter on the same computer says in its ping where that is (`let_in`).

## The PIN switch

*From 0.20.0, with PiPrompter 0.19.0 and the hub 0.3.4.* `security.json`, `{"version": 1, "pin_required": false}`, says for every app whether a device has to be
let in at all. No file means that nobody has chosen, and one that can't be read or is from a newer app counts as yes: multicam then asks.

- **Off for a new computer.** The first app to start writes `false`, before anything else, only if there is no `security.json` and nothing that an app with
  a PIN leaves: `pin.json`, `devices.json`, `apps/piprompter.json`, `apps/multicam.json`, or either app's settings. An update never opens a computer
  that asked. The hub and AnySync are no such sign, as they never had a PIN. An installer that writes settings before the first start must write
  `security.json` first, on a new computer only.
- **Off, whoever is on the same network is in**: a private address (10, 172.16 to 172.31, 192.168, 169.254, and IPv6's local ones), not Tailscale's or
  one of the internet, and not a request that a program passed on (`X-Forwarded-For` and the like). Those need to be let in as before. With
  `trust_localhost` off, so does this computer itself. Other websites stay refused, and the page can't be shown in another website's frame.
- **Who may turn it**, either way: the computer itself, SSH, and a device that was let in at home. The same goes for seeing or changing the PIN and the
  list. A device that is only on the network can't, or it could shut the others out.
- **On again**, whoever is on the list stays in and all others are cut off. If there is no PIN yet, one is made.
- "Phones and tablets" in multicam is something else: it says whether multicam is on the network at all, and is still off to begin with.
- PiPrompter's internet entrance always asks for its own PIN.

In the page: `POST /api/lan {"needed": false}`, and `needed` in its answer. Over SSH: `python -m multicam pin --not-needed` or `--needed`.

## Agreed or proposed, not built

- **`machine` in the ping** becomes the computer's name, and `machine_kind` what it is. Today `machine` is the kind.
- Finding other computers' apps on the network (mDNS), and the Mac app.
