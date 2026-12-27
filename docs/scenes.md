# Scenes

A scene is the lights, where the gimbals and sliders are, and which camera is live, saved under one name. One press brings it all back.
A **look** is only the lights (docs/lights.md).

## Saving one

Set everything how you like it, then **Scenes > Save scene**. Untick lights, gimbals and sliders, or the live camera to leave them out
of it: a scene never changes what it leaves out. Every camera's picture is kept with the scene, and you can add a photo of the room.

## Going to one

The scenes are along the bottom of the page, on a computer, a tablet and a phone. With a running order from GORILLAGEAR Studio its parts are
there too, with **Next**. A part with no scene changes nothing.

1. The lights fade, and every camera that isn't live moves.
2. The scene's camera goes live once it is still.
3. The camera that was live moves last.

When the same camera is live before and after, and has to move, Multicam does what is chosen under Kit > Set up: ask, go to another
camera meanwhile, don't allow it, or just move it. **Stop** stops the lights and everything that moves. A light or a device that somebody changes by hand on the way is left alone.

If something doesn't answer, the rest still goes, and the page says what didn't.

## Get ready

For the day of the shoot. It goes to the first scene, lists what is connected, and lays each camera's saved picture over the one it has now.
Multicam can't tell that a tripod has been moved: that is for you to see. Move the tripod back, or turn the gimbal until the
pictures line up and press **Keep it like this**, which can shift the other scenes by as much.

## Files

Beside the config: `scenes.json`, and the pictures in `scenes/`. They stay on this computer.

## Messages

`GET /api/scenes` and the `scenes` message on `/ws` give `scenes`, `order` (the running order), `now`, `going` (`id`, and `phase`: `first` or `last`), `notes` (what didn't go right) and `stopped`.

| | |
|---|---|
| `POST /api/scenes` | `{name, project, lights, kit, live, seconds}`: how everything is now. With `id`, over that scene |
| `POST /api/scenes/{id}/go` | go to it. 409 with `live`: ask, answer with `/api/kit/live`, and try again |
| `POST /api/scenes/stop` | stop |
| `PATCH`, `DELETE /api/scenes/{id}` | change it (`name`, `project`, `seconds`, `plays`: the id of a move it starts, or empty), remove it |
| `POST /api/scenes/{id}/line_up` | `{device, others}`: where it is now is right. `others`: shift the other scenes by as much |
| `GET /api/scenes/{id}/pictures/{camera or room}.jpg`, `POST /api/scenes/{id}/room` | its pictures, and a new photo of the room |
| `PUT /api/scenes/order` | from Studio: `{project, name, parts: [{id, name, scene, scene_name}], part}`. A part can have `look` and `look_name` in place of a scene |
| `POST /api/scenes/part` | `{part, tell}`: this part is filmed now. `tell: false` is for Studio, which knows. If the live camera has to move, that answers `asks` with its name, and nothing moves |

## Tried so far

With pretend lights, a pretend gimbal and slider and made-up cameras, in a browser at computer, Raspberry Pi and phone sizes
(`tests/e2e_scenes.py`). Not yet with real ones. One thing to find out: whether a gimbal counts from the same place after it
has been off. If not, Get ready is where to put that right.
