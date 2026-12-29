"""Light leaks: what RAW photos taken with the lens cap on (or the body cap) show. A full-spectrum camera
sees infrared, which gets through plastic caps, mounts and seals that stop visible light.

A leak is smooth, uneven light in a photo that should be black. Everything is measured in the RAW data
above black, as a part of full brightness (1 = white). No GUI here."""
from __future__ import annotations

import numpy as np

SMALL = 144                       # long side of the pictures that are compared
FAINT, CLEAR, STRONG = 0.1, 1.0, 5.0      # % of full brightness where a leak counts as faint, clear, strong
ORDINARY = 0.12                   # fine detail, as a part of the light: an ordinary photo, not one with the cap on
SAME, OTHER = 0.9, 0.75           # how alike two pictures of one leak are when it stays in its place, or moves
APART = 1.4                       # zoom positions this far apart are different ones


def level(percent):
    """0 none, 1 faint, 2 clear, 3 strong."""
    return sum(percent >= x for x in (FAINT, CLEAR, STRONG))


def _sensor(path):
    """The sensor's picture, small, each colour by itself: height x width x 3, 0..1 above black. None if the
    sensor isn't an ordinary one."""
    import cv2
    import ir_hotpixel_fix as H
    fr = H.RawFrame(path)
    try:
        if not fr.bayer:
            return None
        raw = fr.raw
        mos, cols = raw.raw_image_visible, np.asarray(raw.raw_colors_visible)
        black = raw.black_level_per_channel
        desc = raw.color_desc.decode() if isinstance(raw.color_desc, bytes) else str(raw.color_desc)
        got = {}
        for i in (0, 1):
            for j in (0, 1):
                c = int(cols[16 + i, 16 + j])
                plane = np.ascontiguousarray(mos[16 + i:-16, 16 + j:-16][::2, ::2])
                plane = cv2.medianBlur(plane, 5).astype(np.float32)       # (long exposures are full of hot pixels)
                s = SMALL / max(plane.shape)
                size = max(1, round(plane.shape[1] * s)), max(1, round(plane.shape[0] * s))
                small = cv2.resize(plane, size, interpolation=cv2.INTER_AREA)
                got.setdefault(desc[c], []).append((small - black[c]) / max(1.0, fr.white - black[c]))
        h = min(a.shape[0] for v in got.values() for a in v)
        w = min(a.shape[1] for v in got.values() for a in v)
        return np.dstack([np.mean([a[:h, :w] for a in got[c]], 0) for c in "RGB"])
    finally:
        fr.close()


def measure(pic):
    """What one small picture shows: {level: how far its
    brightest part is above its darkest, in % of full brightness, at (x, y) 0..1 of the brightest part, colour (red and blue
    against green there), detail}."""
    import cv2
    soft = cv2.GaussianBlur(pic, (0, 0), 2)
    light = soft.mean(2)
    floor = float(np.percentile(light, 1))
    top = float(np.percentile(light, 99.5))
    y, x = np.unravel_index(int(light.argmax()), light.shape)
    where = light >= floor + 0.6 * (float(light.max()) - floor)
    rgb = np.maximum(soft[where].mean(0), 1e-7)
    grey = pic.mean(2)
    fine = float(np.median(np.abs(grey - cv2.GaussianBlur(grey, (0, 0), 1))))
    # (above the darkest part: a warm sensor glows a little all over by itself)
    return {"level": 100 * (top - floor),
            "at": ((x + 0.5) / light.shape[1], (y + 0.5) / light.shape[0]),
            "red": float(rgb[0] / rgb[1]), "blue": float(rgb[2] / rgb[1]),
            "detail": fine / max(float(np.median(np.abs(light))), 1e-4)}


def look(path):
    """(small picture, what it shows, why it can't be used or "")."""
    from pathlib import Path
    import ir_hotpixel_fix as H
    if not H.is_raw(Path(path)):
        return None, None, "not a RAW photo"
    pic = _sensor(path)
    if pic is None:
        return None, None, "this kind of sensor isn't supported"
    m = measure(pic)
    if float(np.median(pic)) > 0.6:
        return pic, m, "far too bright for a photo with the cap on"
    return pic, m, ""


# ------------------------------------------------------------------ several photos of one camera
def alike(a, b):
    """How alike two leaks are in shape and place, up to 1."""
    import cv2
    if a.shape != b.shape:
        b = cv2.resize(b, a.shape[1::-1], interpolation=cv2.INTER_AREA)
    a, b = (cv2.GaussianBlur(x, (0, 0), 2).mean(2).ravel() for x in (a, b))
    a, b = a - a.mean(), b - b.mean()
    return float((a * b).sum() / max(1e-12, np.sqrt((a * a).sum() * (b * b).sum())))


def _groups(places):
    """Zoom positions that are far enough apart: [(lens, focal)] -> a number for each."""
    out, seen = [], []
    for lens, focal in places:
        for k, (l, f) in enumerate(seen):
            if l == lens and (not f or not focal or max(f, focal) / min(f, focal) < APART):
                break
        else:
            k = len(seen)
            seen.append((lens, focal))
        out.append(k)
    return out


def comes_in(shots):
    """Where the light gets in. shots: [(small picture, level %, lens, focal)] of one camera.
    "body" (it stays in its place with another lens or zoom position), "lens" (it moves), "one" (all taken
    the same way, so there is nothing to compare), "unclear", or "" when nothing leaks."""
    bad = [s for s in shots if level(s[1])]
    if not bad:
        return ""
    if all(not lens and not focal for _p, _l, lens, focal in bad):
        return "body"                                    # nothing in front of the camera but its cap
    at = _groups([(lens, focal) for _p, _l, lens, focal in bad])
    if len(set(at)) < 2:
        return "one"
    # each position's strongest photos: the weak ones may show other light
    best = []
    for k in set(at):
        mine = sorted((s for s, a in zip(bad, at) if a == k), key=lambda s: -s[1])
        best.append([s[0] for s in mine if s[1] >= 0.3 * mine[0][1]][:4])
    between = [alike(a, b) for i, x in enumerate(best) for y in best[i + 1:] for a in x for b in y]
    got = float(np.median(between))
    return "body" if got >= SAME else "lens" if got <= OTHER else "unclear"


def infrared(m):
    """Is a leak's light probably infrared? Beyond about 800 nm the sensor's three colours see nearly the same."""
    return max(1, m["red"], m["blue"]) / max(1e-6, min(1, m["red"], m["blue"])) < 1.4
