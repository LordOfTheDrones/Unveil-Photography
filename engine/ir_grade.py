"""Colour and finishing controls (no GUI): curves, colour grading, single colours,
vignette and defringe. Steps of the recipe in ir_color; all take and give float RGB 0..1
(as shown, not linear) and work the same on a small preview, a crop and the full photo.
"""
from __future__ import annotations

import cv2
import numpy as np

TABLE = 16384
CURVES = ("rgb", "r", "g", "b")
ZONES = ("shadows", "mid", "high", "all")
_LUMA = np.array([[0.299, 0.587, 0.114]], np.float32)


# ------------------------------------------------------------------ curves
def curve_points(points):
    """Points (x, y), 0..255, in order and at least 1 apart; a straight line if there are too few."""
    pts = []
    for x, y in sorted((min(255.0, max(0.0, float(p[0]))), min(255.0, max(0.0, float(p[1])))) for p in points or []):
        if not pts or x - pts[-1][0] >= 1:
            pts.append((x, y))
    return pts if len(pts) >= 2 else [(0.0, 0.0), (255.0, 255.0)]


def curve_table(points, n=TABLE):
    """The curve through the points as a table (0..1), without the bumps between points an
    ordinary spline makes: it only turns at a point (monotone cubic, Fritsch-Carlson)."""
    pts = curve_points(points)
    x, y = (np.array(v, np.float64) / 255 for v in zip(*pts))
    t = np.linspace(0, 1, n)
    if len(x) == 2:
        return np.interp(t, x, y).astype(np.float32)
    h, d = np.diff(x), np.diff(y) / np.diff(x)
    m = np.zeros(len(x))
    for i in range(1, len(x) - 1):
        if d[i - 1] * d[i] > 0:
            a, b = 2 * h[i] + h[i - 1], h[i] + 2 * h[i - 1]
            m[i] = (a + b) / (a / d[i - 1] + b / d[i])

    def end(h0, h1, d0, d1):
        s = ((2 * h0 + h1) * d0 - h0 * d1) / (h0 + h1)
        return 0.0 if s * d0 <= 0 else 3 * d0 if d0 * d1 <= 0 and abs(s) > 3 * abs(d0) else s
    m[0], m[-1] = end(h[0], h[1], d[0], d[1]), end(h[-1], h[-2], d[-1], d[-2])
    k = np.clip(np.searchsorted(x, t, side="right") - 1, 0, len(h) - 1)
    s = np.clip((t - x[k]) / h[k], 0, 1)
    out = (y[k] * (1 + 2 * s) * (1 - s) ** 2 + h[k] * m[k] * s * (1 - s) ** 2
           + y[k + 1] * s * s * (3 - 2 * s) + h[k] * m[k + 1] * s * s * (s - 1))
    return np.clip(out, 0, 1).astype(np.float32)


def is_straight(points):
    return curve_points(points) == [(0.0, 0.0), (255.0, 255.0)]


def curves_in_use(curves):
    """Only the channels whose curve changes something."""
    return {c: [[float(x), float(y)] for x, y in curve_points((curves or {})[c])]
            for c in CURVES if (curves or {}).get(c) and not is_straight(curves[c])}


def op_curve(img, curves):
    """Channel curves, then the RGB curve on all three."""
    import ir_color as C
    ramp = np.linspace(0, 1, TABLE, dtype=np.float32)
    every = curve_table(curves["rgb"]) if curves.get("rgb") else None
    tab = []
    for c in "rgb":
        v = curve_table(curves[c]) if curves.get(c) else ramp
        tab.append(v if every is None else np.interp(v, ramp, every).astype(np.float32))
    return C._lookup3(img, np.ascontiguousarray(np.stack(tab)))


# ------------------------------------------------------------------ colour grading
def _hue_rgb(hue):
    """The pure colour of a hue (degrees), with its brightness taken out."""
    h = (float(hue) % 360) / 60
    c = np.clip(np.array([abs(h - 3) - 1, 2 - abs(h - 2), 2 - abs(h - 4)], np.float32), 0, 1)
    return c - float(_LUMA[0] @ c)


def grade_in_use(grade):
    return any(abs(float(v[1])) > 0.01 or abs(float(v[2])) > 0.01 for v in (grade or {}).values())


def op_grade(img, grade, blend=50, balance=0):
    """Tint and brighten shadows, midtones, highlights and everything: grade is
    {zone: [hue 0..360, strength 0..100, brightness -100..100]}. blend: how much the zones
    overlap; balance: moves the line between shadows and highlights (+ = more is highlight)."""
    img = np.ascontiguousarray(img, np.float32)
    L = np.clip(img @ _LUMA[0], 0, 1)
    mid = 0.5 - 0.3 * float(balance) / 100
    soft = 0.12 + 0.38 * float(blend) / 100
    lo = _smooth((mid - L) / soft)                       # 1 in the shadows, 0 above the middle
    hi = _smooth((L - mid) / soft)
    zones = {"shadows": lo, "high": hi, "mid": 1 - lo - hi, "all": np.ones_like(L)}
    # pure black and pure white hardly take a tint
    room = np.clip(np.minimum((L + 0.04) / 0.16, (1.02 - L) / 0.16), 0, 1)
    out = img.copy()
    for name, w in zones.items():
        hue, strength, light = (float(v) for v in (grade or {}).get(name, (0, 0, 0)))
        if strength:
            tint = _hue_rgb(hue) * (0.5 * strength / 100)
            k = w * room
            for c in range(3):
                out[..., c] += k * tint[c]
        if light:
            out += (w * (0.3 * light / 100))[..., None]
    return np.clip(out, 0, 1, out=out)


def _smooth(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


# ------------------------------------------------------------------ single colours
POINT = {"color": [128, 128, 128], "range": 50, "hue": 0, "sat": 0, "light": 0}
POINT_MARGIN = 3


def _lab(img):
    return cv2.cvtColor(np.ascontiguousarray(np.clip(img, 0, 1), np.float32), cv2.COLOR_RGB2Lab)


def points_in_use(points):
    return [dict(POINT, **p) for p in points or [] if p.get("hue") or p.get("sat") or p.get("light")]


def point_weight(lab, point):
    """How much each pixel belongs to the point's colour, 0..1."""
    c0 = _lab(np.array([[point["color"]]], np.float32) / 255)[0, 0]
    r0 = float(np.hypot(c0[1], c0[2]))
    dL, da, db = lab[..., 0] - c0[0], lab[..., 1] - c0[1], lab[..., 2] - c0[2]
    if r0 > 4:                                           # along the colour's strength counts less than its hue
        ua, ub = c0[1] / r0, c0[2] / r0
        dc, dh = da * ua + db * ub, db * ua - da * ub
    else:
        dc, dh = da, db
    size = float(point.get("range", 50))
    d = np.sqrt((0.35 * dL) ** 2 + (0.5 * dc) ** 2 + dh ** 2)
    w = 1 - _smooth((d / (6 + 0.9 * size) - 0.35) / 0.65)
    if r0 > 4:                                           # never the opposite colour, however pale it is
        a, b = lab[..., 1], lab[..., 2]
        r = np.sqrt(a * a + b * b)
        off = np.degrees(np.arccos(np.clip((a * ua + b * ub) / np.maximum(r, 1e-3), -1, 1)))
        strong = float(_smooth(r0 / 12))                 # (a greyish pick has no clear hue to compare)
        w = w * (1 - strong * _smooth(r / 8) * _smooth((off - 0.5 * size - 10) / 35))
        w = w * (1 - strong * (1 - _smooth((r / r0 - 0.1) / 0.25)))          # nor plain grey
    return w


def op_points(img, points):
    """Change single colours picked from the photo: hue (degrees), saturation and
    lightness (-100..100), fading out towards colours that differ from the picked one."""
    pts = points_in_use(points)
    if not pts:
        return img
    lab = _lab(img)
    look = cv2.blur(lab, (5, 5), borderType=cv2.BORDER_REFLECT_101) if min(lab.shape[:2]) > 4 else lab   # not every speck of noise
    turn, sat, light = (np.zeros(lab.shape[:2], np.float32) for _ in range(3))
    for p in pts:
        w = point_weight(look, p)
        turn += w * float(p["hue"])
        sat += w * float(p["sat"]) / 100
        light += w * float(p["light"]) / 100
    return _shift(img, lab, turn, sat, light)


def _shift(img, lab, turn, sat, light):
    """Turn the hue (degrees) and change saturation and lightness (-1..1), given per pixel."""
    L, a, b = cv2.split(lab)
    k = np.maximum(1 + sat, 0)
    ang = np.deg2rad(turn)
    cos, sin = np.cos(ang) * k, np.sin(ang) * k
    l = np.clip(light, -1, 1)
    L2 = np.where(l < 0, L * (1 + 0.8 * l), L + (100 - L) * 0.8 * l)
    new = np.dstack([L2, a * cos - b * sin, a * sin + b * cos]).astype(np.float32)
    out = np.clip(cv2.cvtColor(new, cv2.COLOR_Lab2RGB), 0, 1)
    touched = (np.abs(turn) + np.abs(sat) + np.abs(light)) > 1e-4      # the rest stays exactly as it was
    return np.where(touched[..., None], out, img).astype(np.float32)


# ---------------------------------------------------------- foliage and skin
# Both are found in the photo as it is before the look colours it. Infrared reaches the blue
# channel but visible light through the filter hardly does, so plants have the lowest red/blue
# of the photo and a clear sky the highest. Skin is as bright in infrared, but how it differs from
# plants depends on filter, light and person: it is picked by a click.
FOLIAGE_BLUR = 2.0                 # photo pixels: not every speck of noise


def look_mask_margin(scale):
    return int(np.ceil(4 * FOLIAGE_BLUR * scale)) + 2


def _ratios(img, scale=1.0):
    """log red/green, log blue/green, log2 brightness (linear light)."""
    x = C_linear(img)
    sg = FOLIAGE_BLUR * scale
    if sg > 0.3 and min(x.shape[:2]) > 4:
        r = int(np.ceil(4 * sg)) * 2 + 1
        x = cv2.GaussianBlur(x, (r, r), sg, borderType=cv2.BORDER_REFLECT_101)
    r, g, b = cv2.split(np.maximum(x, 1e-4))
    lg = cv2.log(g)
    return cv2.log(r) - lg, cv2.log(b) - lg, cv2.log((r + g + b) / 3) * float(1 / np.log(2))


def C_linear(img):
    from ir_color import to_linear
    return np.ascontiguousarray(to_linear(np.clip(np.asarray(img, np.float32), 0, 1)), np.float32)


def foliage_stats(img, scale=1.0):
    """Where plants and sky sit in this photo (measured on the small copy)."""
    lr, lb, e = _ratios(img, scale)
    v = lr - lb
    v = v[e >= np.percentile(e, 5)]                       # (not the noise of the darkest places)
    lo, hi = float(np.percentile(v, 4)), float(np.percentile(v, 95))
    return {"lo": lo, "hi": hi, "on": float(_smooth((hi - lo - 0.25) / 0.35))}


def foliage_weight(ratios, st, size=50):
    lr, lb, _e = ratios
    t = (lr - lb - st["lo"]) / max(st["hi"] - st["lo"], 1e-3)
    edge = 0.15 + 0.6 * float(size) / 100
    return (1 - _smooth((t - edge + 0.2) / 0.4)) * float(st["on"])


MAX_SKIN = 8                       # picked places per photo


def skin_picks(skin):
    """The picked places as a list (1.13.0 stored a single one, without the outer list)."""
    if not skin:
        return []
    return [list(p) for p in skin] if isinstance(skin[0], (list, tuple)) else [list(skin)]


def skin_weight(ratios, skin, size=50):
    """skin: [log red/green, log blue/green, log2 brightness] of each picked place. Skin in the
    sun, in the shade and under a lamp differs, so whatever is close to one of them counts."""
    lr, lb, e = ratios
    out = np.zeros_like(lr)
    for p in skin_picks(skin):
        d = np.sqrt((lr - float(p[0])) ** 2 + (lb - float(p[1])) ** 2)
        w = 1 - _smooth((d / (0.05 + 0.005 * float(size)) - 0.35) / 0.65)
        out = np.maximum(out, w * (1 - _smooth((np.abs(e - float(p[2])) - 2.0) / 1.5)))
    return out


def skin_protected(ratios, skin, size=50, area=None):
    """skin_weight, only as far as the painted area (0..1, None: everywhere) goes."""
    w = skin_weight(ratios, skin, size)
    return w if area is None else w * area


def op_foliage(before, after, st, scale=1.0, hue=0, sat=0, light=0, size=50, skin=None, skin_amount=100, skin_size=50,
               skin_area=None):
    """Change only the plants of a photo coloured by a look, and keep skin from taking the look's
    foliage colour. before / after: the photo before and after the look. skin_area: where skin is
    protected (0..1 per pixel, None: everywhere)."""
    ratios = _ratios(before, scale)
    ws = skin_protected(ratios, skin, skin_size, skin_area) if skin and skin_amount else None
    out = after
    if hue or sat or light:
        w = foliage_weight(ratios, st, size)
        if ws is not None:
            w = w * (1 - ws)
        out = _shift(after, _lab(after), w * float(hue), w * float(sat) / 100, w * float(light) / 100)
    if ws is not None and (ws > 1e-4).any():
        L, a, b = cv2.split(_lab(out))
        k = ws * float(skin_amount) / 100
        tone = np.minimum(L / 65, 1) * _smooth((100 - L) / 15)     # a pale warm tone, none in black and white
        new = np.dstack([L, a + (0.1 * a + 9 * tone - a) * k, b + (0.1 * b + 14 * tone - b) * k]).astype(np.float32)
        new = np.clip(cv2.cvtColor(new, cv2.COLOR_Lab2RGB), 0, 1)
        out = np.where((k > 1e-4)[..., None], new, out).astype(np.float32)
    return out


# ------------------------------------------------------------------ vignette
def op_vignette(img, ctx, amount=0, size=50, feather=60):
    """Darken (-) or lighten (+) towards the corners of the finished (cropped) photo.
    size: how much of the middle stays as it is; feather: how soft the edge is."""
    h, w = img.shape[:2]
    sc = float(ctx.get("scale", 1.0))
    fw = float(ctx.get("full_width", w))
    fh = float(ctx.get("full_height") or h / max(sc, 1e-6))
    ox, oy = ctx.get("origin") or (0, 0)
    x = ((np.arange(w, dtype=np.float32) + ox + 0.5) / sc / fw * 2 - 1) ** 2
    y = ((np.arange(h, dtype=np.float32) + oy + 0.5) / sc / fh * 2 - 1) ** 2
    r = np.sqrt((y[:, None] + x[None, :]) * 0.5)         # an ellipse of the photo's shape, 1 in the corners
    soft = 0.05 + 0.95 * float(feather) / 100
    edge = 0.2 + 0.9 * float(size) / 100                  # the middle of the fall-off
    k = _smooth((r - (edge - soft / 2)) / soft) * (float(amount) / 100)
    if amount < 0:
        return np.clip(img * (1 + 0.85 * k)[..., None], 0, 1).astype(np.float32)
    return np.clip(img + (1 - img) * (0.75 * k)[..., None], 0, 1).astype(np.float32)


# ------------------------------------------------------------------ defringe
def defringe_margin(scale, radius=3.0):
    return int(np.ceil(12 * float(radius) * scale)) + 4     # (two blurs of 1.4 x radius, 4 sigma each)


def op_defringe(img, amount=0, radius=3.0, scale=1.0):
    """Take thin coloured edges away, whatever their colour (after a channel swap they can be
    any): where a colour stands out from its surroundings next to a strong edge, the colour
    of the surroundings is used. Brightness stays."""
    s = float(radius) * scale
    if amount <= 0 or s < 0.35 or min(img.shape[:2]) < 8:
        return img
    lab = _lab(img)
    L, a, b = cv2.split(lab)

    def blur(x, sig):
        return cv2.GaussianBlur(x, (0, 0), sig, borderType=cv2.BORDER_REFLECT_101)
    wide = 1.4 * s
    da, db = a - blur(a, wide), b - blur(b, wide)
    dev = np.sqrt(da * da + db * db)
    # strong brightness edges close by (a coloured flower on grass has none, or a soft one)
    k = 2 * max(1, int(round(s))) + 1
    box = np.ones((k, k), np.uint8)
    step = cv2.dilate(L, box, borderType=cv2.BORDER_REFLECT_101) - cv2.erode(L, box, borderType=cv2.BORDER_REFLECT_101)
    fringe = _smooth((dev - 3) / 9) * _smooth((blur(step, s) - 12) / 25)
    calm = 1 / (1 + (dev / 4) ** 4) + 1e-3                # colours that don't stand out count
    n = blur(calm, wide)
    ta, tb = blur(a * calm, wide) / n, blur(b * calm, wide) / n
    m = np.clip(blur(fringe, 0.5 * s) * 1.5, 0, 1) * (float(amount) / 100)
    out = np.dstack([L, a + (ta - a) * m, b + (tb - b) * m]).astype(np.float32)
    out = np.clip(cv2.cvtColor(out, cv2.COLOR_Lab2RGB), 0, 1)
    return np.where((m > 1e-3)[..., None], out, img).astype(np.float32)
