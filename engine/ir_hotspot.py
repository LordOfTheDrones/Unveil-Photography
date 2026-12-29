"""How strong a lens's infrared hotspot is, measured on photos of an evenly lit plain target (no GUI).

A hotspot is a bright, often coloured patch in the middle. The lens's darker corners also leave the
middle brighter, so both are fitted together, as light by distance from the middle. They are told
apart by their shape: darkening starts slowly and gets steeper towards the corners, while a hotspot
is steepest near the middle and then levels out. Light that is uneven from one side to the other
cancels out. A lamp's bright patch in the middle of the wall doesn't: that looks like a hotspot,
but one that is as strong at every aperture (see verdict)."""
from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np

SMALL = 240                       # long side of the picture that is measured
RINGS = 40
# how far a hotspot can reach, as a part of the way to the corners. Broader ones look like darker corners:
# with 0.85 here, 1 in 10 lens profiles (lensfun's, without a hotspot) seemed to have a clear one, with
# 0.6 fewer than 1 in 25
SIZES = np.arange(0.25, 0.61, 0.05)
FAINT, CLEAR, STRONG = 3.0, 5.0, 15.0    # percent; below FAINT is "none"
# how uneven the target may be: walls with marks had 0.04 to 0.08, photos of anything else over 0.25
MARKS, NOT_PLAIN = 0.05, 0.12
WORDS = ("None", "Faint", "Clear", "Strong")


# ------------------------------------------------------------------ one photo
def _raw_light(path):
    """The light on the sensor (linear, camera colours, no white balance), small; and how much is white."""
    import ir_hotpixel_fix as H
    fr = H.RawFrame(path)
    try:
        raw = fr.raw
        if not fr.bayer:
            return None
        u16 = H.bayer_u16(raw)
        h, w = u16.shape
        u16 = u16[16:h - 16, 16:w - 16]
        white = float((u16 >= 64000).mean())
        n = max(1, max(u16.shape) // 2 // SMALL)
        size = (u16.shape[1] // 2 // n, u16.shape[0] // 2 // n)
        cols = np.asarray(raw.raw_colors_visible)
        desc = raw.color_desc.decode() if isinstance(raw.color_desc, bytes) else str(raw.color_desc)
        got = {}
        for i in (0, 1):
            for j in (0, 1):
                plane = np.ascontiguousarray(u16[i::2, j::2][:size[1] * n, :size[0] * n])
                got.setdefault(desc[int(cols[16 + i, 16 + j])], []).append(
                    cv2.resize(plane, size, interpolation=cv2.INTER_AREA).astype(np.float32))
        return np.dstack([np.mean(got[c], 0) for c in "RGB"]) / 65535, white
    finally:
        fr.close()


def light_of(path):
    """(small linear RGB picture, part of the photo that is overexposed) of a photo file."""
    import ir_color as C
    import ir_hotpixel_fix as H
    path = Path(path)
    if H.is_raw(path):
        got = _raw_light(path)
        if got is not None:
            return got
    return light_in(C.load_photo(path)[0])


def light_in(img):
    """The same for a picture in memory (JPEG, TIFF...)."""
    import ir_color as C
    f = C.to_float(img)
    white = float((f.max(-1) >= 0.99).mean())
    s = SMALL / max(f.shape[:2])
    lin = C.to_linear(np.clip(f, 0, 1)).astype(np.float32)
    if s < 1:
        lin = cv2.resize(lin, (max(2, round(f.shape[1] * s)), max(2, round(f.shape[0] * s))), interpolation=cv2.INTER_AREA)
    return lin, white


def _radius(h, w):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    return np.hypot(xx - (w - 1) / 2, yy - (h - 1) / 2) / (math.hypot(w, h) / 2)


def profile(light):
    """Light by distance from the middle: (RINGS, 3), natural logarithm; and how bumpy the target is."""
    h, w = light.shape[:2]
    lg = np.log(np.maximum(light, 1e-6))
    ring = np.minimum((_radius(h, w) * RINGS).astype(int), RINGS - 1)
    out = np.array([np.median(lg[ring == k], axis=0) for k in range(RINGS)])
    # what isn't plain: detail that is neither slow nor the same all the way round
    lum = cv2.GaussianBlur(np.log(np.maximum(light.mean(-1), 1e-6)).astype(np.float32), (0, 0), 1.5)
    fine = lum - cv2.GaussianBlur(lum, (0, 0), 0.06 * max(h, w))
    m = max(3, max(h, w) // 12)
    return out, float(np.percentile(np.abs(fine[m:-m, m:-m]), 95))


def problem(light, white, rough):
    """Why a photo can't be measured, or ''."""
    if white > 0.002:
        return "overexposed"
    if float(np.median(light.max(-1))) < 0.004:
        return "too dark"
    if rough > NOT_PLAIN:
        return "not a plain target"
    return ""


# ------------------------------------------------------------------ the fit
def _shape(r, size):
    return 0.5 + 0.5 * np.cos(np.pi * np.minimum(r / size, 1))


def _darkening(r, focal35):
    """What the lens's darker corners can look like: each steeper towards the corners."""
    t = (21.6333 / max(12.0, float(focal35 or 35))) ** 2
    return [np.log1p(t * r ** 2) / math.log1p(t), r ** 2, r ** 4, r ** 6, r ** 10]


def _fit(y, bases, wt):
    """Least squares of y = a + sum(x * basis) with every x >= 0 (tries which of them are needed)."""
    best = None
    n = len(bases)
    B = np.stack([np.ones_like(y), *bases], 1) * wt[:, None]
    Y = y * wt
    for pick in range(2 ** n):
        cols = [0] + [i + 1 for i in range(n) if pick >> i & 1]
        x = np.linalg.lstsq(B[:, cols], Y, rcond=None)[0]
        if (x[1:] < 0).any():
            continue
        e = float(((B[:, cols] @ x - Y) ** 2).sum())
        if best is None or e < best[0]:
            full = np.zeros(n + 1)
            full[cols] = x
            best = (e, full)
    return best


def measure(prof, focal35=None):
    """The hotspot in a profile: {"size": percent of the way to the corners, "rgb": percent more light
    in the middle in each channel, "bright": the mean of those, "colour": how far they are apart,
    "strength": the larger of the two, "dark": (RINGS, 3) the lens's own darkening}."""
    r = (np.arange(RINGS) + 0.5) / RINGS
    use = r < 0.97
    wt = np.sqrt(np.clip(r / 0.3, 0.3, 1))[use]           # few pixels in the middle, many further out
    dark = _darkening(r, focal35)
    fits = []
    for size in SIZES:
        bases = [_shape(r, size), *[-d for d in dark]]
        got = [_fit(prof[use, c], [b[use] for b in bases], wt) for c in range(3)]
        fits.append((sum(g[0] for g in got), float(size), [g[1] for g in got]))
    _e, size, xs = min(fits, key=lambda f: f[0])
    rgb = [100 * (math.exp(min(x[1], 3)) - 1) for x in xs]
    bright, colour = float(np.mean(rgb)), float(max(rgb) - min(rgb))
    return {"size": round(100 * size), "rgb": [round(v, 1) for v in rgb], "bright": round(bright, 1),
            "colour": round(colour, 1), "strength": round(max(bright, colour), 1),
            "dark": np.stack([sum(-x * d for x, d in zip(c[2:], dark)) for c in xs], 1)}


def level(strength):
    """0 none, 1 faint, 2 clear, 3 strong."""
    return sum(strength >= t for t in (FAINT, CLEAR, STRONG))


# ------------------------------------------------------------------ several photos
def together(lights, focal35=None):
    """measure() for photos of the same target at the same settings (light_of's pictures). "apart": how
    far the photos are from each other, percent; "picture": what is left in the middle once the lens's
    darker corners are taken off (small RGB, 1 = no hotspot)."""
    lights = [np.ascontiguousarray(np.rot90(a)) if a.shape[0] > a.shape[1] else a for a in lights]
    profs = [profile(a)[0] for a in lights]
    # each photo by itself brighter or darker: only the shape counts
    level_ = [p - p.mean(0) for p in profs]
    out = measure(np.mean(level_, 0), focal35)
    each = [measure(p, focal35)["strength"] for p in level_] if len(level_) > 1 else [out["strength"]]
    out["apart"] = round(max(each) - min(each), 1)
    h, w = lights[0].shape[:2]
    lg = np.mean([np.log(np.maximum(a if a.shape == lights[0].shape else cv2.resize(a, (w, h)), 1e-6)) for a in lights], 0)
    lg = (lg + lg[::-1, ::-1]) / 2                       # light from one side cancels out here too
    r = _radius(h, w)
    at = (np.arange(RINGS) + 0.5) / RINGS
    lg = lg - np.dstack([np.interp(r, at, out["dark"][:, c]) for c in range(3)])
    outer = (r > 0.62) & (r < 0.8)
    pic = np.exp(lg - np.median(lg[outer], axis=0))
    out["picture"] = cv2.GaussianBlur(pic.astype(np.float32), (0, 0), 2)
    return out


def _strength(rgb):
    return round(max(float(np.mean(rgb)), max(rgb) - min(rgb)), 1)


def across(found):
    """together()'s results at several apertures, [(f-number, result)] from the widest, corrected with
    each other: a hotspot doesn't get weaker when the lens is stopped down. What does is the lens's own
    darkening, which wide open can have a shape that looks like one."""
    out, least = [], math.inf
    for f, m in reversed(found):
        common = min(m["rgb"])
        least = min(least, common)
        rgb = [round(v - common + least, 1) for v in m["rgb"]]
        out.append((f, dict(m, rgb=rgb, bright=round(float(np.mean(rgb)), 1), strength=_strength(rgb))))
    return out[::-1]


def same_everywhere(found):
    """Whether it is about as strong at every aperture, as the light on the target would be."""
    s = [m["strength"] for _f, m in found]
    return len(s) > 2 and found[-1][0] >= 3 * found[0][0] and min(s) >= CLEAR and min(s) > 0.7 * max(s)
