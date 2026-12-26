"""Red-eye correction for Unveil's Develop tab (no GUI here).

A flash close to the lens lights up the back of the eye. In an ordinary photo the
pupil turns red; in infrared, and in animals, it often just glows, in any colour.
Both are handled:

  find_pupil()  the glowing pupil nearest a click: its middle and radius
  fix()         darkens the glow inside a circle and takes its colour out, and keeps
                the small reflection of the light (the catchlight) and the iris

Colours are judged against what surrounds the eye, not against neutral grey, because
an infrared photo can be red all over before its white balance and look are applied.
"""
from __future__ import annotations

import math

import cv2
import numpy as np

WORK = 360                  # find_pupil looks at a copy no larger than this
RED_MIN = 0.22              # how much redder than its surroundings a red pupil is, at least
GLOW_MIN = 0.12             # and how much brighter a glowing one (1 = as bright as the surroundings)


def _smooth(lo, hi, x):
    t = np.clip((x - lo) / max(hi - lo, 1e-6), 0, 1)
    return t * t * (3 - 2 * t)


def _float(img):
    if img.dtype == np.uint8:
        return img.astype(np.float32) * (1 / 255)
    if img.dtype == np.uint16:
        return img.astype(np.float32) * (1 / 65535)
    return np.maximum(img.astype(np.float32), 0)


def _maps(f, around):
    """(redness 0..1, brightness) of every pixel, compared with the colour `around` the eye."""
    b = f / np.maximum(around, 1e-3)
    top = b.max(2)
    red = (b[..., 0] - np.maximum(b[..., 1], b[..., 2])) / np.maximum(top, 1e-3)
    return np.clip(red, 0, 1) * _smooth(0.03, 0.12, top), b.mean(2)      # (nearly black: only noise)


def _dist(h, w, cx, cy):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    return np.hypot(xx - cx, yy - cy)


def _round_part(mask, x, y):
    """The patch of mask holding the pixel (x, y), if it is round: (x, y, radius) or None."""
    h, w = mask.shape
    lab = cv2.connectedComponents(mask, connectivity=4)[1]
    part = (lab == lab[y, x]).astype(np.uint8)
    outline = max(cv2.findContours(part, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], key=len)
    bx, by, bw, bh = cv2.boundingRect(outline)
    if bx <= 0 or by <= 0 or bx + bw >= w or by + bh >= h:
        return None                                          # runs on past the window: not a pupil
    full = np.zeros_like(part)
    cv2.drawContours(full, [outline], -1, 1, -1)             # the catchlight's hole is part of it
    (px, py), pr = cv2.minEnclosingCircle(outline)
    pr += 0.5
    if full.sum() < 0.5 * math.pi * pr * pr:
        return None                                          # long or ragged: an eyelid, hair, lips
    if part[_dist(h, w, px, py) <= max(1.0, 0.5 * pr)].mean() < 0.6:
        return None                                          # hollow: the iris round a dark pupil
    return px, py, pr


def _red_pupil(red, d, r):
    """The reddest patch near the click. d: distance from the click, r: the search circle."""
    g = cv2.GaussianBlur(red, (0, 0), min(1.0, max(0.6, 0.06 * r)))
    floor = float(np.median(g))
    y, x = np.unravel_index(int(np.where(d <= max(1.5, 0.6 * r), g, -1).argmax()), g.shape)
    if g[y, x] - floor < RED_MIN:
        return None
    return _round_part((g > floor + 0.55 * (g[y, x] - floor)).astype(np.uint8), x, y)


def _bright_pupil(glow, d, r):
    """The glowing patch under the click, cut off from the rest by the darker iris. The lowest
    level that cuts it off is used, so a catchlight inside it isn't taken for the pupil."""
    g = cv2.GaussianBlur(glow, (0, 0), min(1.0, max(0.6, 0.06 * r)))
    floor = float(np.percentile(g, 5))
    y, x = np.unravel_index(int(np.where(d <= max(1.0, 0.15 * r), g, -1).argmax()), g.shape)
    if g[y, x] - floor < GLOW_MIN:
        return None
    for k in np.arange(0.2, 0.81, 0.06):
        got = _round_part((g > floor + k * (g[y, x] - floor)).astype(np.uint8), x, y)
        if got and got[2] >= 0.25 * r:
            return got
    return None


def _look(img, cx, cy, r, R):
    """find_pupil() in the window of half-size R only: (x, y, radius, which kind) or None."""
    h, w = img.shape[:2]
    x0, y0 = max(0, int(cx - R)), max(0, int(cy - R))
    x1, y1 = min(w, int(cx + R) + 1), min(h, int(cy + R) + 1)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    f = _float(img[y0:y1, x0:x1])
    s = min(1.0, WORK / max(f.shape[:2]))
    if s < 1:
        f = cv2.resize(f, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    d = _dist(*f.shape[:2], (cx - x0 + 0.5) * s - 0.5, (cy - y0 + 0.5) * s - 0.5)
    maps = _maps(f, np.median(f.reshape(-1, 3), 0))
    for which, find in enumerate((_red_pupil, _bright_pupil)):       # red first: a catchlight is bright too
        got = find(maps[which], d, r * s)
        if got:
            x, y, pr = got
            return (x + 0.5) / s - 0.5 + x0, (y + 0.5) / s - 0.5 + y0, max(1.0, pr / s * 1.08), which
    return None


def find_pupil(img, cx, cy, r):
    """The red or glowing pupil at a click on (cx, cy), searched with a circle of radius r:
    (x, y, radius) in the photo's pixels, or None if nothing there looks like one."""
    # the wide look sees enough skin to judge by even when the pupil is larger than the circle
    got = [g for g in (_look(img, cx, cy, r, max(12.0, r * k)) for k in (8.0, 3.0)) if g]
    if not got:
        return None
    x, y, pr, which = min(got, key=lambda g: g[3])
    if 16 * r > WORK:                                         # found on a smaller copy: once more, closer
        near = _look(img, x, y, pr, max(12.0, pr * 5))
        if near and near[3] == which and 0.6 < near[2] / pr < 1.6:
            x, y, pr, _ = near
    return x, y, pr


def reach(r):
    """How far from the middle fix() looks (pixels)."""
    return r * 2.2 + 2


def fix(f, cx, cy, r):
    """Darken the glowing pupil inside a circle of a float RGB image (changed in place)."""
    h, w = f.shape[:2]
    d = _dist(h, w, cx, cy)
    ring = (d > r * 1.15) & (d <= reach(r))
    core = d <= max(0.75, r * 0.6)
    if ring.sum() < 8 or not core.any():
        return
    src = np.maximum(f, 0)
    out = src[ring]
    lum = out.mean(1)
    # what the pupil should be like: as dark as the darkest things around it, and their colour
    dark = min(float(np.percentile(lum, 5)), 0.2 * float(np.median(lum)))
    tint = np.maximum(np.median(out[lum <= np.percentile(lum, 25)], 0), 1e-4)
    tint = (tint / tint.max()).astype(np.float32)
    grey = (src / np.maximum(tint, 0.05)).min(2)              # without the glow's own colour
    g0 = max(float(np.median(grey[core])), 1e-4)
    # only what glows, so an iris or eyelid inside the circle stays
    around = np.median(out, 0)
    red, glow = _maps(src, around)
    low_red, low_glow = float(np.median(red[ring])), float(np.percentile(glow[ring], 10))
    top_red, top_glow = float(np.median(red[core])), float(np.median(glow[core]))
    if top_red - low_red >= RED_MIN:
        m = _smooth(0.15, 0.4, (red - low_red) / (top_red - low_red))
    elif top_glow - low_glow >= GLOW_MIN:
        m = _smooth(0.1, 0.35, (glow - low_glow) / (top_glow - low_glow))
        middle = np.median(src[core], 0)
        apart = float(np.linalg.norm(middle - around))
        if apart > 0.08:                                      # bright skin isn't the glow: told apart by colour
            m = m * _smooth(0.25, 0.6, np.linalg.norm(src - around, axis=2) / apart)
    else:
        m = np.ones((h, w), np.float32)
    m = cv2.GaussianBlur(m.astype(np.float32), (0, 0), max(0.6, 0.06 * r))
    m *= _smooth(0, 1, (r * 1.12 - d) / max(1.0, r * 0.2) + 0.5)
    catch = _smooth(g0 + 0.25 * (1 - g0), g0 + 0.6 * (1 - g0), grey)[..., None] if g0 < 0.95 else 0.0
    new = np.minimum(grey * min(1.0, dark / g0), max(dark, 1e-4) * 2)[..., None] * tint
    new = new * (1 - catch) + src * catch
    f[...] = f * (1 - m[..., None]) + new * m[..., None]
