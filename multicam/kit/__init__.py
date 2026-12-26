"""Cameras, lights, sliders and other kit that a plug-in controls. See docs/kit.md.

A plug-in's code never runs in Multicam. GORILLAGEAR Studio's own program runs it, closed off: it has no files, no network and no
Bluetooth, and can only send messages here. Multicam does what they ask with the one device that a person picked, in the way that
person agreed to in Studio, and checks every message, since the code behind them can be anybody's.

    plugins.py  which plug-ins are switched on, and what each may reach
    link.py     the way to a device: http, tcp, udp or Bluetooth
    worker.py   one device: the plug-in's program, and what passes between it and the link
    devices.py  the sliders, lights and other devices, kept in kit.json beside the config
    camera.py   a camera that a plug-in controls
"""

from .devices import Kit
from .moves import LiveThere
from .plugins import KitError

__all__ = ["Kit", "KitError", "LiveThere"]
