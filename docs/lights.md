# Studio lights

**Room** in the top bar turns SmallRig and Aputure lights on and off, and sets their brightness, warmth and (on colour lights) colour. **Save this look**
keeps how every light is set, for one project or for any, and brings it back with one tap. Every screen shows the same.

It is for lights that work over Bluetooth with SmallRig's SmallGoGo app or Aputure's Sidus Link. The computer that runs Multicam needs Bluetooth and must be near them.

## The room

The map shows your room from above, in metres, with the lights, strips, cameras and people in it. Each light faces where it points, in its own colour.

- **Drag** anything to where it really is. Until then it has a dashed ring. The round handle turns it. The arrow keys move what's chosen.
- **Drag an empty part** to spin the room round in 3D, and use the scroll wheel to zoom. **From the side**, dragging sets heights.
- **Names** shows what everything is called. The button beside it sets the room's name and size, and adds people, cameras and other rooms.
- **Setting it up**: press the button with the room's name for its size. There you can also say in your own words where things are, and add up to 6 photos
  of the room. Then ask the AI you connected to "set up my room": it reads them and places everything, and you drag what isn't right. An AI you connect can
  see these photos. They stay on this computer, and removing one deletes it.
- **Undo on the map** takes back the last change to the map, up to 30 times. It never changes a light.
- The small cards show each light and how bright it is. Press one for its controls, and **Where it is** for height, turn, tilt, spread and group.
  It says in words what the light does there, such as "Lights the presenter from the front".
- A camera can be **put on** a person, and then goes where they go.
- With more than four things in a room, a box above the cards **finds** one by its name or its group's.
- **Areas** are places you work in, such as the desk or the table. **Add an area**, drag it by its name and press the name to change it. Press it beside
  **We're at** when you move there: the lights that light it come on, the ones that were only for the last place go off, and with live switching on, a
  camera that sees it goes live. Which lights and cameras those are comes from the map. An area can have a look or a scene of its own instead.
- **Show a look on the map** shows how a look would be, and what it would change, before anything in the room does. Then **Go to this look**, or
  **All off except this** if lights that aren't in it are on. A light's own card has **All off except this** too.
- **On the map** hides what you don't want to see there. It is still on its card.

The map is only a picture: moving a light on it doesn't move or switch the real one.

### In 3D, inside Studio

In GORILLAGEAR Studio the page starts as **3D room**, beside Map and List. Build the room you film in with Studio's 3D room builder, then pick it here: your
real lights, cameras and people stand in it, where the map has them.

- **Press a light**, or its name, for its controls. How it shines in the room follows the real one, and so does a look you are only showing.
- **Drag one**, or its name, to where it really stands. That moves it on the map too, and nothing real.
- **Press one** and the builder's buttons are on it: turn, **Point at**, **Lower**, **Raise**, **Tilt**. Arrow keys move it, Q and E turn it, R and F raise and lower it.
  All of it tells Studio where the real one is. Nothing real moves.
- **Look through**, on a camera, shows what it would see from there, with its real picture laid over that. Drag to turn and tilt, scroll to zoom, the arrows
  move it, **Real picture** says how much of the real one shows. **Lock it in** keeps it.
- The room's name at the top left picks another. Picking a room puts its whole plan down at once: each planned light, camera and person is the real one
  with the nearest name, standing where it was planned. One Undo takes that back. What nobody can tell apart is drawn faint, until you say which it is.
- Picking a room gives the map its size.
- A thing's own card says which piece of the plan it is, and can change that. **Flash** there switches a real light for a moment, so you see which it is.
- **Put it all where planned** puts everything back where the plan has it. **Save as shot** keeps the room as it really stands as a set-up of its own, named
  with the day. The plan stays as it was made.
- **Checklist** lists the plan piece by piece, with which real one each is and what stands elsewhere. Nobody has to go down it.
- **Line it up**, on a camera there, has its planned shot above its live picture, or on top of it. Move the real camera until they match, then press **It matches**.
- **Save it as a scene**, once everything is in its place, keeps the lights, gimbals, sliders and live camera as they are then.
- **Make a look of its lighting**, there too, keeps how bright and what colour the plan has each light as a look. The room shows it first; **Go to this look** changes the real ones.

The Pi's own screen has the map only, and so has Multicam by itself.

### As a list

**Map** and **List**, at the top, show the same room two ways. The list has one line for each light and device: its name, what it is doing, where
it comes from, a slider and its switch. It stays the way you left it.

- The arrow at the start of a line opens its controls under it, and points down while they are open. A group's arrow folds the whole group away.
- **Drag a line** by its name to change the order, or onto another group's heading to move it there. Under a finger, the three dots have **Move up**,
  **Move down** and **Move to** for the same.
- **A right-click**, or the three dots, has the rest: on and off, **All off except this**, taking it off the map, and removing it.
- **New group** makes a group of your own, such as "Desk". Removing a group puts what was in it back where it came with.
- **Order** sorts by name, or with what is on first, without changing your own order.

**Add a device**, beside it, is the one place to add anything: from Home Assistant, a light nearby, or an LED strip. Set up and Studio's
Settings rename, change and remove what is there, and add nothing.

### The cameras, while you change a light

The cameras' live pictures are along the top of the Room page, so that you see what a light does as you change it. They stay there while the
lights below scroll, and the map makes room for them.

- **Press a picture** to make it large, and again for all of them.
- **Cameras**, at the top right, puts them away and brings them back. It stays the way you left it.
- A screen too low for the pictures and the map together, such as the Pi's own, starts with them away.
- Up to six cameras that are on and have a picture are shown. One that isn't on the Cameras page's grid comes at ten pictures a second.

Tried with pretend cameras in a browser only, not yet on real ones.

## Adding a light

1. A light works with one app at a time. Close that app, then reset the light's Bluetooth. SmallRig: hold RESET for 5 seconds (removing it in the
   app may not free it). Aputure: MENU, BT Setting, BT Reset.
2. In Multicam: Room, **Add a device**, **Nearby**. It looks by itself, for about six seconds. Each light it finds says what it is, as far as
   the light tells: an Aputure light its BT UID, the number in its own menu, and that it does colour, and every light how well it is heard.
   Press **Add**, name it, and for a light that doesn't say, choose whether it can do colour.
3. Adding shows its three steps on every screen: connecting to the light and joining it (the long one, up to a minute), asking what it can do,
   and saving it and switching it on. The light coming on is the proof that it answers. If it fails, the form comes back with the reason and
   the name you typed.
4. Two lights that look the same in the list: switch one off at the plug, add the other, then switch it back on. A light can't be made to
   flash before it has joined.

To go back to the light's own app: Room, **Set up**, **Remove**, then add it there.

`python tools/ask_lights.py FOLDER` shows what your lights answer, for a kind that shows "the light didn't answer" though it obeys.
`python tools/find_lights.py` only listens, and says which lights this computer hears.

## Lights in Home Assistant

If you have [Home Assistant](https://www.home-assistant.io), the lights in it can sit beside your studio lights, in looks and scenes too.

1. Room, **Add a device**. Type in the address you open Home Assistant with at home.
2. In Home Assistant, press your name, then Security, then **Create token** at the bottom. Paste that key in Multicam. This is once per computer.
3. Press **Add** beside each light you want, by room. The box finds one by its name or its room, and **Lights**, **Blinds**, **Fans and air** and
   **Plugs** show one kind. A lamp on a smart plug is under Plugs and switches. **Undo** beside what you just added takes it out again.

**Only what you add is used.** Home Assistant can't limit a key to some lights, so Multicam does: it doesn't listen to anything you didn't
add, or switch it. Locks, heating and the like are never offered. The key is in `home-assistant.json` beside `config.json`. No page, log or
linked computer gets it, and it is only sent to an address on your home network. **Disconnect** deletes it here; delete the token in Home Assistant too.

**All on**, **All off** and scenes switch a plug like any light, so don't add one that a computer or a drive is on.

A light changed in Home Assistant, or at the wall, changes here too. Fades go in steps of half a second, which a Zigbee network can keep
up with, and lights that can glide between the steps. More than one computer can use the same Home Assistant.

### Blinds, fans and air conditioning

The same list offers your blinds, curtains and shutters, fans, and air conditioners. Each you add
gets a card on the Room page: a blind opens, closes, stops or goes to a height, a fan goes on and off and to a speed, and air conditioning
on and off, to a mode and a temperature. A blind is a line on its wall on the map; a fan and air conditioning aren't drawn unless you ask.

- **In a look or a scene** only when you tick it there. Nothing is ticked for you.
- **Nothing moves by itself during a recording.** A look that comes on from a script, or while a camera records, leaves blinds, fans and air
  conditioning as they are and says so. Pressing a card yourself always works.
- **Filming a part** sets them as its scene says, and when you stop filming and no camera records, the blinds go back as they were.
- A blind that never got there says so on its card.

Garage doors, gates, doors, locks and heating are never offered.

## LED strips

A strip on a [WLED](https://kno.wled.ge) controller (such as the QuinLED Dig-Quad) has more than a lamp: its effect, speed, intensity, palette, a
second and third colour, and under **More** what else the effect has, turning it round, mirroring it, holding it still, and listening to sound. **No effect** takes the effect off, and while you try several, **Cancel** goes back to the one you had.

- **From Home Assistant**: add the strip like any lamp. Multicam finds out where its controller is and talks to it directly.
- **Without it**: Room, **Add a device**, **LED strip**, and type in the controller's address.
- **Set up** also has the first and last LED of each strip, for a strip that begins or ends in the wrong place.

A controller that can't be reached is still a lamp through Home Assistant, without effects.

## The effects of an Aputure MT Pro

The tube has effects of its own, and **Effect** on its card plays them: Fire, TV, Pulsing, Colour fade, Colour cycle, three chases, Pixel fire and Rainbow, and
under **Flashing** Paparazzi, Lightning, Faulty bulb, Cop car, Party lights and Fireworks. Brightness, the light's own colour or warmth, **Speed** (or
**How often**), a second and third colour and **Turn round** change those that have them. **No effect** goes back to its plain colour. Looks, scenes,
marks in a script (`[lights: Rainbow on Tube]`) and an AI that is connected can use them too.

The tube plays an effect itself, so it goes on when Multicam is closed. Those under **Flashing** can flash more than once a second, which can harm people
with epilepsy. The light's Picker FX and Music FX aren't here.

## Moving together

**Move together** plays one slow animation on several lights, strips and lamps alike: Flicker, Travelling glow, Flowing colours, Swap colours,
Take turns or Breathe. The lights that are on take part. Say how slow, how strong and which colours, and give it a name to bring it back.
A travelling glow can be **Two, in opposite directions**, each in its own colour. **None**, or pressing the one that is on again, stops it. Looks and scenes keep the animation that is on. A lamp in it can still be turned up or down; a new effect, or off, takes it out.

Where the lights are on the map of the room is what an animation goes by: a glow runs from one light to the next as they really stand. An AI
that is connected can also make an animation of its own, step by step.

Multicam plays it, so it goes on only while Multicam runs. A strip gets a colour for each LED up to 30 times a second, and fewer if its
controller answers slowly: each picture waits until the ones before it were taken in, so none pile up. A lamp in Home Assistant gets
one a second and glides there, which a Zigbee network can keep up with. A smart plug doesn't take part.

**Looks come** says how slowly a look comes when you press it: at once, or over some seconds. **Flash once** is one burst of white on the lights that are
on, and then back to how they were. The prompter can do both at a word of the script: `[lights: Thunderstorm, 3 seconds]` and `[flash]`. There is never
more than one flash a second, as quick flashing can harm people with epilepsy.

A mark needn't name a look. It can say what the lights should do:

| | |
|---|---|
| `[lights: blue]` | a colour, on the lights that are on and can show colours. By its name (red, orange, amber, gold, yellow, lime, green, teal, turquoise, cyan, sky blue, blue, indigo, violet, purple, lavender, magenta, pink, hot pink) or as `#ff8800` |
| `[lights: warm white]` | a white: candlelight, warm white, tungsten, neutral white, daylight, cool white, or as `3200K` |
| `[lights: blue, 40%]` | how bright too. `[lights: 40%]` is only that |
| `[lights: breathe, red and blue]` | an animation, with colours if you like: flicker, travelling glow, flowing colours, swap colours, take turns, breathe, or one of your own by its name. Colours that follow stop it |
| `[lights: Candle]` | an effect of the LED strips' own |
| `[lights: off]` | |
| `[lights: purple on Shelf strip and Desk lamp]` | any of these, on the lights you name, which come on for it. The others stay as they are |
| `[lights: blue, 4 seconds]` | any of these, coming slowly. The seconds are always last |

A look, or an animation, that is called the same as one of these comes first.

When the read is over, or you stop it part way, the lights go back to how they were before its first mark. **Put it back** then brings back what
the last mark set. A light you changed by hand during the read goes back too. (This needs PiPrompter 0.46.0 or newer.)

**Put it back** undoes the last change to how the lights are set, up to 20 times. Changes to the same light within 3 seconds are one.

## Batteries

**Add a battery**, on the Room page, looks for SmallRig V-lock batteries with Bluetooth that are on and close by. Only the ones you pick are kept.
Give each a name, and say what it powers: a light, a camera, something a plug-in controls, the Pi and prompter, or nothing, for a spare. Tap one to
change that or to remove it, with Undo. On a Pi with a battery of its own, that one is
there too, only to see. One battery is on one thing, so when you put another on it, the first becomes a spare.

Each is read again every 5 minutes, and every page says so once when one falls to 15% or less, with its name and what it is on. A level from before, of
one that isn't heard now, warns of nothing. A light shows the charge of its battery on its card. It only reads, and holds a battery for a second or so each
time, so SmallRig's app can still use it.

**The battery button** (`charge.js`) is at the top of the Cameras page and of the Room page, and beside the script in the PiPrompter's remote. It
says the lowest level among the lights and whatever else is on a V-lock, not a spare's, nor one that wasn't heard lately. A press lists every battery,
the cameras' own too. Press a light there to say which battery it is on now, or that it is on the mains. Beside the script each camera's own level is
always in view as well, in the order of the pictures, also while they record. On a phone the button is in the More menu.

## What was tried

| Light | |
|---|---|
| RC 100C, RC 100B | Real ones, from a Windows laptop: on and off, brightness, warmth, and colour on the 100C. Each says its own model, so Multicam knows which can do colour |
| Aputure MT Pro | A real one, from a Windows laptop: on, blue, 5600 K and off, and it says how it is set. Its effects and pixels, and green or magenta, aren't here |
| Other Aputure and amaran lights | Not tried. The projects in `multicam/vendor/sidus/NOTICE.md` control amaran ones with the same messages |
| RC 120B | Another project, [Lumen](https://github.com/moorew/lumen), controls a real one the same way. Not tried with Multicam |
| Home Assistant 2026.12.3 | The real program with its own demo lights: finding, on and off, brightness, white, colour and fades. Not with lamps in a real home yet |
| Blinds, fans, air conditioning | Only a made-up Home Assistant (`tests/fake_home.py`). Not a real blind, fan or air conditioner yet |
| WLED 16.0.1 | Only a made-up controller (`tests/fake_wled.py`), written from WLED's own source. Not a real strip yet |
| A made-up light | The whole protocol, in `tests/test_lights.py` |

**Battery level is left out on purpose.** Both lights answer when asked for it, on V-lock batteries, but not with the truth: the RC 100C said
85% and 2 hours each time while its battery showed 97%, and the RC 100B left it blank at 33%.

Neither SmallRig nor Aputure documents this. The protocol was worked out by others: see `NOTICE.md` in `multicam/vendor/meshlight` and
`multicam/vendor/sidus`.

Batteries: two real SmallRig-X99 gave 92% and 3%.

## For developers

`lights.json` (names, settings, looks) and `lights-mesh.json` (the keys of our light network) are beside `config.json`. **Without
`lights-mesh.json` every light has to be reset**, so keep it when you move to another computer.
Never copy it to a second one by hand: two computers that speak from one address confuse the lights. GORILLAGEAR Studio brings the lights
over and gives each computer an address of its own ([carry.md](carry.md)).

| | |
|---|---|
| `GET /api/lights` | `{lights, looks, doing, progress, pretend}`, also in the `/ws` snapshot and sent as `{type: "lights"}` when it changes. While it looks for lights or adds one, `progress` is `{what, name, step, of, words, lasts}`: which step of how many, in words, and about how many seconds that step takes |
| `POST /api/lights/find` | `{found: [{key, name, signal, free}]}`. A free Aputure light also has `uid`, the BT UID in its own menu, and `kind`, what to suggest |
| `POST /api/lights` | `{key, name, kind: "white" or "colour"}` |
| `POST /api/lights/{id}/state` | any of `{on, mode, brightness, kelvin, hue, saturation}` |
| `POST /api/lights/{id}/blink` | on for a moment, or off if it is on, and back, to see which one it is. Refused while a camera records |
| `POST /api/lights/all` | `{on}`, or `{only: [ids]}`: these on, as they were last, and every other light off |
| `POST /api/lights/check` | asks each light how it is set |
| `PATCH`, `DELETE /api/lights/{id}` | `{name, kind}`, the kind only to put it right; `?force=1` forgets a light that can't be reached |
| `GET /api/lights/home` | what Home Assistant has: `{found: [{entity, name, area, kind, plug, away, added}]}` |
| `POST`, `DELETE /api/lights/home` | `{url, token}`: connects. Both are needed every time, so nobody can have a kept key sent elsewhere. Delete: forgets it, and its lights |
| `POST /api/lights/home/add` | `{entity}`: one that was found |
| `POST /api/air/{id}/state` | a blind `{open: 0 to 100}` or `{stop: true}`, a fan `{on, speed}`, air conditioning `{on, mode, temp}`. They are `air` in `GET /api/lights` |
| `PATCH`, `DELETE /api/air/{id}` | `{name}`; delete takes it off the page and leaves it in Home Assistant as it is |
| `POST /api/batteries/find` | the batteries nearby: `{found: [{key, model, percent, id}]}`, with the id of one that is ours already. Adds none |
| `POST /api/batteries` | `{key, name, powers}`: adds one that was found. `powers` is the id of a light, a camera or a plug-in's device, `pi`, or empty for a spare |
| `GET /api/batteries/pi` | the battery built into this Pi, from the PiPrompter on it: `{battery: {percent, plugged, low, minutes_left}}`, or null |
| `POST /api/batteries/check` | reads the ones it has. They are in `batteries` of `GET /api/lights`: `{id, name, powers, model, percent, celsius, at, low, missed}`. `powers` is null for one from an older version |
| `PATCH`, `DELETE /api/batteries/{id}` | `{name, powers}`, either or both. `POST /api/batteries/{id}/restore` undoes a removal |
| `POST /api/looks` | `{name, project, replace}`; 409 if there is one of that name. `{scene, name}`: the lights of a scene. With `lights`, `{id: {on, mode, brightness, ...}}`, it is of those only, set so, and nothing in the room changes |
| `POST /api/looks/{id}/use` | `{seconds, only}`: how slowly it comes, up to 60. Without it, at once. `only: true` switches off the lights that aren't in it |
| `POST /api/lights/cue` | what a mark in a script asks for: `{look: its name, or a colour or an animation as above, seconds}` or `{flash: true}`. 400 if it is none of these, or no light is on. `before`: the marks before it, when the reader didn't come past them, so that a colour on one light stands on the look it belongs with. `read`: a name for the read the mark is in (up to 64 letters); how the lights were before the first mark with that name is kept |
| `POST /api/lights/cue/end` | `{read}`: that read is over, so the lights go back to how they were before its first mark. `{back: whether anything changed}` |
| `POST /api/lights/cue/check` | `{names}`: `{unknown: {name: why}, looks, colours, animations, lights}`, which marks can't be done, and what to offer |
| `POST /api/looks/{id}/copy` | `{project}`: another of it, there or in its own project. Answers with its `id` and `name` |
| `PATCH /api/looks/{id}` | `{name, project}`, or `{again: true}`: it is how the lights are now, which answers with `undo` |
| `DELETE /api/looks/{id}` | answers with `undo`: see `/api/removed` in [scenes.md](scenes.md) |
| `GET /api/lights/{id}/effects` | what a strip can do: `{effects: [{name, labels, colours, palette, sound}], palettes, listens}`. `labels` says which of the effect's settings it uses, and what they are called |
| `POST /api/lights/{id}/strip` | `{first, last}`: its LEDs, from 1 |
| `POST /api/lights/strips` | `{url}`: the strips of a WLED controller at home. `/strips/add` `{url, seg}` adds one |
| `POST /api/lights/animate` | `{motion, lights, seconds, depth, width, colours, direction, back, both, frames}`, and with `change: true` only what changes in the one that is on |
| `POST /api/lights/still` | stops it. Each light goes back to its own colour or effect |
| `POST /api/lights/back` | as it was before the last change |
| `PUT /api/lights/places` | `{light id: [x, y]}`, or for a strip `[x, y, x, y]` from its first LED to its last. From 0 to 1, from the top left |
| `GET /api/room` | `{rooms: [{id, name, w, d, h, model}], now, groups, things, areas: [{id, room, name, x, y, w, d, look, scene, lights, cameras}], at, back}`, also in the `/ws` snapshot and sent as `{type: "room"}`. In metres: `x` from the left, `y` from the back wall, `z` up. `yaw` 0 faces the back wall, 90 the right, 180 the front; `tilt` is up from level. A thing's `says` is what a light does there, in words. `model` is the 3D room in GORILLAGEAR Studio that this one is, if any: a set-up's id, `now` (the one open in its builder) or `studio`. It is set with `POST /api/room {room: {model}}`. `match`, set the same way, is which real thing is which in its plan: `{"light:Key": a thing's id, "camera:Wide": ""}`, where `""` is not here today. Another model empties it |
| `POST /api/room` | any of `{things: {id: {x, y, z, yaw, tilt, spread, len, point_at, room, worn, shown, pic, group, name}}, room, now, add: {room, area, person, camera or group}, area: {id, name, x, y, w, d, look, scene}, remove, group, order}`: all of it or none. `point_at` is the id of a thing, `worn` that of a person. Answers with `made`, the ids of what was added |
| `POST /api/room/{id}/photos` | a JPEG of that room, up to 6 MB. `{photo: its id}`. `GET` and `DELETE /api/room/photos/{photo}` (`.jpg` for the picture). A room's `photos` are the ids, and its `about` is what the person said in words |
| `POST /api/room/areas/{id}/go` | "We're at the table now". Answers with `{name, look, scene, on, off, live, notes}`: the names of the lights that came on and went off, and the camera that is live |
| `POST /api/room/back` | the map as it was before the last change |
| `POST /api/animations` | `{name, replace}` saves the one that is on, or `animation` if it is given; 409 if there is one of that name |
| `POST /api/animations/{id}/use`, `DELETE /api/animations/{id}` | |

A strip's `state` also takes and gives `effect`: any of `{name, speed, intensity, palette, colours, reverse, mirror, freeze, grouping, spacing, c1, c2,
c3, o1, o2, o3, sound}`, in per cent where it is a number. The motions are `flicker`, `glow`, `wave`, `swap`, `seesaw`, `breathe` and `frames`:
`frames` is a list of `{seconds, lights: {light id or "*": ["#rrggbb", ...]}}`, gone through in a circle, each running into the next without stopping there. `both` is a second glow the other way: the colours are then the first glow's, the second's, and between them. Several colours on a
strip are spread along it (`multicam/animate.py`). `GET /api/lights` gives `animations`, `animation`, `places` and `back` (how many times it can be put back). `pictures` is how many a second
the strips really get, and `taken_over` in a light's `strip` says that another program on the network is sending it colours, which it shows instead.

A light's `kind` is `white`, `colour`, or from Home Assistant also `dim` (brightness only) or `switch` (on and off only), and `home` says that
it is from there. `home` beside the lights is `{linked, url, problem}`, or null in a demo, which leaves your home alone.

Home Assistant is in the app (`multicam/homeassistant.py`) and not a plug-in, because a plug-in reaches one device, and this key opens a whole house.

A light's `status` is `ok`, `away` (not reached), `unsure` (sent, no answer) or empty (not asked since the start).
