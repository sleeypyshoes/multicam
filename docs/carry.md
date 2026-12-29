# One set-up on more than one computer

Set up your cameras, lights, sliders, gimbals and scenes once. With [GORILLAGEAR Studio](https://github.com/sleeypyshoes/gorillagear-studio)
on two linked computers, **Use them here** brings them to the one you are at, and the other lets go of them. Without Studio, or with one
computer, nothing is different.

One computer uses them at a time, because most cameras, lights and gimbals only listen to one. While another one does, this page says
which, and changing them here is refused. It never happens in the middle of a recording.

## What comes along

| Comes along | Stays |
|---|---|
| Cameras, with their names, order, turned pictures and passwords | Cameras on a USB cable, and the computer's own |
| Lights, looks and batteries | Preview quality, and files a camera's settings name |
| Sliders and gimbals, their moves and places | Whether a plug-in is switched on: agreed to on each computer |
| Scenes with their pictures, live switching, LUTs | Phone access, the PIN, windows |

A Mac, iPhone or iPad gives every Bluetooth device an address of its own. A device that was found on another kind of computer comes
along without one, and you are told to find it once. After that each remembers its own.

If both computers have a set-up already, they are put together. Where both know the same camera, device or light, the one you bring over
decides. Something removed on one is removed on the other. What was here before is kept in `before-carry`, beside `config.json`, until the next time.

Home Assistant's lights come along, but its access key doesn't: connect it once on each computer, or tick Accounts and keys in Studio's
**Copy my setup**, which asks for a yes on the computer it comes from.

Lights of two different light networks can't be put together: those that can't come along are named.

## For developers

`multicam/carry.py`. Studio writes `cameras-used.json` in the shared folder: `{here, name, turn, given, late, asks}`. Multicam reads `here`,
`name` and `given`, every two seconds or when asked to settle. `given` is the set-up of this computer that arrived on the other; only then is
something missing there taken for removed.

| | |
|---|---|
| `POST /api/setup/here` | `{force}`: what the button does. Answers `{ok}`, with `ask` if a person has to say yes first |
| `POST /api/setup/settle` | `cameras-used.json` changed. `{settled}` |
| `POST /api/setup/give` | everything, **with passwords and the lights' keys** |
| `POST /api/setup/take` | `{setup, mine_first}`. Answers `{notes}`: what is left for a person to do |
| `GET /api/setup/files`, `GET` and `POST /api/setup/file` | the pictures and LUTs, one at a time |
| `POST /api/setup/remember`, `POST /api/setup/back` | keep this set-up in `before-copy`, and put it back as it was. Copy my setup in Studio uses both |
| `POST /api/setup/accounts/give`, `POST /api/setup/accounts/take` | `{home: {url, token}}`, **with the key**, or `{home: null}`: none, or delete it here |

All but the first only answer this computer itself. While another computer uses them, a change to them answers 409 with `elsewhere: true`.

**The lights' keys.** A light only takes a message with a higher number than the last one from the same address. So each computer gets an
address (0x7000 to 0x7EFF) and a count of its own in the same light network. `machines` in `lights-mesh.json` lists them.

**Tried** with pretend cameras, a pretend slider and gimbal, and made-up lights that speak the real protocol: `tests/test_carry.py`, and
`tests/e2e_carry.py` with two Studios. Not tried with real lights, cameras or gimbals, nor between two real computers.
