# Studio lights

**Lights** in the top bar turns SmallRig lights on and off, and sets their brightness, warmth and (on colour lights) colour. **Save this look**
keeps how every light is set, for one project or for any, and brings it back with one tap. Every screen shows the same.

It is for SmallRig lights that work with the SmallGoGo app over Bluetooth. The computer that runs Multicam needs Bluetooth and must be near them.

## Adding a light

1. A light works with one app at a time. In SmallGoGo, remove the light, then close the app.
2. In Multicam: Lights, **Add a light**. Pick the light, name it and say whether it can do colour.
3. If it says that the light belongs to another app, reset the light's Bluetooth (see the light's manual).

To go back to SmallGoGo: Lights, **Set up**, **Remove**, then add it in SmallGoGo.

`python tools/find_lights.py` only listens, and says which lights this computer hears.

## What was tried

| Light | |
|---|---|
| RC 100C, RC 100B | Not tried on a real one yet |
| RC 120B | Another project, [Lumen](https://github.com/moorew/lumen), controls a real one the same way. Not tried with Multicam |
| A made-up light | The whole protocol, in `tests/test_lights.py` |

SmallRig doesn't document this. The protocol was worked out by others: see `multicam/vendor/meshlight/NOTICE.md`.

## For developers

`lights.json` (names, settings, looks) and `lights-mesh.json` (the keys of our light network) are beside `config.json`. **Without
`lights-mesh.json` every light has to be reset**, so keep it when you move to another computer, and never use it on two computers at once.

| | |
|---|---|
| `GET /api/lights` | `{lights, looks, doing, pretend}`, also in the `/ws` snapshot and sent as `{type: "lights"}` when it changes |
| `POST /api/lights/find` | `{found: [{key, name, signal, free}]}` |
| `POST /api/lights` | `{key, name, kind: "white" or "colour"}` |
| `POST /api/lights/{id}/state` | any of `{on, mode, brightness, kelvin, hue, saturation}` |
| `POST /api/lights/all` | `{on}` |
| `POST /api/lights/check` | asks each light how it is set |
| `PATCH`, `DELETE /api/lights/{id}` | `{name}`; `?force=1` forgets a light that can't be reached |
| `POST /api/looks` | `{name, project, replace}`; 409 if there is one of that name |
| `POST /api/looks/{id}/use`, `DELETE /api/looks/{id}` | |

A light's `status` is `ok`, `away` (not reached), `unsure` (sent, no answer) or empty (not asked since the start).
