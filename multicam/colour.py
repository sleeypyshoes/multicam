"""How a camera records colour, in words: whether it is in log, and which viewing LUT makes that look normal.

A log picture looks grey and dark on purpose. Someone who judges it as it is, a person or an AI, gets the light
wrong, so every screen says when a camera is in log. Worked out from what the camera reports (``CameraState``),
so it is the same for every driver and for a camera behind a relay box.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import viewlut

if TYPE_CHECKING:
    from .cameras.base import CameraState

# What Sony's picture profiles hold when the camera is new. Each can be changed on the camera.
# https://helpguide.sony.net/ilc/2110/v1/en/contents/TP1000649066.html
AS_NEW = {"PP7": ("S-Log2", "S-Gamut"), "PP8": ("S-Log3", "S-Gamut3.Cine"), "PP9": ("S-Log3", "S-Gamut3")}
FLEXIBLE_ISO = "Flexible ISO"


def _is_log(name: str) -> bool:
    return "log" in name.lower()


def describe(s: "CameraState") -> dict[str, Any] | None:
    """{"log", "sure", "profile", "gamma", "mode", "look", "lut", "text"}, or None if the camera says nothing of it.

    log: whether it is in log. sure: False when that is only what the profile holds on a new camera.
    lut: the built-in viewing LUT for it, or None. text: all of it in a sentence.
    """
    rows = {e["key"]: e.get("value") for e in s.extra}

    def value(key: str) -> str | None:
        v = rows.get(key)
        return None if v in (None, "", "—") else str(v)

    profile, gamma, mode, look = (value(k) for k in ("picture_profile", "pp_gamma", "pp_colour_mode", "creative_look"))
    out: dict[str, Any] = {"log": False, "sure": True, "profile": profile, "gamma": gamma, "mode": mode, "look": look,
                           "lut": None, "text": ""}
    if value("log_shooting") == FLEXIBLE_ISO:           # log without a picture profile
        out.update(log=True, gamma="S-Log3", mode=value("log_gamut"), look=None)
        name = FLEXIBLE_ISO
    elif profile is None:
        colour = s.settings.get("colour")               # DJI
        if not colour or colour == "—":
            return None
        out.update(log=_is_log(colour), gamma=colour)
        out["text"] = f"In log: {colour}" if out["log"] else f"Not in log: {colour}"
        return out
    elif profile == "Off":
        out.update(gamma=None, mode=None)
        out["text"] = "Not in log: picture profile off" + (f", creative look {look}" if look else "")
        return out
    elif profile.startswith("PPLUT"):
        out.update(look=None, text=f"Not in log: {profile} puts a look on the recording")
        return out
    else:
        out["look"], name = None, profile               # a creative look does nothing while a profile is on
        if gamma is None:
            out["gamma"], out["mode"] = AS_NEW.get(profile, (None, None))
            out.update(sure=False, log=out["gamma"] is not None)
        else:
            out["log"] = _is_log(gamma)
    if not out["sure"]:
        out["text"] = (f"Probably in log: {name} is {out['gamma']} unless it was changed on the camera" if out["log"]
                       else f"Probably not in log: {name}, unless it was changed on the camera")
    else:
        what = ", ".join(v for v in (out["gamma"], out["mode"]) if v)
        out["text"] = f"{'In log' if out['log'] else 'Not in log'}: {what} ({name})"
    if out["log"]:
        if value("gamma_assist") == "On":
            out["text"] += ". The camera's gamma display assist is on, so its picture may look normal already"
        else:
            out["lut"] = viewlut.for_log(out["gamma"], out["mode"])
    return out
