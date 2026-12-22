"""Upright and mixed pictures in the clean view and on phones. Needs a browser, so it's not part of the pytest run:

    python -m multicam --demo 4 --port 8125
    python tests/e2e_upright.py http://127.0.0.1:8125 <screenshot folder>
"""
import os, sys
from playwright.sync_api import sync_playwright
BASE, OUT = sys.argv[1:3]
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
OVER = """(()=>{const vis=[...document.querySelectorAll('.tile .badge,.tile .focus-reset,#cleanFloat,.tile.ctl .bottom,.pane-head .btn')].filter(e=>e.checkVisibility({checkVisibilityCSS:true})).map(e=>[e.className||e.id,e.getBoundingClientRect()]);
 const bad=[];for(let i=0;i<vis.length;i++)for(let j=i+1;j<vis.length;j++){const a=vis[i][1],b=vis[j][1];if(a.left<b.right-1&&b.left<a.right-1&&a.top<b.bottom-1&&b.top<a.bottom-1)bad.push([vis[i][0],vis[j][0]])}return bad})()"""
bad = 0
def check(name, ok, more=""):
    global bad; bad += not ok; print("ok  " if ok else "FAIL", name, "" if ok else more)
REMOTE = HOST.replace("inset:0;width:100%;height:100%", "left:0;top:51px;width:100%;height:calc(100% - 171px)").replace("view=glass", "view=remote").replace("<script>", """<div style="height:51px;box-sizing:border-box;border-bottom:1px solid #262338;display:flex;align-items:center;justify-content:space-between;padding:0 12px;color:#A9A6C4;font:14px sans-serif"><span>stand-in for the remote</span><span>&#128065;</span></div><div style="position:fixed;bottom:0;height:119px;width:100%;background:#141220;border-top:1px solid #262338"></div><script>addEventListener('message',e=>{if(e.data.ready)e.source.postMessage({type:'multicam-host',clean:true},'*')});""", 1)
TURN="""async (s)=>{[...s].forEach((k,i)=>{const c=state.cameras[i];sceneOf[c.id]=k==='u'?'tall':'wide';c.rotation=k==='u'?90:0;setRotation(c.id,c.rotation)});
 const f=fillTile;state.cameras.forEach(updateCamera);gridShape=null;renderAll()}"""
PICS="""[...document.querySelectorAll('.tile .pic canvas')].map(e=>{const r=e.getBoundingClientRect();return [r.width,r.height].map(Math.round)})"""
OFF="""(()=>{const g=document.querySelector('#grid').getBoundingClientRect(),t=[...document.querySelectorAll('.tile:not(.empty)')].map(e=>e.getBoundingClientRect());let bad=0;
 t.forEach((a,i)=>{if(a.right>g.right+1||a.bottom>g.bottom+1||a.left<g.left-1||a.top<g.top-1)bad++;t.slice(i+1).forEach(b=>{if(a.left<b.right-1&&b.left<a.right-1&&a.top<b.bottom-1&&b.top<a.bottom-1)bad++})});return bad})()"""
CASES=[("phone",412,860,"uuuu","phone-4-vertical"),("phone",412,860,"uuww","phone-mixed"),("phone",412,860,"uwuw","phone-mixed-other-order"),("phone",412,860,"uwww","phone-one-vertical"),
 ("pc",1600,900,"uuuu","pc-all-vertical"),("pc",1600,900,"uuww","pc-mixed"),("glass",1920,1080,"uuww","prompter-mixed"),("glass",1024,600,"uwwu","prompter-small-mixed"),("side",860,412,"uuuu","phone-sideways-4-vertical"),("side",860,412,"wwww","phone-sideways-wide")]
OVER=OVER.replace(".tile.ctl .bottom", ".topbar,.tile.ctl .bottom .readouts,.tile.ctl .bottom .quick-actions")
with sync_playwright() as p:
    b=p.chromium.launch(channel="msedge")
    for kind,w,h,shape,name in CASES:
        pg=b.new_page(viewport=dict(width=w,height=h),device_scale_factor=2 if w<900 else 1.5); errors=[]; pg.on("pageerror",lambda e:errors.append(str(e)))
        body={"phone":REMOTE,"glass":HOST}.get(kind)
        if body: pg.route("**/host.html",lambda r:r.fulfill(content_type="text/html",body=body)); pg.goto(BASE+"/host.html"); pg.wait_for_timeout(700); v=pg.frames[1]
        else: pg.goto(BASE+("/?view=remote" if kind=="side" else "")); v=pg.main_frame
        v.wait_for_function("typeof state!=='undefined'&&state.cameras.length&&[...players.values()].filter(p=>p.bitmap).length===state.cameras.length")
        v.evaluate(SCENE); v.evaluate(FAKE); v.evaluate("()=>{for(const c of state.cameras)turning.set(c.id,{get rotation(){return sceneOf[c.id]==='tall'?90:0}})}")
        first=v.evaluate("clean.on"); v.evaluate("setClean(true)"); v.evaluate(TURN,shape); pg.wait_for_timeout(1500)
        check(f"{name}: every picture inside, none over another", v.evaluate(OFF)==0, v.evaluate(OFF)); check(f"{name}: badges clear", not v.evaluate(OVER), v.evaluate(OVER))
        pics=v.evaluate(PICS); print("    ",name,pics,"started clean" if first else "started with controls", v.evaluate("gridShape"))
        if kind=="phone": check(f"{name}: none under 40% of the width",min(a for a,_ in pics)>=.4*w,pics)
        check(f"{name}: shapes kept", all((a<c)==(k=="u") and abs(max(a,c)/min(a,c)-16/9)<.05 for (a,c),k in zip(pics,shape)))
        pg.screenshot(path=f"{OUT}/v015-vertical-{name}.png")
        order=v.evaluate("[...document.querySelectorAll('.tile')].map(t=>[t.style.getPropertyValue('--x'),t.style.getPropertyValue('--y')]).join()")
        was=v.evaluate(RECTS); v.locator(".tile").nth(1).locator(".pic").click(); pg.wait_for_timeout(300); check(f"{name}: opening controls moves nothing", v.evaluate(RECTS)==was); check(f"{name}: nothing overlaps with them open", not v.evaluate(OVER), v.evaluate(OVER))
        pg.screenshot(path=f"{OUT}/v015-vertical-{name}-tapped.png")
        if kind=="phone": v.evaluate("setClean(false)"); pg.wait_for_timeout(300); check(f"{name}: same order with controls on", v.evaluate(RECTS)==was, was+" / "+v.evaluate(RECTS)); check(f"{name}: badges clear with controls", not v.evaluate(OVER.replace(".tile.ctl",".tile")), v.evaluate(OVER.replace(".tile.ctl",".tile"))); pg.screenshot(path=f"{OUT}/v015-vertical-{name}-controls.png")
        check(f"{name}: no page errors", not errors, errors); pg.close()
    # A camera that sends an upright picture itself, not turned
    pg=b.new_page(viewport=dict(width=412,height=860)); pg.goto(BASE); pg.wait_for_function("typeof state!=='undefined'&&state.cameras.length&&[...players.values()].filter(p=>p.bitmap).length===4")
    pg.evaluate(SCENE); pg.evaluate("()=>{const c=new OffscreenCanvas(1080,1920);c.getContext('2d').fillRect(0,0,1080,1920);SCENES.up=c;for(const k of state.cameras.slice(0,2))sceneOf[k.id]='up'}"); pg.wait_for_timeout(500); pg.evaluate("state.cameras.forEach(updateCamera)"); pg.wait_for_timeout(1500)
    check("a camera that sends upright pictures is fitted too", pg.evaluate("gridShape")=="uuww" and pg.evaluate(OFF)==0, pg.evaluate("gridShape")); pg.close()
    b.close()
print("ALL PASSED" if not bad else f"{bad} FAILED")
sys.exit(bool(bad))
