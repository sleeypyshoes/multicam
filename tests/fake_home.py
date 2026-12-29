"""A made-up Home Assistant: the part of its WebSocket API that Multicam uses, with the same words in the same places as 2026.12.
By itself, for a browser test: python tests/fake_home.py [port]"""
import asyncio
import json
import sys

from aiohttp import web

KEY = "a-long-access-key-of-somebody.0123456789"
FULL = {"supported_color_modes": ["color_temp", "xy"], "min_color_temp_kelvin": 2000, "max_color_temp_kelvin": 6535, "supported_features": 40}
OFF = {"color_mode": None, "brightness": None, "color_temp_kelvin": None, "hs_color": None}


class FakeHome:
    def __init__(self):
        self.key = KEY
        self.states = {
            "light.desk": ["off", {"friendly_name": "Desk lamp", **FULL, **OFF}],
            "light.strip": ["on", {"friendly_name": "LED strip", "supported_color_modes": ["rgb"], "color_mode": "rgb", "brightness": 26, "hs_color": [12, 100], "supported_features": 36}],
            "light.hall": ["off", {"friendly_name": "Hall", "supported_color_modes": ["brightness"], **OFF, "supported_features": 0}],
            "light.lost": ["unavailable", {"friendly_name": "Old lamp", "supported_color_modes": ["brightness"], "supported_features": 0}],
            "switch.softbox": ["off", {"friendly_name": "Softbox plug"}],
            "switch.drive": ["on", {"friendly_name": "Backup drive"}],
            "switch.strip_freeze": ["off", {"friendly_name": "LED strip Freeze"}],
            "cover.window": ["open", {"friendly_name": "Window blind", "device_class": "blind", "current_position": 100, "supported_features": 15}],
            "cover.curtain": ["open", {"friendly_name": "Curtain", "device_class": "curtain", "supported_features": 3}],
            "cover.garage": ["closed", {"friendly_name": "Garage door", "device_class": "garage", "current_position": 0, "supported_features": 15}],
            "cover.who_knows": ["closed", {"friendly_name": "Something that opens", "supported_features": 3}],
            "cover.side": ["closed", {"friendly_name": "Side gate", "supported_features": 3}],      # says what it is by its name alone
            "fan.studio": ["off", {"friendly_name": "Studio fan", "percentage": 0, "percentage_step": 33.333333, "supported_features": 49}],
            "climate.studio": ["off", {"friendly_name": "Air conditioning", "hvac_modes": ["off", "cool", "fan_only"], "min_temp": 16, "max_temp": 30, "target_temp_step": 0.5, "temperature": 21,
                                       "current_temperature": 24.5, "supported_features": 385}],
            "climate.heating": ["heat", {"friendly_name": "Heating", "hvac_modes": ["off", "heat"], "min_temp": 5, "max_temp": 30, "temperature": 19, "supported_features": 385}],
            "lock.front_door": ["locked", {"friendly_name": "Front door"}],
        }
        self.calls = []            # (service, entity, data) in the order they came
        self.told = {}             # socket -> {subscription: entities}
        self.asked_for = []        # what each subscription named
        self.tries = 0             # keys that were sent
        self.slow = 0.0
        self.stuck = set()         # blinds that take the command and don't move
        self.travel = 0.05         # seconds a blind takes
        self.wled = ""             # where a WLED controller is, for its strip: light.wled_1 and the light for all of its strips together

    def with_wled(self, url):
        self.wled = url
        for end in ("", "_1"):
            self.states[f"light.wled{end}"] = ["on", {"friendly_name": f"LED STRIP{end}", "supported_color_modes": ["rgb"], "color_mode": "rgb", "brightness": 217,
                                                      "hs_color": [197.6, 100], "supported_features": 36}]

    def app(self):
        app = web.Application()
        app.router.add_get("/api/websocket", self.socket)
        return app

    async def socket(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required", "ha_version": "2026.12.3"})
        said = await ws.receive_json()
        self.tries += 1
        if said != {"type": "auth", "access_token": self.key}:
            await ws.send_json({"type": "auth_invalid", "message": "Invalid access token or password"})
            await ws.close()
            return ws
        await ws.send_json({"type": "auth_ok", "ha_version": "2026.12.3"})
        self.told[ws] = {}
        try:
            async for message in ws:
                m = json.loads(message.data)
                asyncio.get_running_loop().create_task(self.answer(ws, m))
        finally:
            self.told.pop(ws, None)
        return ws

    async def answer(self, ws, m):
        ok = lambda result=None: ws.send_json({"id": m["id"], "type": "result", "success": True, "result": result})
        what = m["type"]
        if what == "get_states":
            await ok([{"entity_id": e, "state": s, "attributes": a} for e, (s, a) in self.states.items()])
        elif what == "config/entity_registry/list":
            await ok([{"entity_id": e, "area_id": None, "device_id": "d1" if "strip" in e else None, "hidden_by": None,
                       "entity_category": "config" if e == "switch.strip_freeze" else None} for e in self.states if e != "light.hall" and "wled" not in e]
                     + [{"entity_id": f"light.wled{end}", "device_id": "d2", "unique_id": f"aabbccddeeff{end}"} for end in ("", "_1") if self.wled]
                     + [{"entity_id": "light.hall", "area_id": "hall", "device_id": None, "hidden_by": None, "entity_category": None}])
        elif what == "config/device_registry/list":
            await ok([{"id": "d1", "area_id": "studio", "identifiers": [["zha", "x"]]}]
                     + ([{"id": "d2", "area_id": "studio", "identifiers": [["wled", "aabbccddeeff"]], "configuration_url": self.wled}] if self.wled else []))
        elif what == "config/area_registry/list":
            await ok([{"area_id": "hall", "name": "Hallway"}, {"area_id": "studio", "name": "Studio"}])
        elif what == "subscribe_entities":
            names = set(m.get("entity_ids") or self.states)
            self.asked_for.append(names)
            self.told[ws][m["id"]] = names
            await ok()
            await ws.send_json({"id": m["id"], "type": "event", "event": {"a": {e: {"s": self.states[e][0], "a": self.states[e][1], "c": "x", "lc": 1.0} for e in names if e in self.states}}})
        elif what == "unsubscribe_events":
            self.told[ws].pop(m["subscription"])
            await ok()
        elif what == "call_service":
            await asyncio.sleep(self.slow)
            entity = m["target"]["entity_id"]
            self.calls.append((m["service"], entity, m["service_data"]))
            await self.obey(entity, m["service"], m["service_data"])
            await ok({"context": {}, "response": None})
        else:
            await ws.send_json({"id": m["id"], "type": "result", "success": False, "error": {"code": "unknown_command", "message": "Unknown command."}})

    async def obey(self, entity, service, data):
        domain = entity.split(".")[0]
        if domain == "cover":
            if entity in self.stuck or service == "stop_cover":
                return
            has, was = "current_position" in self.states[entity][1], self.states[entity][1].get("current_position", 0)
            to = {"open_cover": 100, "close_cover": 0}.get(service, data.get("position"))
            await self.now(entity, "opening" if to > was else "closing", {})
            await asyncio.sleep(self.travel)
            return await self.now(entity, "open" if to else "closed", {"current_position": to} if has else {})
        if domain == "fan":
            speed = data.get("percentage", 33) if service != "turn_off" else 0
            return await self.now(entity, "on" if speed else "off", {"percentage": speed})
        if domain == "climate":
            state = {"set_hvac_mode": data.get("hvac_mode"), "turn_on": "cool", "turn_off": "off"}.get(service, self.states[entity][0])
            return await self.now(entity, state, {"temperature": data["temperature"]} if "temperature" in data else {})
        if service == "turn_off":
            return await self.now(entity, "off", OFF if entity.startswith("light.") else {})
        new = {}
        modes = self.states[entity][1].get("supported_color_modes", [])
        if "brightness" in data:
            new.update(brightness=data["brightness"], color_mode="brightness")
        if "hs_color" in data:
            hue, saturation = data["hs_color"]
            new.update(hs_color=[hue + 0.8, max(0, saturation - 0.6)], color_mode=[m for m in modes if m != "color_temp"][0], color_temp_kelvin=None)
        if "color_temp_kelvin" in data:
            kelvin = data["color_temp_kelvin"]
            if "color_temp" in modes:
                new.update(color_temp_kelvin=1000000 // round(1000000 / kelvin), color_mode="color_temp", hs_color=[27, 20])
            else:
                from multicam.homeassistant import white_as_colour
                new.update(hs_color=[round(x, 1) for x in white_as_colour(kelvin)], color_mode="rgb")
        await self.now(entity, "on", new)

    async def now(self, entity, state, new):
        """Something changed in the house: whoever asked about it is told what is different."""
        old_state, old = self.states[entity]
        diff = {k: v for k, v in new.items() if old.get(k, ...) != v}
        self.states[entity] = [state, {**old, **new}]
        plus = {**({"s": state} if state != old_state else {}), **({"a": diff} if diff else {}), "lc": 2.0}
        for ws, subscriptions in list(self.told.items()):
            for number, names in subscriptions.items():
                if entity in names:
                    await ws.send_json({"id": number, "type": "event", "event": {"c": {entity: {"+": plus}}}})

    async def drop(self):
        for ws in list(self.told):
            await ws.close()


if __name__ == "__main__":
    home = FakeHome()
    if len(sys.argv) > 2:
        home.with_wled(sys.argv[2])
    home.travel = 1.5
    web.run_app(home.app(), host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8124)
