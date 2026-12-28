"""Viewing LUTs that come with the app: a camera's log picture made to look normal, for looking at only.

One place makes them, for the screens (as .cube text, ``GET /api/luts/<name>``) and for the still pictures
an AI gets (``/snapshot/<id>.jpg?view=1``), so both see the same. The curves are Sony's published ones
(S-Log3 and S-Log2 technical summaries), the colours go from the camera's gamut to Rec.709, and highlights
roll off softly instead of clipping. What the camera records never changes.
"""

from __future__ import annotations

import io
from functools import lru_cache

SIZE = 33
QUALITY = 90
SLOG3, SLOG3_WIDE, SLOG2 = "S-Log3 (built in)", "S-Log3 S-Gamut3 (built in)", "S-Log2 (built in)"

# Linear light in each gamut (D65) -> Rec.709
_GAMUT3_CINE = ((1.6269474, -0.5401385, -0.0868089), (-0.1785155, 1.4179409, -0.2394254), (-0.0444361, -0.1959199, 1.2403560))
_GAMUT3 = ((1.8779151, -0.7941688, -0.0837464), (-0.1768070, 1.3509996, -0.1741926), (-0.0262011, -0.1484223, 1.1746234))


def slog3(v: float) -> float:
    c = v * 1023
    if c >= 171.2102946929:
        return 10 ** ((c - 420) / 261.5) * 0.19 - 0.01
    return (c - 95) * 0.01125 / (171.2102946929 - 95)


def slog2(v: float) -> float:
    y = (v * 1023 - 64) / 876
    t = 10 ** ((y - 0.646596) / 0.432699) - 0.037584 if y >= 0.030001222851889303 else (y - 0.030001222851889303) / 5
    return t * 0.9 * 219 / 155


def rec709(x: float) -> float:
    x = max(0.0, x)
    if x > 0.5:
        x = 0.5 + 0.5 * (x - 0.5) / (x + 0.1)     # roll highlights off instead of clipping
    return min(1.0, 4.5 * x if x < 0.018 else 1.099 * x ** 0.45 - 0.099)


BUILT_IN = {SLOG3: (slog3, _GAMUT3_CINE), SLOG3_WIDE: (slog3, _GAMUT3), SLOG2: (slog2, _GAMUT3)}


def for_log(gamma: str | None, mode: str | None) -> str | None:
    """The one for a camera's gamma and colour mode, or None if there is none for it."""
    if gamma == "S-Log3":
        return SLOG3_WIDE if mode == "S-Gamut3" else SLOG3
    return SLOG2 if gamma == "S-Log2" else None


@lru_cache(maxsize=None)
def table(name: str) -> tuple[tuple[float, float, float], ...]:
    """Its colours, red changing fastest, as a .cube file has them. A moment's work: not on the event loop."""
    curve, m = BUILT_IN[name]
    lin = [curve(i / (SIZE - 1)) for i in range(SIZE)]
    return tuple(tuple(rec709(k[0] * r + k[1] * g + k[2] * b) for k in m) for b in lin for g in lin for r in lin)


@lru_cache(maxsize=None)
def cube(name: str) -> str:
    return f'TITLE "{name}"\nLUT_3D_SIZE {SIZE}\n' + "".join("%.5f %.5f %.5f\n" % c for c in table(name))


@lru_cache(maxsize=None)
def _filter(name: str):
    from PIL import ImageFilter

    return ImageFilter.Color3DLUT(SIZE, table(name))


def apply(jpeg: bytes, name: str) -> bytes:
    """One picture with a built-in LUT on it (blocking: run it off the event loop)."""
    from PIL import Image

    out = io.BytesIO()
    Image.open(io.BytesIO(jpeg)).convert("RGB").filter(_filter(name)).save(out, "JPEG", quality=QUALITY)
    return out.getvalue()
