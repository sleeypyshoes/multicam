"""The top of a camera's settings on phones, with large letters too: nothing cut off. Needs a browser, so it's not part of the pytest run:

    python -m multicam --demo 4 --port 8126
    python tests/e2e_header.py http://127.0.0.1:8126 <screenshot folder>
"""
import sys
from playwright.sync_api import sync_playwright
BASE,OUT=sys.argv[1:3]; bad=0
def check(n,ok,m=""):
    global bad; bad+=not ok; print("ok  " if ok else "FAIL",n,"" if ok else m)
HOST='<body style="margin:0"><iframe style="position:fixed;left:0;top:51px;border:0;width:100%%;height:calc(100%% - 171px)" src="%s/?view=remote"></iframe></body>'%BASE
INFO="""()=>{const c=state.cameras,f=renderFocus;const set=()=>{const x=c[0].state;c[0].name='Sony A7 IV';x.battery=66;x.battery_minutes=83;x.storage={...x.storage,minutes:134,level:'ok'};};
 for(const k of state.cameras){k.state.extra=[...k.state.extra,{key:'focus_mode2',label:'Focus mode',group:'Focus',value:'AF-C',options:['AF-C','MF'],type:'choice',readonly:false}]};
 renderFocus=function(){const k=focusCam();if(k&&BOX)Object.assign(k.state,{box_version:'0.13.0'});if(k&&!k.state.extra.some(e=>e.key==='focus_mode2'))k.state.extra.push({key:'focus_mode2',label:'Focus mode',group:'Focus',value:'AF-C',options:['AF-C','MF'],type:'choice',readonly:false});f()}}"""
CLIP="""()=>[...document.querySelectorAll('#focusName,#focusMeta,#focusMeta *,#focusRecBtn,#backBtn,#tabs button:not(.hidden)')].filter(e=>e.checkVisibility()&&(e.scrollWidth>e.clientWidth+1||e.scrollHeight>e.clientHeight+2)&&getComputedStyle(e).display!=='inline').map(e=>[e.id||e.textContent,e.scrollWidth,e.clientWidth,e.scrollHeight,e.clientHeight])"""
with sync_playwright() as p:
    b=p.chromium.launch(channel="msedge")
    for w,h,zoom,box in [(360,740,100,0),(360,740,130,1),(393,852,115,0),(393,852,130,0),(412,860,100,0),(412,860,130,0),(412,860,130,1),(1600,900,100,1),(1024,600,100,0)]:
        phone=w<500; tag=f"{w}-{zoom}"+("-box" if box else "")
        cx=b.new_context(viewport=dict(width=w,height=h),is_mobile=phone,has_touch=phone,device_scale_factor=2 if phone else 1.5); pg=cx.new_page(); errors=[]; pg.on("pageerror",lambda e:errors.append(str(e)))
        if phone: pg.route("**/host.html",lambda r:r.fulfill(content_type="text/html",body='<meta name="viewport" content="width=device-width">'+HOST)); pg.goto(BASE+"/host.html"); pg.wait_for_timeout(700); v=pg.frames[1]
        else: pg.goto(BASE); v=pg.main_frame
        v.wait_for_function("typeof state!=='undefined'&&state.cameras.length&&[...players.values()].filter(p=>p.bitmap).length===state.cameras.length")
        v.add_style_tag(content="html,html *{-webkit-text-size-adjust:%d%%!important;text-size-adjust:%d%%!important}"%(zoom,zoom))
        v.evaluate(INFO.replace("BOX","true" if box else "false")); v.evaluate("openFocus(state.cameras[0].id);openTab('exposure')"); pg.wait_for_timeout(300)
        check(f"{tag}: nothing in the head is cut off", not v.evaluate(CLIP) or not phone, v.evaluate(CLIP))
        print("    ",v.evaluate("[$('#focusMeta').innerText.replace(/\\n/g,' '),$('#focusMeta').offsetHeight,getComputedStyle($('#focusName')).fontSize,$('.focus-view').offsetHeight,$('.panel-body').offsetHeight,[...$('#tabs').children].filter(b=>!b.classList.contains('hidden')).map(b=>b.textContent).join()].join(' | ')"))
        pg.screenshot(path=f"{OUT}/v015-settings-{tag}.png")
        n=v.evaluate("[...$('#tabs').children].filter(b=>!b.classList.contains('hidden')).length"); reach=[]
        for i in range(n):
            v.evaluate("i=>openTab([...$('#tabs').children].filter(b=>!b.classList.contains('hidden'))[i].dataset.tab)",i); pg.wait_for_timeout(80)
            if not v.evaluate("(()=>{const a=$('#tabs').getBoundingClientRect(),b=$('#tabs .on').getBoundingClientRect();return b.left>=a.left&&b.right<=a.right+1})()"): reach.append(i)
        check(f"{tag}: every section comes into view", not reach, reach)
        fade=v.evaluate("(()=>{const t=$('#tabs');return [t.scrollWidth>t.clientWidth+4,t.className]})()"); check(f"{tag}: a fade says there is more", (not fade[0]) or "more-left" in fade[1], fade)
        pg.screenshot(path=f"{OUT}/v015-settings-{tag}-last.png")
        check(f"{tag}: no page errors", not errors, errors); cx.close()
    b.close()
print("ALL PASSED" if not bad else f"{bad} FAILED")
sys.exit(bool(bad))
