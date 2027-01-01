"""The parts of an outdoor photo for Unveil's masks (no GUI): clear sky, clouds, poles and wires, plants,
ground, walls, water, people and the rest. Together they cover the photo once: at every place the
parts add up to 1, so neighbouring parts that each get a look of their own meet without a seam.

The sky model that ships with Unveil (see ir_smart.py) knows 150 kinds of thing. Its scores for them,
before it makes its choice, say roughly where each part is. What is done after that is not AI:

  * thin dark or bright lines against the sky (wires, poles, twigs) are much smaller than what the
    model can draw, so they are traced in the photo itself. Long and straight is a wire, the rest
    belongs to the plant it grows on
  * near every border the pixels are shared out again by colour and brightness
  * clouds are told from clear sky by brightness: clear sky is dark in infrared
"""
from __future__ import annotations

import cv2
import numpy as np

import ir_smart as S

SCORES = "/model.17/classifier/classifier.1/Conv_output_0"      # where the model has its scores, 1/8 of its size
PARTS = ("sky", "plants", "ground", "walls", "poles", "water", "people", "other")
KINDS = ("clearsky", "clouds", "plants", "ground", "walls", "poles", "water", "people")
# ADE20K's numbers for each part; what isn't named here is "other"
CLASSES = {
    "sky": (2,),
    "plants": (4, 9, 17, 29, 66, 72),                                            # tree grass plant field flower palm
    "ground": (3, 6, 11, 13, 16, 34, 46, 52, 53, 54, 59, 68, 91, 94, 121),       # floor road sidewalk earth mountain rock sand ...
    "walls": (0, 1, 5, 8, 14, 25, 32, 38, 42, 48, 51, 58, 61, 79, 84, 86, 88, 95, 106),   # wall building window door house fence ...
    "poles": (87, 93, 136),                                                      # streetlight pole traffic light
    "water": (21, 26, 60, 109, 113, 128),
    "people": (12, 92),
}


# ---------------------------------------------------------------- roughly where things are
def _scores(g, run, size=640):
    """(each part's share 0..1, shape (parts, h, w), sky by the night model) for a greyscale picture."""
    h, w = g.shape
    s = size / max(h, w)
    nh, nw = max(1, round(h * s)), max(1, round(w * s))
    page = np.full((size, size), 114 / 255, np.float32)
    page[:nh, :nw] = cv2.resize(g, (nw, nh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
    o = run(S.SKY_MODELS[0], {"images": np.repeat(page[None, None], 3, 1)}, also=SCORES)[-1][0].astype(np.float32)
    o = np.exp(o - o.max(0))
    o /= o.sum(0)
    p = np.stack([o[list(CLASSES[k])].sum(0) for k in PARTS[:-1]])
    p = np.concatenate([p, np.maximum(1 - p.sum(0, keepdims=True), 0)])
    # the grey beside the photo looks like sky: the cells at that border take after the last one inside
    cell = size // p.shape[1]
    for n, c in ((nh, p), (nw, p.transpose(0, 2, 1))):
        if n < size:
            last = max(0, n // cell - 1)
            c[:, last + 1:] = c[:, last:last + 1]
    # cells -> pixels of the page -> the picture, without the grey beside it
    return np.stack([cv2.resize(cv2.resize(c, (size, size), interpolation=cv2.INTER_LINEAR)[:nh, :nw], (w, h),
                                interpolation=cv2.INTER_LINEAR) for c in p])


def rough(g, run, night_sky=None):
    """(each part's share (parts, h, w), how much it is a night 0..1): the whole photo, and four overlapping quarters for what is small."""
    h, w = g.shape
    p = _scores(g, run)
    if max(h, w) > 900:
        th, tw = round(h * 0.58), round(w * 0.58)
        add, n = np.zeros_like(p), np.zeros((h, w), np.float32)
        for y in (0, h - th):
            for x in (0, w - tw):
                wy = np.minimum(np.arange(th) + 1 + (1e6 if y == 0 else 0), th - np.arange(th) + (1e6 if y else 0))
                wx = np.minimum(np.arange(tw) + 1 + (1e6 if x == 0 else 0), tw - np.arange(tw) + (1e6 if x else 0))
                k = np.minimum(1, np.minimum(wy[:, None] / (0.16 * h), wx[None] / (0.16 * w))).astype(np.float32)
                add[:, y:y + th, x:x + tw] += _scores(g[y:y + th, x:x + tw], run) * k
                n[y:y + th, x:x + tw] += k
        p = 0.5 * p + 0.5 * add / n
    night = 0
    if night_sky is not None:
        # a starry sky, and infrared clouds (which can look like water), are only known to the second sky
        # model. Well inside what it calls sky it is right, except about trees and poles
        r = max(3, max(h, w) // 60)
        inner = cv2.erode(night_sky, np.ones((2 * r + 1,) * 2, np.uint8), borderType=cv2.BORDER_REPLICATE)
        inner = cv2.GaussianBlur(inner, (0, 0), r / 3)
        # where the first model sees hardly any of that sky it is a night, and it takes stars for leaves
        agree = float(((p[0] + p[PARTS.index("water")]) * inner).sum() / max(inner.sum(), 1))
        night = min(max((0.84 - agree) / 0.06, 0), 1)
        inner = np.maximum(inner, night * night_sky)
        for j, k in enumerate(PARTS):
            if k != "sky":
                move = p[j] * (night_sky if k == "water" else inner * (night if k in ("plants", "poles") else 1))
                p[0] += move
                p[j] -= move
    return p, night


# ---------------------------------------------------------------- thin things against the sky
def _lines(m, length, n=48):
    """What of a picture (0/1) lies on a straight line of this length."""
    out = np.zeros_like(m)
    c, f = length // 2, m.astype(np.float32)
    for a in np.arange(n) * np.pi / n:
        k = np.zeros((length, length), np.uint8)
        dx, dy = c * np.cos(a), c * np.sin(a)
        cv2.line(k, (round(c - dx), round(c - dy)), (round(c + dx), round(c + dy)), 1)
        # a line may have small gaps: most of it must be there
        full = cv2.filter2D(f, cv2.CV_32F, k.astype(np.float32) / k.sum(), borderType=cv2.BORDER_REPLICATE) > 0.8
        if full.any():
            out |= cv2.dilate(full.astype(np.uint8), k)
    return out & cv2.dilate(m, np.ones((3, 3), np.uint8))


def thin_things(g, sky):
    """(wires, twigs), 0..1: thin things that stand out from the sky, though the model says sky there."""
    h, w = g.shape
    u = max(h, w) / 2000                   # sizes are for a photo of 2000 pixels
    r = max(2, round(4 * u))
    inside = (sky > 0.25).astype(np.float32)
    wires, twigs = np.zeros_like(g), np.zeros_like(g)
    if inside.mean() < 0.002:
        return wires, twigs
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1,) * 2)
    sm, box = cv2.GaussianBlur(g, (0, 0), 0.7), (12 * r + 1,) * 2
    n = cv2.blur(inside, box) + 1e-3
    for way in (cv2.MORPH_BLACKHAT, cv2.MORPH_TOPHAT):
        hat = cv2.morphologyEx(sm, way, k)
        lo = np.maximum(0.018, 2.2 * cv2.blur(np.minimum(hat, 0.05) * inside, box) / n)       # more than is usual around it
        t = np.clip((hat - lo) / (1.2 * lo), 0, 1) * np.clip(sky * 4 - 1, 0, 1)
        on = (t > 0.1).astype(np.uint8)
        line = cv2.dilate(_lines(on, max(15, round(190 * u)) | 1), np.ones((3, 3), np.uint8))
        wires = np.maximum(wires, t * line)
    # twigs and leaves are darker than the sky (bright specks are cloud), and can be a little wider
    r = round(2.2 * r)
    hat = cv2.morphologyEx(sm, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1,) * 2))
    twigs = np.clip(hat / 0.06 - 0.8, 0, 1) * np.clip(sky * 4 - 1, 0, 1) * (1 - wires)
    # a twig grows on something; specks in the middle of the sky are cloud
    land = cv2.dilate((sky < 0.5).astype(np.uint8), np.ones((5, 5), np.uint8))
    count, lab = cv2.connectedComponents(((twigs > 0.1) | (land > 0)).astype(np.uint8), connectivity=8)
    keep = np.zeros(count, bool)
    keep[np.unique(lab[land > 0])] = True
    keep[0] = False
    return wires, twigs * keep[lab]


# ---------------------------------------------------------------- borders
def share_out(x, p):
    """Share out the pixels near every border again: which of the parts next to it does a pixel look
    like? The same idea as ir_smart.redraw_edge, for any number of parts."""
    n, h, w = p.shape
    r = max(3, max(h, w) // 60)
    best = p.argmax(0)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1,) * 2)
    far = dict(borderType=cv2.BORDER_REPLICATE)
    lab = cv2.cvtColor(S.balanced(x), cv2.COLOR_RGB2LAB)
    sq = (lab * lab).sum(2)
    q = (6 * r + 1,) * 2
    fine = (q[0] // 4 | 1,) * 2
    score, sure_any = np.full_like(p, -1e3), np.zeros((h, w), bool)
    for i in range(n):
        b = (best == i).astype(np.uint8)
        if not b.any():
            continue
        sure = cv2.erode(b, k, **far)
        sure_any |= sure > 0
        # what this part looks like around here: from where it is certain, or else from all of it
        f = np.where(cv2.blur(sure.astype(np.float32), q) > 1e-3, sure, b).astype(np.float32)
        m = cv2.blur(f, q)
        mu = cv2.blur(lab * f[..., None], q) / (m[..., None] + 1e-6)
        var = np.maximum(cv2.blur(sq * f, q) / (m + 1e-6) - (mu * mu).sum(2), 9.0)
        like = -0.5 * ((lab - mu) ** 2).sum(2) / var - 0.75 * np.log(var)
        said = 4.0 * cv2.GaussianBlur(np.minimum(p[i], 1), (0, 0), r / 3)
        score[i] = np.where(m > 1e-4, like + said, -1e3)
    score = np.maximum(score - score.max(0), -12)
    score = np.stack([cv2.GaussianBlur(c, (0, 0), 0.8) for c in score])
    e = np.exp(score)
    e /= e.sum(0)
    near = cv2.GaussianBlur((~sure_any).astype(np.float32), (0, 0), 2)
    hard = np.stack([(best == i).astype(np.float32) for i in range(n)])
    return hard * (1 - near) + e * near


# ---------------------------------------------------------------- clouds
def cloudiness(g, sky):
    """0..1 how much each place of the sky is cloud, or None when the sky is even (clear, or all grey)."""
    h, w = g.shape
    s = 300 / max(h, w)
    small = (max(8, round(w * s)), max(8, round(h * s)))
    v, k = cv2.resize(g, small, interpolation=cv2.INTER_AREA), cv2.resize(sky, small, interpolation=cv2.INTER_AREA) > 0.9
    if k.sum() < 60:
        return None
    y, x = np.mgrid[-1:1:small[1] * 1j, -1:1:small[0] * 1j].astype(np.float32)
    a = np.stack([np.ones_like(x), x, y, x * x, y * y, x * y], -1)[k]
    even = a @ np.linalg.lstsq(a, v[k], rcond=None)[0]
    if (v[k] - even).std() < 0.035:        # only the light of the horizon, or the lens's dark corners
        return None
    lo, hi = np.percentile(v[k], (10, 90))
    for _ in range(20):
        up = v[k] > (lo + hi) / 2
        if up.all() or not up.any():
            return None
        lo, hi = v[k][~up].mean(), v[k][up].mean()
    # beside a tree or a wire the pixels are part sky: they get what the sky next to them is
    sure = cv2.erode((sky > 0.95).astype(np.uint8), np.ones((7, 7), np.uint8), borderType=cv2.BORDER_REPLICATE)
    beside, n = np.zeros_like(g), np.zeros_like(g)
    for sg, wt in ((4, 1.0), (16, 1e-2), (64, 1e-4)):
        f = max(1, sg // 4)
        size = (max(1, w // f), max(1, h // f))
        a, b = (cv2.GaussianBlur(cv2.resize(m.astype(np.float32), size, interpolation=cv2.INTER_AREA), (0, 0), sg / f) for m in (g * sure, sure))
        beside += wt * cv2.resize(a, (w, h))
        n += wt * cv2.resize(b, (w, h))
    g = np.where(sure, g, np.where(n > 1e-7, beside / np.maximum(n, 1e-7), (lo + hi) / 2)).astype(np.float32)
    t = np.clip((cv2.GaussianBlur(g, (0, 0), max(h, w) / 1000) - lo) / max(hi - lo, 1e-3) * 1.4 - 0.2, 0, 1)
    return (t * t * (3 - 2 * t)).astype(np.float32)


# ---------------------------------------------------------------- all of it
# Checked on photos whose parts were marked by hand (COCO's, seen as grey ones like infrared): of the
# places with this much doubt nearly half are wrong, against a tenth of all places
DOUBT = 0.3
SIDE = 640                                     # the long side of the picture of doubts


def _doubts(p, out, traced):
    """Where the model wasn't sure: (0/1 picture, {kind: (share of its mask that is doubtful, the kind it may be instead)}).
    p: the model's shares, out: the finished parts, traced: what was found without the model."""
    h, w = p.shape[1:]
    s = min(1, SIDE / max(h, w))
    size = (max(1, round(w * s)), max(1, round(h * s)))
    small = lambda m: cv2.resize(m, size, interpolation=cv2.INTER_AREA)
    p = np.stack([small(c) for c in p])
    mine = {k: small(m) for k, m in out.items()}
    at = {k: PARTS.index({"clearsky": "sky", "clouds": "sky", "rest": "other"}.get(k, k)) for k in out}
    # how little the model gave to what the place has become. Beside every border that is so: too narrow to count
    d = 1 - sum(m * p[at[k]] for k, m in mine.items()) - small(traced)
    r = max(1, round(max(size) / 100))
    d = (cv2.GaussianBlur(d, (0, 0), 2) > DOUBT).astype(np.uint8)
    d = cv2.morphologyEx(d, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1,) * 2))
    about = {}
    for k, m in mine.items():
        if k != "rest" and m.sum() > 0:
            here = m * d
            other = (p * here).sum((1, 2))
            other[at[k]] = -1
            about[k] = float(here.sum() / m.sum()), PARTS[int(other.argmax())]
    return d.astype(np.float32), about


def find_parts(x, run, doubts=None):
    """{kind: mask 0..1} of what is in the photo. x: a working_copy(). They add up to 1 together with
    "rest" (vehicles, signs, things). Without clouds to tell apart there is "sky" instead of "clearsky".
    doubts: a dict that gets "map" and "about", see _doubts()."""
    g = cv2.cvtColor(S.balanced(x), cv2.COLOR_RGB2GRAY)
    at = {k: i for i, k in enumerate(PARTS)}
    # (the sky is asked of the same copy of the model, so it is in memory only once)
    p, night = rough(g, run, S.find_sky(x, lambda name, page: run(name, page, also=SCORES if name == S.SKY_MODELS[0] else "")))
    # water has no sky below it: what looks like that is cloud, or sky between branches
    under = np.maximum.accumulate((cv2.blur(p[at["sky"]], (9, 9)) > 0.6)[::-1], 0)[::-1]
    p[at["water"]] *= 1 - under
    if p[at["water"]].mean() < 0.015:
        p[at["water"]] = 0
    p /= p.sum(0) + 1e-6
    wires, twigs = thin_things(g, p[at["sky"]]) if night < 0.5 else (0, 0)      # (between stars everything looks like a twig)
    said, traced = p, np.zeros_like(g)
    p = share_out(x, p)
    for k, m in (("poles", wires), ("plants", twigs)):
        m = m * p[at["sky"]]
        traced += m
        p[at["sky"]] -= m
        p[at[k]] += m
    out = {k: p[i] for k, i in at.items()}
    out["rest"] = out.pop("other")
    c = cloudiness(g, out["sky"])
    if c is not None:
        out["clouds"] = out["sky"] * c
        out["clearsky"] = out.pop("sky") - out["clouds"]
    if doubts is not None:
        doubts["map"], doubts["about"] = _doubts(said, out, traced)
    return out
