"""Try kit plug-ins with their real devices, in a Multicam of its own beside yours. Your cameras and settings aren't touched.

    python tools/try_kit.py <kit.js> [another.js] <Studio's program> [--folder F] [--port 8390]

It opens at http://127.0.0.1:8390, on this computer only, with two pretend cameras. Add the device there, under Kit. Ctrl+C ends it.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plugins", type=Path, nargs="+", metavar="plugin")
    ap.add_argument("studio", type=Path, help="GORILLAGEAR Studio's program, 0.13.0 or newer")
    ap.add_argument("--folder", type=Path, help="kept here, to go on with next time")
    ap.add_argument("--port", type=int, default=8390)
    args = ap.parse_args()
    folder = (args.folder or Path(tempfile.mkdtemp(prefix="try-kit-"))).resolve()
    shared = folder / "studio"

    from multicam.kit import plugins

    allowed, names = {}, []
    for plugin in args.plugins:
        code = plugin.read_text(encoding="utf-8")
        manifest = json.loads(re.search(r"/\*\s*suite-app\s*\n(.*?)\*/", code, re.S)[1])
        at = shared / "plugins" / manifest["id"]
        at.mkdir(parents=True, exist_ok=True)
        (at / "suite-app.json").write_text(json.dumps(manifest), encoding="utf-8")
        (at / "kit.js").write_text(code, encoding="utf-8")
        allowed[manifest["id"]] = plugins.parse(manifest, at).uses()
        names.append(manifest["name"])
    (shared / "switches.json").write_text(json.dumps({"version": 1, "plugins": dict.fromkeys(allowed, True), "allowed": allowed}), encoding="utf-8")
    config = folder / "config.json"
    if not config.exists():
        config.write_text(json.dumps({"cameras": [{"id": f"try{i}", "name": n, "driver": "simulated", "options": {"index": i}}
                                                  for i, n in enumerate(("Main", "On the kit"))]}), encoding="utf-8")
    env = {**os.environ, "GORILLAGEAR_STUDIO_DIR": str(shared), "MULTICAM_INSTANCE": "try-kit",
           "GORILLAGEAR_KIT_RUNNER": json.dumps([str(args.studio.resolve()), "--kit-run"])}
    print(f"{' and '.join(names)}: http://127.0.0.1:{args.port}, kept in {folder}", flush=True)
    try:
        return subprocess.call([sys.executable, "-m", "multicam", "--config", str(config), "--port", str(args.port)], env=env, cwd=ROOT)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
