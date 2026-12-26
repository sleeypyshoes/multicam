"""Moves a slider or gimbal a little, through a Multicam that runs, and says how well it went. Stay beside it.

    python tools/check_moves.py http://127.0.0.1:8390 --far 10

Every way it can move: there and back at its speed, slowly, quickly, a held button, and a stop half way. It never goes further than
--far from where it is now, and ends there. Ctrl+C stops it.
"""
import argparse
import json
import time
import urllib.error
import urllib.request


class Wrong(Exception):
    pass


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("multicam")
    ap.add_argument("--far", type=float, default=10, help="in its own units")
    args = ap.parse_args()

    def ask(path: str, body: dict | None = None, method: str | None = None) -> dict:
        r = urllib.request.Request(args.multicam.rstrip("/") + path, None if body is None else json.dumps(body).encode(),
                                   {"Content-Type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(r, timeout=10) as answer:
                return json.loads(answer.read() or b"{}")
        except urllib.error.HTTPError as exc:
            raise Wrong(exc.read().decode(errors="replace")) from None

    def mover() -> dict:
        d = next((d for d in ask("/api/kit")["devices"] if d["axes"]), None)
        if not d or d["status"] != "ready":
            raise Wrong(d["problem"] if d else "Nothing that moves is connected")
        return d

    device = mover()
    path, home, axes = f"/api/kit/{device['id']}", dict(device["at"]), device["axes"]
    print(f"{device['name']} is at {home}")

    def go(what: str, to: dict[str, float], speed: float) -> None:
        ask(path, {"speed": speed}, "PATCH")
        start = mover()["at"]
        seconds = max(abs(to[k] - start[k]) / (next(a["fastest"] for a in axes if a["key"] == k) * speed / 100) for k in to)
        began, worst, arrived = time.monotonic(), 0.0, None
        ask(path + "/go", {"to": to})
        while (now := time.monotonic() - began) < seconds + 3:
            at = mover()["at"]
            worst = max([worst, *(abs(start[k] + (to[k] - start[k]) * min(1, now / seconds) - at[k]) for k in to)])
            if arrived is None and all(abs(at[k] - to[k]) <= 0.5 for k in to):
                arrived = now
            time.sleep(0.05)
        at = mover()["at"]
        print(f"{what}: {to} in {seconds:.1f} s. There after {f'{arrived:.1f}' if arrived else '?'} s, now at {at}, at most {worst:.1f} off the line")

    try:
        for a in axes:
            k, x = a["key"], home[a["key"]]
            far = args.far if x + args.far <= a["max"] else -args.far
            go(f"{a['label']}, there", {k: x + far}, 30)
            go(f"{a['label']}, back", {k: x}, 30)
        a = axes[0]
        k, x = a["key"], home[a["key"]]
        far = args.far if x + args.far <= a["max"] else -args.far
        go("Slowly", {k: x + far / 4}, 4)
        go("Quickly", {k: x + far}, 90)
        go("Everything back at once", home, 30)
        ask(path, {"speed": 20}, "PATCH")
        ask(path + "/jog", {"axis": k, "way": 1 if far > 0 else -1, "on": True})
        time.sleep(1)
        ask(path + "/jog", {"axis": k, "way": 1 if far > 0 else -1, "on": False})
        time.sleep(2)
        print(f"A button held for a second: from {x} to {mover()['at'][k]}")
        ask(path, {"speed": 30}, "PATCH")
        ask(path + "/go", {"to": {k: x + far}})
        time.sleep(1)
        ask(path + "/stop", {})
        told = mover()["at"][k]
        time.sleep(2.5)
        print(f"Stopped half way: told to at {told}, at rest at {mover()['at'][k]}")
        go("Back to where it was", home, 30)
    except (Wrong, KeyboardInterrupt) as exc:
        print(f"STOPPED: {exc}")
    finally:
        ask(path + "/stop", {})


if __name__ == "__main__":
    main()
