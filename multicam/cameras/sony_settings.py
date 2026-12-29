"""The A7 IV's (and other CrSDK cameras') settings beyond ISO, shutter, aperture and white balance.

Each row says how one Sony property is shown. Only what the connected camera reports is offered, and
what it won't change right now is greyed with the reason. The names are the ones bridge/crsdk_bridge.cpp
uses for Sony's property codes; the numbers are Sony's values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

FOCUS_MODES = {1: "MF", 2: "AF-S", 3: "AF-C", 4: "AF-A", 5: "AF-D", 6: "DMF", 7: "PF"}
MF = 1
S1_LOCKED = 2      # the shutter button is half pressed

_AREAS = {1: "Wide", 2: "Zone", 3: "Centre Fix", 4: "Spot S", 5: "Spot M", 6: "Spot L", 7: "Expand Spot", 8: "Spot",
          0x19: "Spot XS", 0x1A: "Spot XL", 0x1B: "Custom 1", 0x1C: "Custom 2", 0x1D: "Custom 3"}
# The same areas with tracking switched on have their own numbers
TRACKING_OF = {a: a + (0x10 if a <= 8 else 0x0A) for a in _AREAS}
AREA_OF = {t: a for a, t in TRACKING_OF.items()}
FOCUS_AREAS = {**_AREAS, **{t: f"Tracking: {_AREAS[a]}" for a, t in TRACKING_OF.items()}}
WIDE, SPOT_M = 1, 5
SPOTS = {4, 5, 6, 7, 8, 0x19, 0x1A, 0x1B, 0x1C, 0x1D}

OFF_ON = {1: "Off", 2: "On"}

EXPOSURE_MODES = {
    1: "M", 2: "P", 3: "A", 4: "S", 0x8000: "Auto", 0x8050: "Movie P", 0x8051: "Movie A", 0x8052: "Movie S",
    0x8053: "Movie M", 0x8054: "Movie Auto", 0x8055: "Movie F", 0x8059: "S&Q P", 0x805A: "S&Q A", 0x805B: "S&Q S",
    0x805C: "S&Q M", 0x805D: "S&Q Auto", 0x805E: "S&Q F",
}
METERING = {1: "Average", 2: "Centre-weighted average", 3: "Multi spot", 4: "Centre spot", 5: "Multi",
            6: "Centre-weighted", 7: "Entire screen", 8: "Spot: Standard", 9: "Spot: Large", 10: "Highlight",
            11: "Standard"}


def ev_text(raw: int) -> str:
    """Exposure compensation is in thousandths of a stop."""
    v = round(raw / 1000, 1)
    return "0" if v == 0 else f"{v:+.1f}"


def _magnifier_ratio(raw: int) -> str:
    ratio = (raw & 0xFFFFFFFFFFFFFFFF) >> 32
    return "Off" if ratio == 0 else f"x{ratio / 10:.1f}"


def _seconds(raw: int) -> str:
    return "No limit" if raw == 0xFF else f"{raw} s"


def _step5(names: dict[int, str]) -> Callable[[int], str]:
    return lambda raw: f"{raw} ({names[raw]})" if raw in names else str(raw)


def _signed(raw: int) -> str:
    return f"{raw:+d}" if raw else "0"


def _percent(raw: int) -> str:
    """The knee's points are in hundredths of a percent."""
    return f"{raw / 100:g}%" if raw else "—"


def _shift(plus: str, minus: str) -> Callable[[int], str]:
    """White balance shift: quarter steps either side of 192."""
    def text(raw: int) -> str:
        v = (raw - 192) / 4
        return "0" if v == 0 else f"{plus if v > 0 else minus}{abs(v):g}"
    return text


def _iso(raw: int) -> str:
    return "AUTO" if raw & 0xFFFFFF == 0xFFFFFF else str(raw & 0xFFFFFF)


OFF_ON_0 = {0: "Off", 1: "On"}
MOVIE_FORMATS = {
    0: "AVCHD", 1: "MP4", 2: "XAVC S 4K", 3: "XAVC S HD", 4: "XAVC HS 8K", 5: "XAVC HS 4K", 6: "XAVC S-L 4K",
    7: "XAVC S-L HD", 8: "XAVC S-I 4K", 9: "XAVC S-I HD", 10: "XAVC-I", 11: "XAVC-L", 12: "XAVC HS HD",
    13: "XAVC S-I DCI 4K", 14: "XAVC H-I HQ", 15: "XAVC H-I SQ", 16: "XAVC H-L", 20: "XAVC Proxy",
}
FRAME_RATES = {1: "120p", 2: "100p", 3: "60p", 4: "50p", 5: "30p", 6: "25p", 7: "24p", 8: "23.98p", 9: "29.97p",
               10: "59.94p", 0x16: "24.00p", 0x17: "119.88p"}
# Bitrate and colour depth of a recording setting (the codes from before these belong to older cameras)
_RATES = ("600 422 10|500 422 10|400 420 10|300 422 10|280 422 10|250 422 10|240 422 10|222 422 10|200 422 10|"
          "200 420 10|200 420 8|185 422 10|150 420 10|150 420 8|140 422 10|111 422 10|100 422 10|100 420 10|"
          "100 420 8|93 422 10|89 422 10|75 420 10|60 420 8|50 422 10|50 420 10|50 420 8|45 420 10|30 420 10|"
          "25 420 8|16 420 8|520 422 10|260 422 10").split("|")
MOVIE_SETTINGS = {0x26 + i: "{0}M 4:{1[1]}:{1[2]} {2}-bit".format(*r.split()) for i, r in enumerate(_RATES)}
CREATIVE_LOOKS = {1: "ST", 2: "PT", 3: "NT", 4: "VV", 5: "VV2", 6: "FL", 7: "IN", 8: "SH", 9: "BW", 10: "SE",
                  11: "FL2", 12: "FL3", **{0x100 + n: f"Custom look {n}" for n in range(1, 7)}}
PICTURE_PROFILES = {0: "Off", **{n: f"PP{n}" for n in range(1, 12)}, **{0x40 + n: f"PPLUT{n}" for n in range(1, 5)}}
GAMMAS = {1: "Movie", 2: "Still", 3: "S-Cinetone", 0x101: "Cine1", 0x102: "Cine2", 0x103: "Cine3", 0x104: "Cine4",
          0x201: "ITU709", 0x202: "ITU709 (800%)", 0x302: "S-Log2", 0x303: "S-Log3", 0x401: "HLG", 0x402: "HLG1",
          0x403: "HLG2", 0x404: "HLG3"}
COLOUR_MODES = {1: "Movie", 2: "Still", 3: "S-Cinetone", 4: "Cinema", 5: "Pro", 6: "ITU709 Matrix", 7: "Black & White",
                8: "S-Gamut3.Cine", 9: "S-Gamut3", 10: "BT.2020", 11: "709", 12: "S-Gamut", 13: "709tone"}
# What else a picture profile holds: our name, what it's called on the camera, Sony's name for it, its number, how it's shown
IN_PROFILE = [
    ("pp_black_level", "Black level", 427, _signed),
    ("pp_black_gamma_range", "Black gamma range", 429, {1: "Wide", 2: "Middle", 3: "Narrow"}),
    ("pp_black_gamma_level", "Black gamma level", 430, _signed),
    ("pp_knee_mode", "Knee", 431, {1: "Auto", 2: "Manual"}),
    ("pp_knee_max_point", "Knee auto: max point", 432, _percent),
    ("pp_knee_sensitivity", "Knee auto: sensitivity", 433, {1: "Low", 2: "Mid", 3: "High"}),
    ("pp_knee_point", "Knee manual: point", 434, _percent),
    ("pp_knee_slope", "Knee manual: slope", 435, _signed),
    ("pp_saturation", "Saturation", 437, _signed),
    ("pp_colour_phase", "Colour phase", 438, _signed),
    ("pp_depth_red", "Colour depth: red", 439, _signed),
    ("pp_depth_green", "Colour depth: green", 440, _signed),
    ("pp_depth_blue", "Colour depth: blue", 441, _signed),
    ("pp_depth_cyan", "Colour depth: cyan", 442, _signed),
    ("pp_depth_magenta", "Colour depth: magenta", 443, _signed),
    ("pp_depth_yellow", "Colour depth: yellow", 444, _signed),
    ("pp_detail_level", "Detail level", 445, _signed),
    ("pp_detail_mode", "Detail adjust", 446, {1: "Auto", 2: "Manual"}),
    ("pp_detail_vh", "Detail: V/H balance", 447, _signed),
    ("pp_detail_bw", "Detail: B/W balance", 448, lambda raw: f"Type {raw}"),
    ("pp_detail_limit", "Detail: limit", 449, str),
    ("pp_detail_crispening", "Detail: crispening", 450, str),
    ("pp_detail_highlight", "Detail: highlights", 451, str),
]
LOG_SHOOTING = {1: "Off", 0x501: "Flexible ISO"}
LOG_GAMUTS = {1: "S-Gamut3.Cine", 2: "S-Gamut3"}
DRO = {0: "Off", 1: "On", 0x10: "Plus", **{0x10 + n: f"Lv{n}" for n in range(1, 9)}, 0x20: "Auto"}
HDMI = {1: "4320p/2160p", 2: "2160p", 3: "2160p/1080p", 4: "1080p", 5: "720p", 6: "480p", 7: "576p", 0x104: "1080i",
        0x106: "480i", 0x107: "576i", 0xFFFF: "Auto"}


@dataclass(frozen=True)
class Setting:
    key: str                       # our name, and the bridge's unless ``prop`` says otherwise
    label: str
    group: str
    labels: dict[int, str] | Callable[[int], str]
    type: str = "choice"
    hint: str | None = None
    locked: str = "The camera won't change this right now"   # shown when the camera has it greyed out
    prop: str | None = field(default=None)

    @property
    def name(self) -> str:
        return self.prop or self.key

    def text(self, raw: int) -> str:
        if not isinstance(self.labels, dict):
            return self.labels(raw)
        return self.labels.get(raw, f"0x{raw:X}" if raw else "—")   # 0: the camera has nothing to say


FOCUS_LOCKED = ("The camera has its focus mode locked. If the lens has an AF/MF switch, set it to AF, "
                "and check the lens is clicked in properly")
_AF_ONLY = "Needs an autofocus mode (AF-S or AF-C), or isn't available in the camera's current mode"
_MF_ONLY = "Needs manual focus (MF or DMF)"
_PHOTO = "Photo mode only"
_NOT_NOW = "Not while recording, or not available in the camera's current mode"
_SQ = "S&Q mode only"
_PP = "Not while a picture profile is on"
_IN_PP = "Needs a picture profile, and not while recording"
_ONLY_KNEE = "Needs a picture profile and the matching knee mode, auto or manual, and not while recording"
_IN_PP_HINT = "Changes the picture profile chosen above, on the camera"
_HDMI = "Blanks the HDMI picture for a moment"

SETTINGS = [
    Setting("exposure_comp", "Exposure comp.", "Exposure", ev_text,
            locked="The camera won't change exposure compensation in its current mode (for example M with a fixed ISO)"),
    Setting("exposure_mode", "Exposure mode", "Exposure", EXPOSURE_MODES, locked="Follows the camera's mode dial"),
    Setting("metering", "Metering", "Exposure", METERING),

    Setting("focus_mode", "Focus mode", "Focus", FOCUS_MODES,
            locked=FOCUS_LOCKED),
    Setting("focus_area", "Focus area", "Focus", FOCUS_AREAS,
            locked="Not in manual focus, or while the camera follows something you tapped"),
    Setting("subject_recognition", "Subject recognition", "Focus", OFF_ON, "toggle", locked=_AF_ONLY,
            hint="Finds eyes, faces and bodies of the subject type chosen"),
    Setting("recognition_target", "Subject type", "Focus",
            {1: "Human", 2: "Animal/Bird", 3: "Animal", 4: "Bird", 5: "Insect", 6: "Car/Train", 7: "Plane",
             0xFFFF: "Auto"}, locked=_AF_ONLY),
    Setting("eye_select", "Eye to focus on", "Focus", {1: "Auto", 2: "Right eye", 3: "Left eye"}, locked=_AF_ONLY),
    Setting("face_eye_af", "Face/eye autofocus", "Focus", {1: "Off", 2: "Faces only", 3: "Faces first"},
            locked=_AF_ONLY),
    Setting("registered_face_priority", "Registered faces first", "Focus", OFF_ON, "toggle", locked=_AF_ONLY),
    Setting("face_frame_display", "Face/eye frames", "Focus", OFF_ON, "toggle",
            hint="The frames the camera draws round faces and eyes"),
    Setting("af_transition_speed", "AF transition speed", "Focus", _step5({1: "slow", 7: "fast"}), locked=_AF_ONLY,
            hint="How fast focus moves to a new subject (movie)"),
    Setting("af_subject_shift", "AF subject shift", "Focus", _step5({1: "locked on", 5: "responsive"}),
            locked=_AF_ONLY, hint="How readily focus moves to something else (movie)"),
    Setting("af_tracking_sensitivity", "AF tracking sensitivity", "Focus",
            _step5({1: "locked on", 3: "standard", 5: "responsive"}), locked=_PHOTO),
    Setting("af_assist", "AF assist", "Focus", OFF_ON, "toggle",
            hint="Turn the focus ring during autofocus to move to another subject"),
    Setting("af_priority_s", "Priority in AF-S", "Focus", {1: "Focus", 2: "Release", 3: "Balanced"}, locked=_PHOTO),
    Setting("af_priority_c", "Priority in AF-C", "Focus", {1: "Focus", 2: "Release", 3: "Balanced"}, locked=_PHOTO),
    Setting("aperture_drive_af", "Aperture drive in AF", "Focus", {1: "Standard", 2: "Focus priority", 3: "Silent"}),
    Setting("af_with_shutter", "AF with shutter button", "Focus", OFF_ON, "toggle", locked=_PHOTO),
    Setting("pre_af", "Pre-AF", "Focus", OFF_ON, "toggle", locked=_PHOTO),
    Setting("af_illuminator", "AF illuminator", "Focus", {1: "Off", 2: "Auto"}, locked=_PHOTO),
    Setting("focus_map", "Focus map", "Focus", OFF_ON, "toggle"),
    Setting("magnifier", "Focus magnifier", "Focus", _magnifier_ratio,
            locked="Not available in this mode, or while recording"),
    Setting("magnifier_initial", "Magnifier starts at", "Focus", lambda raw: f"x{raw / 10:.1f}", locked=_PHOTO),
    Setting("magnifier_time", "Magnifier stays on", "Focus", _seconds),
    Setting("magnifier_af", "Autofocus while magnified", "Focus", OFF_ON, "toggle", locked=_PHOTO),
    Setting("touch_operation", "Touch operation", "Focus", {1: "Off", 2: "On", 3: "Playback only"},
            hint="The camera's own touch screen and pad"),
    Setting("touch_function", "When you tap", "Focus",
            {1: "Move focus spot", 2: "Touch shutter", 3: "Touch focus", 4: "Touch tracking", 5: "Touch exposure",
             6: "Shutter + exposure", 7: "Shutter, no exposure", 8: "Focus + exposure", 9: "Focus, no exposure",
             10: "Tracking + exposure", 11: "Tracking, no exposure"},
            locked=_AF_ONLY),
    Setting("touch_function_mf", "Touching in manual focus", "Focus", {1: "Tracking AF", 2: "Spot focus"}),
    Setting("remote_touch_function", "Touching from this app", "Focus",
            {1: "Tracking AF", 2: "Spot AF", 3: "Move focus area"}),

    Setting("ae_lock", "Lock exposure", "Exposure", OFF_ON, "toggle"),
    Setting("wb_lock", "Lock white balance", "Exposure", OFF_ON, "toggle", locked="Only with an auto white balance"),
    Setting("wb_priority", "Auto WB priority", "Exposure", {1: "Standard", 2: "Ambience", 3: "White"}),
    Setting("wb_shift_ab", "WB shift blue-amber", "Exposure", _shift("A", "B")),
    Setting("wb_shift_gm", "WB shift green-magenta", "Exposure", _shift("G", "M")),
    Setting("iso_auto_min", "Auto ISO lowest", "Exposure", _iso, locked="Only with ISO on AUTO"),
    Setting("iso_auto_max", "Auto ISO highest", "Exposure", _iso, locked="Only with ISO on AUTO"),
    Setting("auto_slow_shutter", "Auto slow shutter", "Exposure", OFF_ON, "toggle"),
    Setting("face_metering", "Meter for faces", "Exposure", OFF_ON, "toggle"),

    Setting("picture_profile", "Picture profile", "Image", PICTURE_PROFILES, locked=_NOT_NOW),
    Setting("pp_gamma", "Gamma", "Image", GAMMAS, locked=_IN_PP, hint=_IN_PP_HINT),
    Setting("pp_colour_mode", "Colour mode", "Image", COLOUR_MODES, locked=_IN_PP, hint=_IN_PP_HINT),
    *(Setting(key, label, "Image", labels, locked=_ONLY_KNEE if key.startswith("pp_knee_") else _IN_PP)
      for key, label, _number, labels in IN_PROFILE),
    Setting("log_shooting", "Log shooting", "Image", LOG_SHOOTING, locked=_NOT_NOW),
    Setting("log_gamut", "Log colour gamut", "Image", LOG_GAMUTS, locked="Only with log shooting on"),
    Setting("creative_look", "Creative look", "Image", CREATIVE_LOOKS, locked=_PP),
    Setting("look_contrast", "Contrast", "Image", _signed, locked=_PP),
    Setting("look_highlights", "Highlights", "Image", _signed, locked=_PP),
    Setting("look_shadows", "Shadows", "Image", _signed, locked=_PP),
    Setting("look_fade", "Fade", "Image", str, locked=_PP),
    Setting("look_saturation", "Saturation", "Image", _signed, locked=_PP),
    Setting("look_sharpness", "Sharpness", "Image", str, locked=_PP),
    Setting("look_clarity", "Clarity", "Image", str, locked=_PP),
    Setting("dro", "Dynamic range optimiser", "Image", DRO, locked=_PP),
    Setting("soft_skin", "Soft skin", "Image", {1: "Off", 2: "Low", 3: "Mid", 4: "High"}, locked=_NOT_NOW),
    Setting("lens_shading", "Shading correction", "Image", {1: "Off", 2: "Auto", 3: "Low"}, locked=_NOT_NOW),
    Setting("lens_chromatic", "Colour fringe correction", "Image", {1: "Off", 2: "Auto"}, locked=_NOT_NOW),
    Setting("lens_distortion", "Distortion correction", "Image", {1: "Off", 2: "Auto"}, locked="Fixed by the lens"),
    Setting("lens_breathing", "Breathing compensation", "Image", OFF_ON, "toggle", locked=_NOT_NOW),
    Setting("gamma_assist", "Gamma display assist", "Image", OFF_ON, "toggle",
            hint="Makes log footage look normal on the camera's screen. The recording isn't changed"),
    Setting("gamma_assist_type", "Gamma assist type", "Image",
            {1: "Auto", 0x302: "S-Log2 to 709", 0x303: "S-Log3 to 709", 0x401: "HLG BT.2020", 0x402: "HLG 709"}),

    Setting("movie_format", "File format", "Movie", MOVIE_FORMATS, locked=_NOT_NOW),
    Setting("movie_frame_rate", "Frame rate", "Movie", FRAME_RATES, locked=_NOT_NOW),
    Setting("movie_setting", "Bitrate and colour", "Movie", MOVIE_SETTINGS,
            locked="The only one for this format and frame rate, or recording"),
    Setting("steadyshot", "SteadyShot", "Movie", {1: "Off", 2: "Standard", 3: "Active", 4: "Dynamic active"},
            locked=_NOT_NOW, hint="Active crops the picture a little"),
    Setting("aps_c", "APS-C/Super 35 crop", "Movie", {1: "Off", 2: "On", 3: "Auto"}, locked=_NOT_NOW),
    Setting("sq_record_rate", "S&Q recording rate", "Movie", FRAME_RATES, locked=_SQ),
    Setting("sq_frame_rate", "S&Q frame rate", "Movie", lambda raw: f"{raw} fps", locked=_SQ),
    Setting("movie_media", "Record to", "Movie", {1: "Slot 1", 2: "Slot 2", 0x101: "Both slots"}, locked=_NOT_NOW),
    Setting("auto_switch_media", "Switch card when full", "Movie", OFF_ON, "toggle", locked=_NOT_NOW),
    Setting("proxy_recording", "Proxy recording", "Movie", OFF_ON_0, "toggle", locked=_NOT_NOW),
    Setting("proxy_format", "Proxy format", "Movie", MOVIE_FORMATS, locked=_NOT_NOW),
    Setting("audio_recording", "Sound recording", "Movie", OFF_ON_0, "toggle", locked=_NOT_NOW),
    Setting("audio_level", "Sound level", "Movie", str),
    Setting("wind_noise", "Wind noise reduction", "Movie", {1: "Off", 2: "On", 3: "Auto"}),
    Setting("timecode_run", "Time code runs", "Movie", {1: "Rec run", 2: "Free run"}, locked=_NOT_NOW),
    Setting("timecode_make", "Time code from", "Movie", {1: "Preset", 2: "Regenerate"}, locked=_NOT_NOW),
    Setting("userbit_time", "Clock in user bits", "Movie", OFF_ON, "toggle", locked=_NOT_NOW),

    Setting("hdmi_resolution", "HDMI resolution", "Other", HDMI, locked=_NOT_NOW, hint=_HDMI),
    Setting("hdmi_info", "HDMI info display", "Other", OFF_ON, "toggle",
            hint="On shows the camera's menus and readouts on HDMI. Off for a clean picture"),
    Setting("hdmi_timecode", "HDMI time code", "Other", OFF_ON, "toggle", locked=_NOT_NOW),
    Setting("hdmi_audio", "HDMI sound channels", "Other", {3: "CH1/CH2", 12: "CH3/CH4"}, locked=_NOT_NOW),
    Setting("hdmi_rec_media", "Record while HDMI is out", "Other", OFF_ON, "toggle", locked=_NOT_NOW,
            hint="Off: the picture goes to HDMI only and the card doesn't record"),
    Setting("hdmi_control", "Control for HDMI", "Other", OFF_ON, "toggle"),
    Setting("auto_power_off_temp", "Auto power off temp.", "Other", {1: "Standard", 2: "High"},
            hint="High keeps going for longer when the camera gets hot"),
    Setting("overheating", "Camera heat", "Other", {0: "Normal", 1: "Getting hot", 2: "Overheating"}, "text"),
    Setting("body_lock", "Lock the camera's buttons", "Other", OFF_ON, "toggle"),
    Setting("beeps", "Beeps", "Other", {1: "Off", 2: "On", 3: "Shutter only", 4: "All but shutter"}),
    Setting("usb_power", "USB power supply", "Other", {1: "Off", 2: "On", 3: "Auto", 4: "Port 1", 5: "Port 2"}),
    Setting("zoom_setting", "Zoom type", "Other",
            {1: "Optical only", 2: "Smart zoom", 3: "Clear Image Zoom", 4: "Digital zoom"}, locked=_NOT_NOW),
    Setting("display_mode", "Camera screen shows", "Other",
            {1: "Graphic", 2: "All info", 3: "No info", 4: "Histogram", 5: "Level", 6: "For viewfinder",
             7: "Monitor off", 8: "Histogram and level"}),
    Setting("finder_monitor", "Viewfinder or screen", "Other",
            {1: "Auto", 2: "Viewfinder", 3: "Screen", 4: "Auto (screen out)"}),
    Setting("grid_lines", "Grid on the camera", "Other", OFF_ON, "toggle"),
    Setting("grid_type", "Grid type", "Other", {1: "Rule of thirds", 2: "Square", 3: "Diagonal and square",
                                                4: "Golden ratio", 0x11: "Custom 1", 0x12: "Custom 2",
                                                0x13: "Custom 3", 0x14: "Custom 4"}),
    Setting("screen_counter", "Counter on the screen", "Other",
            {1: "Counter", 2: "Time code", 3: "User bits", 4: "Duration"}),
    Setting("liveview_quality", "Picture from camera", "Other", {0: "Low (640)", 1: "High (1024)"},
            hint="High is sharper; Low uses less Wi-Fi"),
    Setting("priority_key", "Settings follow", "Other", {1: "Camera dials", 2: "This app"},
            hint="This app: lets the app change what the camera's dials normally set"),
]
BY_KEY = {s.key: s for s in SETTINGS}

# A helper built before 0.43 doesn't know all of these by name, but its "dump" has every property under Sony's number for it
# (Camera Remote SDK v2.02). So they can be read from it, only not changed.
OLD_HELPER = "To change this from here, build the Sony helper again (docs/sony-sdk.md)"
BY_NUMBER = {"428": "pp_gamma", "436": "pp_colour_mode", "785": "log_shooting", "786": "log_gamut",
             **{str(number): key for key, _label, number, _labels in IN_PROFILE}}


def from_dump(every: dict[str, Any]) -> dict[str, Any]:
    """The properties of BY_NUMBER out of a dump, as read-only ones. A value that makes no sense is left out, and the
    plain numbers in a profile are only believed next to a gamma and colour mode that do make sense."""
    def known(name: str, value: Any) -> bool:
        labels = BY_KEY[name].labels
        return value in labels if isinstance(labels, dict) else isinstance(value, int)

    out = {name: {"value": every[n]["value"], "writable": False, "values": [], "old_helper": True}
           for n, name in BY_NUMBER.items() if n in every and known(name, every[n].get("value"))}
    if not {"pp_gamma", "pp_colour_mode"} <= out.keys():
        for key, *_ in IN_PROFILE:
            out.pop(key, None)
    return out


def lens_scale(rows: list[list[int]]) -> list[list[float | None]]:
    """The lens's distances as [[position, metres], ...] by position; None is infinity. [] if they make no sense."""
    out = sorted([int(p), None if d >= 0xFFFFFF or d <= 0 else d / 100] for p, d in rows)
    return out if len(out) > 1 and any(m is not None for _, m in out) else []


def parse(prop: dict[str, Any] | None) -> tuple[int | None, list[int], bool, bool]:
    """(value, values, can be changed, values are min/max/step) of one property from the bridge."""
    if not prop or prop.get("value") is None:
        return None, [], False, False
    values = [int(v) for v in prop.get("values") or []]
    return int(prop["value"]), values, bool(prop.get("writable", True)), bool(prop.get("range"))


def choices(prop: dict[str, Any]) -> list[int]:
    """The values a property can take, with a min/max/step range written out (if that's a sensible list)."""
    _, values, _, is_range = parse(prop)
    if is_range and len(values) >= 3:
        lo, hi, step = values[0], values[1], values[2] or 1
        return list(range(lo, hi + 1, step)) if 0 < (hi - lo) // step <= 80 else []
    return values


def touch_state(props: dict[str, Any]) -> dict[str, Any]:
    """Whether tapping the picture can focus there now, how, and if not, why not."""
    val = lambda k: parse(props.get(k))[0]   # noqa: E731
    mode, area = val("focus_mode"), val("focus_area")
    out: dict[str, Any] = {"available": False, "reason": None, "how": None, "point": None, "reset": None}
    if val("cancel_touch_enabled") == 1:
        out["reset"] = "Cancel touch focus"
    if val("remote_touch_enabled") == 1:
        tracking = val("touch_function") in (4, 10, 11) or val("remote_touch_function") == 1
        return {**out, "available": True, "how": "tracking" if tracking else "touch"}
    if mode == MF:
        out["reason"] = "The camera is on manual focus. Switch to AF-C or AF-S first"
    elif val("s1") == S1_LOCKED:
        out["reason"] = "The half-press is being held. Let go of it first (Hold half-press, under Focus)"
    elif parse(props.get("af_position"))[2] and (area in SPOTS or SPOT_M in choices(props.get("focus_area") or {})):
        return {**out, "available": True, "how": "spot"}
    elif val("touch_operation") == 1:
        out["reason"] = "Touch operation is off. Turn it on under Focus"
    elif val("touch_function") == 1:
        out["reason"] = "Moving the focus spot isn't possible in the camera's current mode. Under Focus, set When you tap to Touch tracking"
    else:
        locked = props.get("focus_mode") and not parse(props["focus_mode"])[2]
        out["reason"] = FOCUS_LOCKED if locked else "The camera won't take a touch in its current mode"
    return out


BOX_STATE = {1: "searching", 2: "focused", 3: "select", 4: "moving", 6: "registered", 7: "island"}


def boxes_from_event(boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"kind": b["kind"], "state": BOX_STATE.get(b.get("state"), "idle"),
             **{k: b[k] for k in ("x", "y", "w", "h")}} for b in boxes]
