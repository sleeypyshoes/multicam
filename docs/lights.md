# Studio lights

**Lights** in the top bar turns SmallRig lights on and off, and sets their brightness, warmth and (on colour lights) colour. **Save this look**
keeps how every light is set, for one project or for any, and brings it back with one tap. Every screen shows the same.

It is for SmallRig lights that work with the SmallGoGo app over Bluetooth. The computer that runs Multicam needs Bluetooth and must be near them.

## Adding a light

1. A light works with one app at a time. Close SmallGoGo, then hold RESET on the light for 5 seconds. (Removing it in the app may not free it.)
2. In Multicam: Lights, **Add a light**. Pick the light, name it and say whether it can do colour.
3. Two lights that look the same in the list: switch one off at the plug, add the other, then switch it back on.

To go back to SmallGoGo: Lights, **Set up**, **Remove**, then add it in SmallGoGo.

`python tools/ask_lights.py FOLDER` shows what your lights answer, for a kind that shows "the light didn't answer" though it obeys.
`python tools/find_lights.py` only listens, and says which lights this computer hears.

## Batteries

**Find batteries** (in Lights, **Set up**) keeps every SmallRig V-lock battery with Bluetooth that is on and close by, wherever it is plugged
in. Each shows its level, read again every 5 minutes, and every page says so once when one falls to 15% or less. Give them names to tell them apart.
It only reads, and holds a battery for a second or so each time, so SmallRig's app can still use it.

## What was tried

| Light | |
|---|---|
| RC 100C, RC 100B | Real ones, from a Windows laptop: on and off, brightness, warmth, and colour on the 100C. Each says its own model, so Multicam knows which can do colour |
| RC 120B | Another project, [Lumen](https://github.com/moorew/lumen), controls a real one the same way. Not tried with Multicam |
| A made-up light | The whole protocol, in `tests/test_lights.py` |

**Battery level is left out on purpose.** Both lights answer when asked for it, on V-lock batteries, but not with the truth: the RC 100C said
85% and 2 hours each time while its battery showed 97%, and the RC 100B left it blank at 33%.

SmallRig doesn't document this. The protocol was worked out by others: see `multicam/vendor/meshlight/NOTICE.md`.

Batteries: two real SmallRig-X99 gave 92% and 3%.

## For developers

`lights.json` (names, settings, looks) and `lights-mesh.json` (the keys of our light network) are beside `config.json`. **Without
`lights-mesh.json` every light has to be reset**, so keep it when you move to another computer.
Never copy it to a second one by hand: two computers that speak from one address confuse the lights. GORILLAGEAR Studio brings the lights
over and gives each computer an address of its own ([carry.md](carry.md)).

| | |
|---|---|
| `GET /api/lights` | `{lights, looks, doing, pretend}`, also in the `/ws` snapshot and sent as `{type: "lights"}` when it changes |
| `POST /api/lights/find` | `{found: [{key, name, signal, free}]}` |
| `POST /api/lights` | `{key, name, kind: "white" or "colour"}` |
| `POST /api/lights/{id}/state` | any of `{on, mode, brightness, kelvin, hue, saturation}` |
| `POST /api/lights/all` | `{on}` |
| `POST /api/lights/check` | asks each light how it is set |
| `PATCH`, `DELETE /api/lights/{id}` | `{name, kind}`, the kind only to put it right; `?force=1` forgets a light that can't be reached |
| `POST /api/batteries/find`, `/check` | keeps the batteries nearby; reads the ones it has. They are in `batteries` of `GET /api/lights`: `{id, name, percent, celsius, at, low, missed}` |
| `PATCH`, `DELETE /api/batteries/{id}` | `{name}` |
| `POST /api/looks` | `{name, project, replace}`; 409 if there is one of that name |
| `POST /api/looks/{id}/use`, `DELETE /api/looks/{id}` | |

A light's `status` is `ok`, `away` (not reached), `unsure` (sent, no answer) or empty (not asked since the start).
