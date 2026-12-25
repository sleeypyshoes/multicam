"""The desktop app with a line in from tests/win_fullscreen.py: JSON on stdin, answers on stdout.
{"js": "..."} runs in the page; {"key": "F11"} presses a real key there (through WebView2, not the keyboard)."""
import json
import runpy
import sys
import threading

KEYS = {"F11": 122, "Escape": 27}


def listen():
    import webview
    for line in sys.stdin:
        ask, out = json.loads(line), None
        try:
            window = webview.windows[0]
            from System import Action     # there once the window is
            if "js" in ask:
                out = window.evaluate_js(ask["js"])
            else:
                core = window.native.browser.webview
                for kind in ("keyDown", "keyUp"):
                    said = json.dumps({"type": kind, "key": ask["key"], "code": ask["key"], "windowsVirtualKeyCode": KEYS[ask["key"]]})
                    window.native.Invoke(Action(lambda s=said: core.CoreWebView2.CallDevToolsProtocolMethodAsync("Input.dispatchKeyEvent", s)))
        except Exception as exc:  # noqa: BLE001
            out = f"error: {exc}"
        print("ANSWER " + json.dumps(out), flush=True)


threading.Thread(target=listen, daemon=True).start()
sys.argv[0] = "multicam"
runpy.run_module("multicam", run_name="__main__")
