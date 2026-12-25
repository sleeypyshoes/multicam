"""The focus point with a controller: a stand-in prompter that lends its stick, and a made-up controller where multicam is
the whole page. Start a demo with 4 cameras first:  python tests/e2e_aim.py [phone] [http://127.0.0.1:8093] [screenshot folder]"""
import sys
from playwright.sync_api import sync_playwright

ONLY = [sys.argv.pop(1)] if len(sys.argv) > 1 and not sys.argv[1].startswith("http") else []   # one of the sizes at the end
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8093"
SHOTS = sys.argv[2] if len(sys.argv) > 2 else None
bad = 0
HOST = """<body style="margin:0;background:black"><iframe id="f" style="position:fixed;inset:0;width:100%;height:100%;border:0" src="SRC"></iframe><script>
window.msgs = []; const f = document.getElementById("f"), say = (m) => f.contentWindow.postMessage(m, "*");
addEventListener("message", (e) => { if (e.source !== f.contentWindow) return; msgs.push(e.data);
  if (e.data.type === "multicam-pad" && e.data.ready && STICK) say({type: "multicam-host", padStick: true}); });
window.pad = (action, more) => say({type: "multicam-pad", action, ...more});
</script></body>"""
PAD = """window.fake = {axes: [0, 0, 0, 0], buttons: Array.from({length: 17}, () => ({pressed: false}))};
navigator.getGamepads = () => [{index: 0, ...fake}];
window.push = async (i) => { fake.buttons[i].pressed = true; await new Promise((r) => setTimeout(r, 90)); fake.buttons[i].pressed = false; await new Promise((r) => setTimeout(r, 90)); };"""
READY = "typeof state!=='undefined'&&state.cameras.length===4&&state.cameras.every(c=>c.state.connected&&c.state.touch)&&document.querySelectorAll('.tile[data-id]').length===4&&[...players.values()].filter(p=>p.bitmap).length===4"
# where the middle of the cross is on the picture, 0..1, and whether anything is wrong with how it is shown
LOOK = """(sel) => { const c = document.querySelector('#aimCross').getBoundingClientRect(), r = document.querySelector(sel).getBoundingClientRect(),
  h = document.querySelector('#aimHint'), b = h.getBoundingClientRect();
  return { u: (c.left + c.width / 2 - r.left) / r.width, v: (c.top + c.height / 2 - r.top) / r.height, hint: h.textContent, w: r.width,
    fits: h.scrollWidth <= h.clientWidth + 1 && b.left >= -1 && b.right <= innerWidth + 1 && b.bottom <= innerHeight + 1 && b.height >= 24 }; }"""
SPOT = {0: lambda u, v: (u, v), 90: lambda u, v: (v, 1 - u), 180: lambda u, v: (1 - u, 1 - v), 270: lambda u, v: (1 - v, u)}


def check(name, ok, more=""):
    global bad
    bad += not ok
    print("ok  " if ok else "FAIL", name, "" if ok else more)


def near(a, b, by=.02):
    return all(abs(x - y) < by for x, y in zip(a, b))


def reset(v):
    v.evaluate("""async () => { await api('POST', '/api/switcher', {on: false}); await api('POST', '/api/rotation', {rotation: 0});
      for (const c of state.cameras) { await api('POST', `/api/cameras/${c.id}/hold`, {on: false}).catch(() => {});
        for (const [key, value] of [['focus_mode', 'AF-C'], ['focus_reset', '1']]) await api('POST', `/api/cameras/${c.id}/setting`, {key, value}); } }""")
    v.wait_for_function("state.cameras.every(c=>c.state.touch?.available&&!c.state.touch.point&&!c.rotation&&!c.held)")


def framed(b, n, w, h, view, stick):
    pg = b.new_page(viewport=dict(width=w, height=h)); errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.route("**/host.html", lambda r: r.fulfill(content_type="text/html", body=HOST.replace("SRC", f"{BASE}/?view={view}").replace("STICK", str(stick).lower())))
    pg.set_default_timeout(6000); pg.goto(BASE + "/host.html"); pg.wait_for_timeout(700)
    v = pg.frames[1]
    try: v.wait_for_function(READY, timeout=9000)
    except Exception: print(errors, v.evaluate("[typeof state, state.cameras?.map(c=>[c.state.connected,!!c.state.touch]), document.querySelectorAll('.tile[data-id]').length, typeof players]")); raise
    v.evaluate("setClean(false)"); reset(v); pg.wait_for_timeout(400)
    ids = v.evaluate("state.cameras.map(c=>c.id)"); cam = ids[0]; sel = f'.tile[data-id="{cam}"] .pic canvas'; chip = f'.tile[data-id="{cam}"] [data-key="aim"]'

    def press(*a):
        for x in a: pg.evaluate("(a) => pad(a)", x); pg.wait_for_timeout(60)
    look = lambda s=sel: v.evaluate(LOOK, s)
    on = lambda: v.evaluate("!!aim.on")
    lent = lambda: pg.evaluate("msgs.filter(m=>m.type==='multicam-pad-capture').map(m=>m.stick+m.on)")
    shot = lambda what: SHOTS and pg.screenshot(path=f"{SHOTS}/v0152-focus-{n}-{what}.png")
    enter = lambda: (v.evaluate("(s) => document.querySelector(s).click()", chip), pg.wait_for_timeout(80))
    where = lambda: v.evaluate("document.querySelector('.pad-on')?.dataset.key||'-'")

    def tilt(x, y, by):   # the stick over until the cross has gone that far, then let go
        was = look(); pg.evaluate("([x, y]) => pad('stick', {x, y})", [x, y])
        for _ in range(60):
            pg.wait_for_timeout(50); now = look()
            if abs(now["u"] - was["u"]) + abs(now["v"] - was["v"]) > by: break
        pg.evaluate("pad('stick', {x: 0, y: 0})"); pg.wait_for_timeout(150)
    press("enter", "down"); check(f"{n}: one press down from the picture is the button", where() == "aim", where())
    way = [press("right") or where() for _ in range(2)]; press("b")   # B goes from a strip to its picture
    press("down")
    check(f"{n}: after that, down goes back to where you were", where() == way[-1] not in ("aim", "-"), (way, where())); press("left", "left")
    check(f"{n}: and back to the button", where() == "aim", where())
    check(f"{n}: nothing in a strip sticks out", v.evaluate("[...document.querySelectorAll('.tile .quick-actions, .tile .readouts')].every(e=>{const r=e.getBoundingClientRect(),t=e.closest('.tile').getBoundingClientRect();return r.left>=t.left-1&&r.right<=t.right+1&&[...e.children].every(c=>{const q=c.getBoundingClientRect();return !q.width||q.right<=t.right+1})})"))
    high = "document.querySelector('.tile .pic').getBoundingClientRect().height"
    tall, without = v.evaluate(high), v.evaluate(f"(()=>{{document.querySelectorAll('.chip.aim').forEach(e=>e.style.display='none');const h={high};document.querySelectorAll('.chip.aim').forEach(e=>e.style.display='');return h}})()")
    check(f"{n}: the button costs the pictures nothing", tall == without, (tall, without))
    shot("strip")
    before = v.evaluate("[...document.querySelectorAll('.pic')].map(e=>JSON.stringify(e.getBoundingClientRect())).join()")
    press("a"); s = look()
    check(f"{n}: A on it puts the cross in the middle", on() and near((s["u"], s["v"]), (.5, .5)), s)
    check(f"{n}: and no picture moves", before == v.evaluate("[...document.querySelectorAll('.pic')].map(e=>JSON.stringify(e.getBoundingClientRect())).join()"))
    check(f"{n}: the help fits, and says what moves it", s["fits"] and s["hint"].startswith("Stick move" if stick else "D-pad move") and "A focus" in s["hint"] and "B back" in s["hint"], s)
    check(f"{n}: the stick is asked for", lent() == ["righttrue"], lent())
    tilt(.9, -.6, .2)
    a = look(); pg.wait_for_timeout(200); c = look()
    check(f"{n}: the stick moves it that way, and it stays when let go", a["u"] > .55 and a["v"] < .47 and near((a["u"], a["v"]), (c["u"], c["v"]), .002), (a, c))
    press("left", "down"); d = look()
    check(f"{n}: the d-pad nudges it", 0 < c["u"] - d["u"] < .06 and 0 < d["v"] - c["v"] < .08, (c, d))
    shot("cross"); press("a")
    v.wait_for_function("(id)=>state.cameras.find(c=>c.id===id).state.touch.point", arg=cam)
    p = v.evaluate("(id)=>state.cameras.find(c=>c.id===id).state.touch.point", cam)
    check(f"{n}: A focuses where the cross is, and it stays", near(p, (d["u"], d["v"]), .01) and on(), (p, d))
    press("b")
    check(f"{n}: B leaves, gives the stick back, and is not passed on", not on() and lent()[-1] == "rightfalse" and not pg.evaluate("msgs.some(m=>m.back||m.action==='toast-close')"), lent())
    pg.wait_for_timeout(200)
    at = v.evaluate("document.querySelector('.pad-on')?.outerHTML.slice(0,160)||'none'"); check(f"{n}: the highlight is where it was", 'data-key="aim"' in at, at)
    for rot in (90, 180, 270):
        v.evaluate("([id,rotation])=>api('POST',`/api/cameras/${id}/rotation`,{rotation})", [cam, rot]); pg.wait_for_timeout(1500)
        v.evaluate("(id)=>api('POST',`/api/cameras/${id}/setting`,{key:'focus_reset',value:'1'})", cam); v.wait_for_function("(id)=>!state.cameras.find(c=>c.id===id).state.touch.point", arg=cam)
        enter(); tilt(.7, .5, .12); press("a")
        v.wait_for_function("(id)=>state.cameras.find(c=>c.id===id).state.touch.point", arg=cam)
        s, p = look(), v.evaluate("(id)=>state.cameras.find(c=>c.id===id).state.touch.point", cam)
        check(f"{n}: turned {rot}, right and down on the screen, and the right place on the camera", s["u"] > .52 and s["v"] > .51 and near(p, SPOT[rot](s["u"], s["v"]), .01), (s, p))
        if rot == 90: shot("turned")
        press("b")
    v.evaluate("(id)=>api('POST',`/api/cameras/${id}/rotation`,{rotation:0})", cam); pg.wait_for_timeout(1500)
    v.evaluate("(s)=>document.querySelector(s).parentElement.parentElement.classList.add('punched')", sel); enter()
    pg.evaluate("pad('stick', {x: 1, y: 1})"); pg.wait_for_timeout(2600); pg.evaluate("pad('stick', {x: 0, y: 0})"); pg.wait_for_timeout(80); s = look()
    edge = v.evaluate("(()=>{const c=aimCanvas(),r=aimRange(c.getBoundingClientRect(),c.parentElement.getBoundingClientRect());return [r.u1,r.v1]})()"); press("a"); pg.wait_for_timeout(300)
    p = v.evaluate("(id)=>state.cameras.find(c=>c.id===id).state.touch.point", cam)
    check(f"{n}: shown twice as large, it stays in what you see and focuses there", near((s["u"], s["v"]), edge, .005) and min(edge) < .8 and near(p, (s["u"], s["v"]), .01), (s, p))
    press("b"); v.evaluate("document.querySelectorAll('.punched').forEach(e=>e.classList.remove('punched'))")
    enter(); pg.evaluate("document.getElementById('f').contentWindow.postMessage({type:'multicam-pad-capture',stick:'right',on:false},'*')"); pg.wait_for_timeout(100)
    check(f"{n}: the prompter can take its stick back", not on() and v.evaluate("document.querySelector('#aimHint').classList.contains('hidden')"))
    enter(); press("leave"); check(f"{n}: it goes when the controller leaves multicam", not on() and lent()[-1] == "rightfalse")
    enter(); v.evaluate("(id)=>api('POST',`/api/cameras/${id}/setting`,{key:'focus_mode',value:'Manual'})", cam); pg.wait_for_timeout(500)
    told = lambda: v.evaluate("[...document.querySelectorAll('.toast')].map(e=>e.innerText).join('|')")
    v.evaluate("(id)=>api('POST',`/api/cameras/${id}/setting`,{key:'focus_position',value:'52000'})", cam); pg.wait_for_timeout(500)
    check(f"{n}: manual focus changes the size of no picture", before == v.evaluate("[...document.querySelectorAll('.pic')].map(e=>JSON.stringify(e.getBoundingClientRect())).join()"), v.evaluate("document.querySelector('.tile .chip.focus_mode').innerText"))
    check(f"{n}: it goes, and says why, when the camera can't any more", not on() and "manual focus" in told(), told())
    v.evaluate("while (closeNewestToast());"); enter(); check(f"{n}: and doesn't open then", not on() and "manual focus" in told(), told())
    v.evaluate("(id)=>api('POST',`/api/cameras/${id}/setting`,{key:'focus_mode',value:'AF-C'})", cam); pg.wait_for_timeout(300)
    v.evaluate("(id)=>api('POST',`/api/cameras/${id}/hold`,{on:true})", cam); pg.wait_for_timeout(300); enter()
    check(f"{n}: not on hold either", not on() and "hold" in told().lower(), told()); v.evaluate("(id)=>api('POST',`/api/cameras/${id}/hold`,{on:false})", cam); pg.wait_for_timeout(300)
    v.evaluate("(id)=>{const c=structuredClone(state.cameras.find(c=>c.id===id));c.driver='dji_osmo';c.state.touch=null;window.dji=aimLock(c)}", cam)
    check(f"{n}: a DJI says its focus is fixed", "fixed focus" in v.evaluate("dji"))
    v.evaluate("while (closeNewestToast());"); enter(); press("rt"); pg.wait_for_timeout(150); check(f"{n}: RT leaves it for Record", not on())
    if v.evaluate("phoneLook()"):   # another camera, not been in: A brings its controls, with the button ready
        v.evaluate("setClean(true)"); pg.wait_for_timeout(200); press("enter", "down" if view == "remote" else "right", "a"); pg.wait_for_timeout(250)
        if where() == "-": press("a"); pg.wait_for_timeout(250)
        check(f"{n}: in the clean view A on a picture brings the button, ready to press", where() == "aim", where()); v.evaluate("setClean(false)")
    v.evaluate("setClean(true)"); pg.wait_for_timeout(200); v.evaluate("(id)=>showControls(id)", cam); pg.wait_for_timeout(300); enter(); pg.wait_for_timeout(5600)
    check(f"{n}: in the clean view it stays while you aim", on() and look()["fits"], look()); shot("clean"); press("b"); v.evaluate("setClean(false)")
    # from the camera's settings
    v.evaluate("(id)=>{openFocus(id);openTab('x-Focus')}", cam); pg.wait_for_timeout(500)
    v.evaluate("[...document.querySelectorAll('#focus .setting')].find(b=>b.innerText.includes('Focus point')).click()"); pg.wait_for_timeout(100); press("right", "a"); pg.wait_for_timeout(300); s = look("#focusImg")
    p = v.evaluate("(id)=>state.cameras.find(c=>c.id===id).state.touch.point", cam)
    check(f"{n}: the same in its settings, on the large picture", on() and s["fits"] and near(p, (s["u"], s["v"]), .01), (s, p)); shot("settings"); press("b")
    check(f"{n}: B goes back to those settings first", not on() and v.evaluate("state.focusId") == cam); press("b"); pg.wait_for_timeout(100)
    if w >= 1000:   # a camera beside the live one: its settings, with its large picture
        v.evaluate("(id)=>api('POST','/api/switcher',{on:true,camera_id:id})", cam); pg.wait_for_timeout(900)
        v.evaluate("(id)=>document.querySelector(`.switch-item[data-cam=\"${id}\"] [data-key=aim]`).click()", ids[1]); pg.wait_for_timeout(300)
        check(f"{n}: from a small picture in the switcher, on its large one", on() and v.evaluate("aim.on.place+state.focusId") == "focus" + ids[1]); press("b", "b"); pg.wait_for_timeout(200)
        enter(); check(f"{n}: and on the live picture itself", on() and look()["fits"], look()); shot("live"); press("b"); reset(v)
    check(f"{n}: no page errors", not errors, errors); pg.close()


def alone(b):
    n = "pc"; ctx = b.new_context(viewport=dict(width=1920, height=1080)); ctx.add_init_script(PAD); pg = ctx.new_page(); errors = []
    pg.on("pageerror", lambda e: errors.append(str(e))); pg.goto(BASE); pg.wait_for_function(READY); pg.evaluate("setClean(false)"); reset(pg)
    cam = pg.evaluate("state.cameras[0].id"); sel = f'.tile[data-id="{cam}"] .pic canvas'
    check(f"{n}: no button for it without a controller", not pg.locator("[data-key=aim]").count())
    pg.evaluate("dispatchEvent(new Event('gamepadconnected'))"); pg.wait_for_timeout(200)
    check(f"{n}: one on each camera with it", pg.locator(".tile [data-key=aim]").count() == 4)
    pg.evaluate("(id)=>openAim(id,'tile')", cam); pg.evaluate("fake.axes[2]=.1"); pg.wait_for_timeout(250); s = pg.evaluate(LOOK, sel)
    check(f"{n}: a stick that is only a little off does nothing", near((s["u"], s["v"]), (.5, .5), .002), s)
    pg.evaluate("fake.axes=[0,0,-.8,.5]"); pg.wait_for_timeout(350); pg.evaluate("fake.axes=[0,0,0,0]"); pg.wait_for_timeout(100); s = pg.evaluate(LOOK, sel); pg.wait_for_timeout(150)
    check(f"{n}: the right stick moves it, and it stops when let go", s["u"] < .45 and s["v"] > .53 and near((s["u"],), (pg.evaluate(LOOK, sel)["u"],), .002), s)
    pg.evaluate("push(0)"); pg.wait_for_function("(id)=>state.cameras.find(c=>c.id===id).state.touch.point", arg=cam); p = pg.evaluate("(id)=>state.cameras.find(c=>c.id===id).state.touch.point", cam)
    check(f"{n}: A focuses there", near(p, (s["u"], s["v"]), .01), (p, s)); SHOTS and pg.screenshot(path=f"{SHOTS}/v0152-focus-{n}-cross.png")
    pg.evaluate("push(1)"); pg.wait_for_timeout(250); check(f"{n}: B leaves", not pg.evaluate("!!aim.on"))
    pg.evaluate("(id)=>openAim(id,'tile')", cam); pg.mouse.click(5, 1075); check(f"{n}: so does a click anywhere", not pg.evaluate("!!aim.on"))
    reset(pg); check(f"{n}: no page errors", not errors, errors); ctx.close()


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    which = ONLY or ["prompter-1024", "prompter-1280", "prompter-1600", "prompter-1920", "phone", "older", "pc"]
    for n, w, h, view, stick in (("prompter-1024", 1024, 600, "glass", True), ("prompter-1920", 1920, 1080, "glass", True), ("phone", 412, 740, "remote", True), ("prompter-1280", 1280, 720, "glass", True), ("prompter-1600", 1600, 900, "glass", True), ("older", 1024, 600, "glass", False)):
        if n in which: framed(b, n, w, h, view, stick)
    if "pc" in which: alone(b)
    b.close()
print(f"{bad} FAILED" if bad else "ALL PASSED")
sys.exit(bool(bad))
