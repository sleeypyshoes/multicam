"""More than four cameras: every one is on screen (or a scroll away), live, with nothing sticking out, on every kind of screen, wide,
upright and mixed, in the clean view and in live switching. Needs a browser, so it's not part of the pytest run:

    python -m multicam --demo 12 --port 8136
    python tests/e2e_many.py http://127.0.0.1:8136 <screenshot folder>
"""
import sys
import time

from playwright.sync_api import sync_playwright

BASE, OUT = sys.argv[1:3]
bad = 0
LOOK = """() => { const g = $('#grid'), G = g.getBoundingClientRect(), t = [...g.querySelectorAll('.tile[data-id]')], b = t.map((x) => x.getBoundingClientRect()), out = [];
  if (t.length !== state.cameras.length) out.push(`${t.length} of ${state.cameras.length} shown`);
  b.forEach((r, i) => { const w = Math.round(r.width), h = Math.round(r.height);
    if (r.left < G.left - 1 || r.right > G.right + 1) out.push(`${i} sticks out`);
    if (Math.max(w, h) < 120 || Math.min(w, h) < 65) out.push(`${i} is ${w}x${h}`);
    if (r.bottom - G.top + g.scrollTop > g.scrollHeight + 1) out.push(`${i} can't be reached`);
    const c = t[i].querySelector('.pic canvas').getBoundingClientRect();
    if (c.width * c.height < 4000) out.push(`${i}'s picture is ${Math.round(c.width)}x${Math.round(c.height)}`);
    b.slice(i + 1).forEach((o, k) => { if (r.left < o.right - 1 && o.left < r.right - 1 && r.top < o.bottom - 1 && o.top < r.bottom - 1) out.push(`${i} on ${i + 1 + k}`); }); });
  const still = state.cameras.filter((c) => !players.get(c.id)?.bitmap).map((c) => c.name);
  return still.length ? [...out, `no picture: ${still}`] : out; }"""


def check(name, wrong):
    global bad
    bad += bool(wrong)
    print("FAIL" if wrong else "ok  ", name, wrong or "")


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    turn = b.new_page()
    turn.goto(BASE)
    turn.wait_for_function("state.cameras.length > 4 && state.cameras.every((c) => c.state.connected)")
    turn.goto("about:blank")      # its pictures cost time too
    for name, w, h in (("pc", 1600, 900), ("prompter", 1024, 600), ("phone", 390, 844), ("phone-sideways", 800, 360), ("ipad", 820, 1180)):
        pg = b.new_page(viewport=dict(width=w, height=h))
        errors = []
        pg.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
        pg.goto(BASE)
        for shape in ("wide", "mixed", "upright"):
            pg.wait_for_function("state.cameras.length > 4")
            pg.evaluate("""(shape) => Promise.all(state.cameras.map((c, i) =>
              api('POST', `/api/cameras/${c.id}/rotation`, { rotation: shape === 'upright' || (shape === 'mixed' && i % 3 === 0) ? 90 : 0 })))""", shape)
            pg.wait_for_timeout(2000)
            for clean in (False, True):
                pg.evaluate("(on) => setClean(on)", clean)
                pg.wait_for_timeout(200)
                look = f"{name}-{shape}{'-clean' if clean else ''}"
                check(look, pg.evaluate(LOOK) + errors)
                pg.screenshot(path=f"{OUT}/many-{look}.png")
            pg.evaluate("setClean(false)")
        if name == "pc":
            took = pg.evaluate("() => { const t = performance.now(); placePictures('uwwuwwwuwwuw'.repeat(2), 1600, 900); return performance.now() - t; }")
            check("places for 24 are found quickly", took > 100 and f"{took:.0f} ms")
        if name in ("pc", "phone"):
            pg.evaluate("Promise.all(state.cameras.map((c) => api('POST', `/api/cameras/${c.id}/rotation`, { rotation: 0 })))")
            pg.evaluate("api('POST', '/api/switcher', { on: true })")
            pg.wait_for_selector(".switch-card")
            check(f"{name}: a card each in live switching", pg.evaluate("document.querySelectorAll('.switch-card').length !== state.cameras.length") or errors)
            pg.screenshot(path=f"{OUT}/many-{name}-live.png")
            pg.evaluate("document.querySelector('.switch-item:last-child .switch-card').click()")
            pg.wait_for_timeout(500)
            check(f"{name}: the last camera can go live", pg.evaluate("state.switcher.camera_id !== state.cameras.at(-1).id"))
            pg.evaluate("api('POST', '/api/switcher', { on: false })")
        pg.evaluate("Promise.all(state.cameras.map((c) => api('POST', `/api/cameras/${c.id}/rotation`, { rotation: 0 })))")
        pg.close()
    turn.goto(BASE)
    turn.wait_for_function("state.cameras.length > 4")
    pg = turn
    turn.evaluate("api('POST', '/api/layout', { layout: '4' })")
    pg.wait_for_timeout(500)
    check("layout 2x2 shows four", pg.evaluate("document.querySelectorAll('.tile[data-id]').length !== 4 || document.querySelector('#grid').className !== 'grid n4'"))
    turn.evaluate("api('POST', '/api/layout', { layout: 'auto' })")
    b.close()
sys.exit(bool(bad))
