"""Stands in for Studio's closed-off runner in the tests: the same messages, with the "plug-in" in Python."""
import asyncio
import base64
import json
import os  # noqa: F401 - for the plug-ins
import sys

waiting, count = {}, 0


def out(line):
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def say(what, /, **more):
    out(json.dumps({"say": what, **more}))


b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
unb64 = base64.b64decode


async def ask(what, /, **more):
    global count
    count += 1
    waiting[count] = asyncio.get_running_loop().create_future()
    say("ask", id=count, what=what, **more)
    return await waiting[count]


async def run(fn, m):
    try:
        await fn(m) if fn else None
        say("done", id=m["id"])
    except Exception as exc:
        say("done", id=m["id"], error=str(exc))


async def main():
    loop, reader = asyncio.get_running_loop(), None
    code = {**globals()}

    async def connect():
        try:
            await code["connect"]()
            say("ready")
        except Exception as exc:
            say("failed", error=repr(exc))
    tasks = set()
    while line := await loop.run_in_executor(reader, sys.stdin.readline):
        m = json.loads(line)
        if "code" in m:
            exec(m["code"], code)
        elif m["do"] == "answer":
            waiting.pop(m["id"]).set_result(m)
        elif m["do"] == "data":
            code.get("data", lambda c, b: None)(m["char"], unb64(m["body"]))
        else:
            tasks.add(asyncio.create_task(connect() if m["do"] == "connect" else run(code.get("on_" + m["do"]), m)))
    os._exit(0)


asyncio.run(main())
