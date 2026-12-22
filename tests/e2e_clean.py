"""The clean view on a computer, the prompter and a phone. Needs a browser, so it's not part of the pytest run:

    python -m multicam --demo 4 --port 8124
    python tests/e2e_clean.py http://127.0.0.1:8124 <screenshot folder>
"""
import os, sys
from playwright.sync_api import sync_playwright
BASE, OUT = sys.argv[1], sys.argv[2]
SCENE = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "scene.js"), encoding="utf-8").read().split("\n", 1)[1]
HOST = """<body style="margin:0;background:#0C0B14"><script>window.got=[];addEventListener('message',e=>got.push(e.data));
const q=new URLSearchParams(location.search);document.write('<iframe style="position:fixed;inset:0;width:100%%;height:100%%;border:0" src="%s/?view=glass"></iframe>')</script></body>""" % BASE
# one of each thing the clean view must keep: a recording, low battery and card, hold, a frozen picture
FAKE = """() => { const c = state.cameras; const f = fillTile; fillTile = (t, cam) => { const s = cam.state;
   if (cam === state.cameras[0]) { s.recording = true; state.recStart[cam.id] ??= Date.now() - 754000; }
   if (cam === state.cameras[1]) { s.battery = 11; s.storage = { ...s.storage, level: 'ok' }; }
   if (cam === state.cameras[2]) cam.held = true;
   return f(t, cam); };
   state.cameras.forEach((x, i) => { x.name = ['Sony A7 IV', 'Sony A7 III', 'Osmo Nano', 'Phone'][i]; }); state.cameras.forEach(updateCamera); }"""
RECTS = "JSON.stringify([...document.querySelectorAll('.tile,.tile .pic canvas')].map(e=>{const r=e.getBoundingClientRect();return [r.x,r.y,r.width,r.height].map(Math.round)}))"
TILES = "JSON.stringify([...document.querySelectorAll('.tile')].map(e=>{const r=e.getBoundingClientRect();return [r.x,r.y,r.width,r.height].map(Math.round)}))"
SIZE = "(()=>{const r=document.querySelector('.tile .pic canvas').getBoundingClientRect();return [r.width,r.height].map(Math.round)})()"
OVER = """(()=>{const vis=[...document.querySelectorAll('.tile .badge,.tile .focus-reset,#cleanFloat,.tile.ctl .bottom .readouts,.tile.ctl .bottom .quick-actions,.pane-head .btn')].filter(e=>e.checkVisibility({checkVisibilityCSS:true})).map(e=>[e.className||e.id,e.getBoundingClientRect()]);
 const bad=[];for(let i=0;i<vis.length;i++)for(let j=i+1;j<vis.length;j++){const a=vis[i][1],b=vis[j][1];if(a.left<b.right-1&&b.left<a.right-1&&a.top<b.bottom-1&&b.top<a.bottom-1)bad.push([vis[i][0],vis[j][0]])}return bad})()"""
bad = 0
def check(name, ok, more=""):
    global bad; bad += not ok; print("ok  " if ok else "FAIL", name, "" if ok else more)
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    for kind, w, h, theme in (("pc", 1600, 900, "midnight"), ("pc", 1600, 900, "light"), ("glass", 1920, 1080, "midnight"), ("glass-small", 1024, 600, "midnight"), ("glass", 1920, 1080, "light")):
        tag = kind + ("-light" if theme == "light" else ""); frame = kind != "pc"
        pg = b.new_page(viewport=dict(width=w, height=h), device_scale_factor=1.5)
        errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.add_init_script(f"localStorage.setItem('multicam.theme','{theme}')")
        if frame:
            pg.route("**/host.html", lambda r: r.fulfill(content_type="text/html", body=HOST)); pg.goto(BASE + "/host.html"); pg.wait_for_timeout(700); v = pg.frames[1]
        else: pg.goto(BASE); v = pg.main_frame
        v.wait_for_function("typeof state!=='undefined'&&state.cameras.length&&[...players.values()].filter(p=>p.bitmap).length===state.cameras.length")
        v.evaluate(SCENE); v.evaluate(FAKE); pg.wait_for_timeout(700)
        shot = lambda n: pg.screenshot(path=f"{OUT}/v015-clean-{tag}-{n}.png")
        shot("1-controls"); tiles, size = v.evaluate(TILES), v.evaluate(SIZE)
        if frame: v.evaluate("setClean(true)")
        else: pg.click("#cleanBtn")
        pg.wait_for_timeout(500); shot("2-clean"); size2 = v.evaluate(SIZE); print(f"     {tag}: a picture goes from {size} to {size2}")
        rec = v.evaluate("[...document.querySelectorAll('.tile .badge')].filter(e=>e.checkVisibility()).map(e=>e.className.replace('badge ','')+':'+e.textContent)")
        check(f"{tag}: only names and what needs attention", sorted(x.split(":")[0].split()[0] for x in rec) == sorted(["name"] * 4 + ["rec", "batt", "held"] + (["card"] * 2)), rec)
        check(f"{tag}: nothing overlaps", not v.evaluate(OVER), v.evaluate(OVER))
        before = v.evaluate(RECTS)
        v.locator(".tile").nth(1).locator(".pic").click(); pg.wait_for_timeout(400); shot("3-one-camera")
        check(f"{tag}: a tap brings only that camera's controls", v.evaluate("[...document.querySelectorAll('.tile.ctl')].map(t=>t.dataset.id)") == [v.evaluate("state.cameras[1].id")])
        check(f"{tag}: and nothing moves", v.evaluate(RECTS) == before)
        check(f"{tag}: nothing overlaps with them open", not v.evaluate(OVER), v.evaluate(OVER))
        if kind == "pc" and theme == "midnight":
            check("the first tap didn't focus", v.evaluate("tapMarks.size") == 0)
            v.locator(".tile").nth(1).locator(".pic").click(position=dict(x=300, y=150)); check("the second does", v.evaluate("tapMarks.size") == 1)
            v.locator(".tile.ctl .q.iso").click(); pg.wait_for_timeout(5600); check("they stay while a value is being chosen", v.evaluate("!!clean.cam&&!!state.quick"))
            pg.keyboard.press("Escape"); pg.wait_for_timeout(300); v.evaluate("keepControls()"); pg.wait_for_timeout(5300); check("and go by themselves after 5 s", v.evaluate("!clean.cam"))
            v.locator(".tile").nth(0).locator(".pic").click(); v.locator(".tile").nth(3).locator(".pic").click(); check("another picture: they move there", v.evaluate("clean.cam===state.cameras[3].id")); pg.keyboard.press("Escape"); check("Esc hides them", v.evaluate("!clean.cam"))
            pg.reload(); v.wait_for_function("typeof state!=='undefined'&&state.cameras.length"); check("the clean view is remembered", v.evaluate("document.documentElement.classList.contains('clean')"))
            pg.click("#cleanBtn"); pg.wait_for_timeout(400); check("back to controls: same tiles", v.evaluate(TILES) == tiles)
        if kind == "glass" and theme == "midnight":
            got = pg.evaluate("got.filter(m=>/^multicam-(clean|controls)$/.test(m.type)).map(m=>[m.type,m.on])")
            check("the prompter is told, at the start and on the change", got[:2] == [["multicam-controls", True], ["multicam-clean", False]] and got[-2:] == [["multicam-controls", False], ["multicam-clean", True]] and len(got) == 4, got)
            pad = lambda a: (pg.evaluate("a=>frames[0].postMessage({type:'multicam-pad',action:a},'*')", a), pg.wait_for_timeout(250))
            v.evaluate("hideControls()"); pad("enter"); pad("a"); check("A: into that camera's controls", v.evaluate("!!document.querySelector('.tile.ctl .bottom .pad-on')"))
            pad("b"); check("B: back to the picture, controls gone", v.evaluate("!clean.cam&&document.querySelector('.pad-on').classList.contains('tile')"))
            pad("y"); check("Y: controls for all", v.evaluate("!clean.on")); pad("down"); check("down still reaches the settings", v.evaluate("!!document.querySelector('.bottom .pad-on')")); pad("y"); check("Y: clean again", v.evaluate("clean.on&&document.querySelector('.pad-on').classList.contains('tile')"))
            v.evaluate("toggleLive()"); pg.wait_for_timeout(900); shot("4-live-switching"); check("live switching: nothing overlaps", not v.evaluate(OVER), v.evaluate(OVER))
            on = v.evaluate("clean.on"); pad("y"); check("Y in live switching leaves the clean view alone", v.evaluate("clean.on") == on)
            check("and brings that camera's settings up", v.evaluate("document.querySelector('.pad-on').closest('.card-strip, .bottom')?.checkVisibility({checkVisibilityCSS:true})")); pg.wait_for_timeout(200); shot("5-live-switching-settings"); pad("y"); check("Y again puts them away", v.evaluate("!clean.cam")); v.evaluate("toggleLive()"); pg.wait_for_timeout(300)
        check(f"{tag}: no page errors", not errors, errors); pg.close()
    # the phone, in a stand-in for the remote, which owns the button
    REMOTE = HOST.replace("inset:0;width:100%;height:100%", "left:0;top:51px;width:100%;height:calc(100% - 171px)").replace("view=glass", "view=remote").replace("<script>", """<div style="height:51px;box-sizing:border-box;border-bottom:1px solid #262338;display:flex;align-items:center;justify-content:space-between;padding:0 12px;color:#A9A6C4;font:14px sans-serif"><span>stand-in for the remote</span><span>&#128065;</span></div><div style="position:fixed;bottom:0;height:119px;width:100%;background:#141220;border-top:1px solid #262338"></div><script>addEventListener('message',e=>{if(e.data.ready)e.source.postMessage({type:'multicam-host',clean:true},'*')});""", 1)
    for theme in ("midnight", "light"):
        pg = b.new_page(viewport=dict(width=412, height=860), device_scale_factor=2, has_touch=True); tag = "phone" + ("-light" if theme == "light" else ""); errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.add_init_script(f"localStorage.setItem('multicam.theme','{theme}')")
        pg.route("**/host.html", lambda r: r.fulfill(content_type="text/html", body=REMOTE)); pg.goto(BASE + "/host.html"); pg.wait_for_timeout(700); v = pg.frames[1]
        v.wait_for_function("typeof state!=='undefined'&&state.cameras.length&&[...players.values()].filter(p=>p.bitmap).length===state.cameras.length")
        v.evaluate(SCENE); v.evaluate(FAKE); pg.wait_for_timeout(500); shot = lambda n: pg.screenshot(path=f"{OUT}/v015-clean-{tag}-{n}.png")
        check(f"{tag}: no top row or floating button of ours", not v.evaluate("document.querySelector('.topbar').checkVisibility()||document.querySelector('#cleanFloat').checkVisibility()"))
        shot("1-controls"); one = v.evaluate(RECTS); PH = OVER.replace(".tile.ctl .bottom", ".tile .bottom")
        check(f"{tag}: controls: nothing overlaps", not v.evaluate(PH), v.evaluate(PH))
        wide = v.evaluate("[...document.querySelectorAll('.readouts,.quick-actions')].filter(e=>e.scrollWidth>e.clientWidth+1).length"); check(f"{tag}: the values fit", not wide, wide)
        pg.evaluate("frames[0].postMessage({type:'multicam-set-clean',on:true},'*')"); pg.wait_for_timeout(500); shot("2-clean")
        check(f"{tag}: clean from the remote's button, told back", v.evaluate("clean.on") and pg.evaluate("got.filter(m=>m.type==='multicam-clean').pop().on"))
        check(f"{tag}: the same places with controls on and off", v.evaluate(RECTS) == one); print("     picture", v.evaluate(SIZE))
        v.locator(".tile").nth(1).locator(".pic").click(); pg.wait_for_timeout(400); shot("3-one-camera"); check(f"{tag}: one camera's controls, nothing overlaps", not v.evaluate(PH), v.evaluate(PH))
        check(f"{tag}: and nothing moves", v.evaluate(RECTS) == one); v.evaluate("hideControls()")
        if theme == "midnight":
            v.evaluate("{const c=state.cameras[2];const f=updateCamera;c.state={...c.state,connected:false};updateCamera(c)}"); pg.wait_for_timeout(300); check("one that drops out keeps its place", v.evaluate("document.querySelectorAll('.tile').length") == 4)
            v.evaluate("{everSeen.clear();const c=state.cameras[3];updateCamera=()=>{};state.ws.onmessage=null;c.state={...c.state,connected:false,has_frame:false};state.cameras[2].state.connected=true;renderGrid();drawAllNow()}"); shot("4-one-never-connected")
            check("one that never connected is a slim row", v.evaluate("[document.querySelectorAll('.tile').length,document.querySelectorAll('.off-tile').length]") == [3, 1]); print("     picture", v.evaluate(SIZE))
            v.evaluate("state.ws.close()"); pg.wait_for_timeout(200)
        check(f"{tag}: no page errors", not errors, errors); pg.close()
    # which screens start clean, and a finger held on a picture
    for name, w, h, path, want in (("a phone", 390, 844, "/", True), ("a phone on its side", 844, 390, "/", True), ("the remote", 1200, 800, "/?view=remote", True), ("a computer", 1600, 900, "/", False), ("the prompter", 1024, 480, "/?view=glass", False)):
        cx = b.new_context(viewport=dict(width=w, height=h), has_touch=True); pg = cx.new_page(); pg.goto(BASE + path); pg.wait_for_function("typeof state!=='undefined'&&state.cameras.length&&players.size===4")
        check(f"{name} starts " + ("clean" if want else "with the controls"), pg.evaluate("clean.on") == want)
        if name == "a phone":
            box = pg.locator(".tile .pic").nth(1).bounding_box(); at = [dict(x=box["x"] + 80, y=box["y"] + 60)]; cdp = cx.new_cdp_session(pg)
            press = lambda ms: (cdp.send("Input.dispatchTouchEvent", dict(type="touchStart", touchPoints=at)), pg.wait_for_timeout(ms), cdp.send("Input.dispatchTouchEvent", dict(type="touchEnd", touchPoints=[])), pg.wait_for_timeout(300))
            press(60); check("a short tap: its controls", pg.evaluate("clean.cam===state.cameras[1].id&&!state.focusId")); pg.evaluate("hideControls()")
            press(750); check("held: all its settings, and they stay", pg.evaluate("state.focusId===state.cameras[1].id&&!clean.cam&&tapMarks.size===0"))
            pg.tap("#backBtn"); pg.wait_for_timeout(150); check("Done works at once after it", pg.evaluate("!state.focusId"))
        cx.close()
    b.close()
print("ALL PASSED" if not bad else f"{bad} FAILED")
sys.exit(bool(bad))
