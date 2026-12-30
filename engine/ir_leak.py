"""Light leaks: what RAW photos taken with the lens cap on (or the body cap) show. A full-spectrum camera
sees infrared, which gets through plastic caps, mounts and seals that stop visible light.

A leak is smooth, uneven light in a photo that should be black. Everything is measured in the RAW data
above black, as a part of full brightness (1 = white). No GUI here."""
from __future__ import annotations

import numpy as np

SMALL = 144                       # long side of the pictures that are compared
FAINT, CLEAR, STRONG = 0.1, 1.0, 5.0      # % of full brightness where a leak counts as faint, clear, strong
ORDINARY = 0.05                   # fine detail, as a part of the light: an ordinary photo, not one with the cap on
SHORT = 0.6                       # seconds; no leak shows in a shorter exposure, so that is an ordinary photo
SAME, OTHER = 0.9, 0.75           # how alike two pictures of one leak are when it stays in its place, or moves
APART = 1.4                       # zoom positions this far apart are different ones


def level(percent):
    """0 none, 1 faint, 2 clear, 3 strong."""
    return sum(percent >= x for x in (FAINT, CLEAR, STRONG))


EDGE = 16                         # the sensor's outermost photosites aren't looked at


def _colours(raw):
    """(row, column, colour letter, its black level) of the four photosites of the pattern."""
    cols, black = np.asarray(raw.raw_colors_visible), raw.black_level_per_channel
    desc = raw.color_desc.decode() if isinstance(raw.color_desc, bytes) else str(raw.color_desc)
    return [(i, j, desc[int(cols[EDGE + i, EDGE + j])], float(black[int(cols[EDGE + i, EDGE + j])])) for i in (0, 1) for j in (0, 1)]


def small(frame):
    """The sensor's picture, small, each colour by itself: height x width x 3, 0..1 above black. frame: an
    open RAW photo (ir_hotpixel_fix.RawFrame)."""
    import cv2
    raw, got = frame.raw, {}
    mos = raw.raw_image_visible
    for i, j, c, black in _colours(raw):
        plane = np.ascontiguousarray(mos[EDGE + i:-EDGE, EDGE + j:-EDGE][::2, ::2])
        plane = cv2.medianBlur(plane, 5).astype(np.float32)       # (long exposures are full of hot pixels)
        s = SMALL / max(plane.shape)
        size = max(1, round(plane.shape[1] * s)), max(1, round(plane.shape[0] * s))
        got.setdefault(c, []).append((cv2.resize(plane, size, interpolation=cv2.INTER_AREA) - black) / max(1.0, frame.white - black))
    h = min(a.shape[0] for v in got.values() for a in v)
    w = min(a.shape[1] for v in got.values() for a in v)
    return np.dstack([np.mean([a[:h, :w] for a in got[c]], 0) for c in "RGB"])


def _sensor(path):
    """small() of a photo file. None if the sensor isn't an ordinary one."""
    import ir_hotpixel_fix as H
    fr = H.RawFrame(path)
    try:
        return small(fr) if fr.bayer else None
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
            "detail": fine / max(float(np.median(np.abs(light))), 0.1 * (top - floor), 1e-4)}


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


# ------------------------------------------------------------------ taking a leak out of a photo
SURE = 0.6                        # how far the parts of a photo may disagree about how much of a leak is in it


def pattern(pics):
    """A leak's shape from small pictures of it: where the light falls, 1 in the brightest part."""
    import cv2
    out = []
    for p in pics:
        if p.shape != pics[0].shape:
            p = cv2.resize(p, pics[0].shape[1::-1], interpolation=cv2.INTER_AREA)
        p = p - np.percentile(p, 1, axis=(0, 1))
        out.append(p / max(1e-9, float(np.percentile(cv2.GaussianBlur(p, (0, 0), 2).mean(2), 99.5))))
    # noise would be printed into every photo
    return np.maximum(cv2.GaussianBlur(np.median(out, 0), (0, 0), 1.2), 0).astype(np.float32)


def amount(pic, shape):
    """(how much of a leak is in a small picture, 0..1 of full brightness; is that certain). Told from how the
    light changes from place to place: the photo's own subject changes it another way in every part of the
    photo and in every colour, the leak the same way in all of them."""
    import cv2
    if shape.shape != pic.shape:
        shape = cv2.resize(shape, pic.shape[1::-1], interpolation=cv2.INTER_LINEAR)
    pic_, shape_ = (cv2.GaussianBlur(x.astype(np.float32), (0, 0), 1.5) for x in (pic, shape))
    h, w = pic.shape[:2]
    steep = np.hypot(*np.gradient(shape_.mean(2)))
    use = steep > 0.15 * np.percentile(steep, 99.5)
    use[:3] = use[-3:] = use[:, :3] = use[:, -3:] = False
    got, size = [], []
    for c in range(3):
        leak, light = np.stack(np.gradient(shape_[..., c]), -1), np.stack(np.gradient(pic_[..., c]), -1)
        for y in range(0, h, 24):
            for x in range(0, w, 24):
                m = use[y:y + 24, x:x + 24]
                if m.sum() < 60:
                    continue
                a, b = leak[y:y + 24, x:x + 24][m].ravel(), light[y:y + 24, x:x + 24][m].ravel()
                wt = np.ones_like(a)
                for _ in range(8):                         # the subject's edges count for less and less
                    k = float((wt * a * b).sum() / max(1e-15, float((wt * a * a).sum())))
                    e = np.abs(b - k * a)
                    wt = 1 / (1 + (e / (1.5 * np.median(e) + 1e-9)) ** 2)
                got.append(k)
                size.append(float((a * a).sum()) ** 0.5)
    if len(got) < 6:
        return 0.0, False
    order = np.argsort(got)
    got, part = np.array(got)[order], np.cumsum(np.array(size)[order]) / sum(size)
    low, middle, high = (float(got[min(len(got) - 1, np.searchsorted(part, q))]) for q in (0.2, 0.5, 0.8))
    if middle <= 0:
        return 0.0, False
    # nowhere may less than nothing be left
    most = float(np.percentile((pic_ + 0.001)[shape_ > 0.2] / shape_[shape_ > 0.2], 2)) if (shape_ > 0.2).any() else middle
    return max(0.0, min(middle, most)), (high - low) / middle <= SURE


def take_out(frame, shape, much):
    """Take a leak out of an open RAW photo's data. much: its brightest part, 0..1 of full brightness."""
    import cv2
    from ir_hotpixel_fix import in_strips
    raw = frame.raw
    mos = raw.raw_image_visible
    h, w = mos.shape
    for i, j, c, black in _colours(raw):
        plane, leak = mos[i::2, j::2], shape[..., "RGB".index(c)] * np.float32(much * (frame.white - black))
        xs = ((np.arange(j, w, 2, dtype=np.float32) + 0.5 - EDGE) * leak.shape[1] / (w - 2 * EDGE) - 0.5)[None]

        def strip(a, b):
            ys = ((np.arange(i + 2 * a, i + 2 * b, 2, dtype=np.float32) + 0.5 - EDGE) * leak.shape[0] / (h - 2 * EDGE) - 0.5)[:, None]
            off = cv2.remap(leak, np.repeat(xs, b - a, 0), np.repeat(ys, xs.shape[1], 1), cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_REPLICATE)
            old = plane[a:b].astype(np.float32)
            # black stays black, and what was white stays white
            new = np.where(old >= 0.99 * frame.white, old, np.maximum(old - off, np.minimum(old, black)))
            plane[a:b] = (new + 0.5).astype(plane.dtype)
        in_strips(strip, plane.shape[0])
