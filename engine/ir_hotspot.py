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
ONE_SIDED = 4.0                   # percent; more than this is the light on the target, not the lens
WORDS = ("None", "Faint", "Clear", "Strong")


# ------------------------------------------------------------------ one photo
def _raw_light(path):
    """The light on the sensor (linear, camera colours, no white balance), small; and how much is white."""
    import ir_hotpixel_fix as H
    fr = H.RawFrame(path)
    try:
        if not fr.bayer:
            return None
        cam, white, _shape_ = _sensor(fr.raw, SMALL)
        return cam / 65535, white
    finally:
        fr.close()


def _sensor(raw, long_side):
    """(the sensor's picture made small, 0..65535; the part that is white; the photo's own size). Each
    colour is averaged by itself, so nothing has to be demosaiced."""
    import ir_hotpixel_fix as H
    u16 = H.bayer_u16(raw)
    h, w = u16.shape
    u16 = u16[16:h - 16, 16:w - 16]
    white = float((u16 >= 64000).mean())
    n = max(1, max(u16.shape) // 2 // long_side)
    size = (u16.shape[1] // 2 // n, u16.shape[0] // 2 // n)
    cols = np.asarray(raw.raw_colors_visible)
    desc = raw.color_desc.decode() if isinstance(raw.color_desc, bytes) else str(raw.color_desc)
    got = {}
    for i in (0, 1):
        for j in (0, 1):
            plane = np.ascontiguousarray(u16[i::2, j::2][:size[1] * n, :size[0] * n])
            got.setdefault(desc[int(cols[16 + i, 16 + j])], []).append(
                cv2.resize(plane, size, interpolation=cv2.INTER_AREA).astype(np.float32))
    return np.dstack([np.mean(got[c], 0) for c in "RGB"]), white, (h, w)


def small_photo(path, raw_wb, soft_gamut):
    """(a small picture of a photo without any edit, its own (height, width)): the same light and colours
    as C.load_photo's, about 15 times sooner for RAW files."""
    import ir_color as C
    import ir_hotpixel_fix as H
    path = Path(path)
    if H.is_raw(path):
        fr = H.RawFrame(path)
        try:
            if fr.bayer:
                cam, _white, shape = _sensor(fr.raw, 2 * SMALL)
                out = H.finish_camera_rgb(np.ascontiguousarray((cam + 0.5).astype(np.uint16)), fr.raw, 16,
                                          H.resolve_wb(fr.raw, H.parse_raw_wb(raw_wb)), C.RAW_HEADROOM, soft_gamut=soft_gamut)
                upright = (out.shape[0] > out.shape[1]) == (shape[0] > shape[1])
                return out, shape if upright else shape[::-1]
        finally:
            fr.close()
    img = C.load_photo(path, raw_wb=raw_wb, headroom=C.RAW_HEADROOM, soft_gamut=soft_gamut, denoise=False)[0]
    return img, img.shape[:2]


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
    import ir_hotpixel_fix as H
    s = SMALL / max(img.shape[:2])
    if img.dtype in (np.uint8, np.uint16) and img.ndim == 3:        # a table is quicker than the sum for each pixel
        most = np.iinfo(img.dtype).max
        table = C.to_linear(np.arange(most + 1, dtype=np.float32) / most).astype(np.float32)
        white = float((img.max(-1) >= 0.99 * most).mean())
        img = np.ascontiguousarray(img)
        lin = H.look_up(img, table) if most > 255 else cv2.LUT(img, table.reshape(1, -1))
    else:
        f = C.to_float(img)
        white = float((f.max(-1) >= 0.99).mean())
        lin = C.to_linear(np.clip(f, 0, 1)).astype(np.float32)
    if s < 1:
        lin = cv2.resize(lin, (max(2, round(lin.shape[1] * s)), max(2, round(lin.shape[0] * s))), interpolation=cv2.INTER_AREA)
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
    out["one_sided"] = one_sided(lg)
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


def one_sided(lg):
    """How much of a picture's logarithm comes from light that is stronger on one side, percent: a lens
    darkens and brightens the same on opposite sides of the middle."""
    lum = lg.mean(-1)
    return round(100 * (math.exp(float(np.percentile(np.abs(lum - lum[::-1, ::-1]), 90)) / 2) - 1), 1)


# ------------------------------------------------------------------ learning from ordinary photos
# What the photos of one lens have in common, whatever is in them, is the lens. Every photo says how the
# light changes from each point to the next; the subject's own edges are outliers there, and a sky that is
# darker on one side is a constant that is taken out. What is left points to or from the middle.
# (The idea of learning a camera's shading from many pictures is that of BaSiC, Peng et al. 2017,
# doi 10.1038/ncomms14836; this is another way to do it and has none of its code.)
WIDTHS = np.array([0.08, 0.13, 0.2, 0.32, 0.5, 0.75, 1.1])
DARK = np.array([2.0, 4.0, 6.0])
POINTS = 5000                     # measured in each photo
LEAST = 8                         # photos that are needed; with 5 the middle was up to 15% off, with 8 mostly under 5%


def slopes(light, seed=0):
    """How the light changes at POINTS places of a small linear picture, for learn(); None if there is too
    little in it to measure. (POINTS, 2: across and down, 6: distance, direction, brightness, green, blue, weight)"""
    h, w = light.shape[:2]
    top = light.max(-1)
    ok = (top < 0.9 * top.max()) & (light.min(-1) > max(3e-4, 0.03 * float(np.median(light))))
    ok = cv2.erode(ok.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    ok[:3] = ok[-3:] = False
    ok[:, :3] = ok[:, -3:] = False
    r = _radius(h, w)
    ok &= r > 0.02
    at = np.flatnonzero(ok)
    if len(at) < 0.1 * h * w:
        return None
    # the middle, where a hotspot is, is a small part of the photo: more of the points go there, and
    # each counts for less
    much = 1 / np.maximum(r.ravel()[at], 0.05)
    at = np.random.default_rng(seed).choice(at, POINTS, p=much / much.sum())
    lg = cv2.GaussianBlur(np.log(np.maximum(light, 1e-6)).astype(np.float32), (0, 0), 1.2)
    sig = np.dstack([lg.mean(-1), lg[..., 1] - lg[..., 0], lg[..., 2] - lg[..., 0]])
    half = math.hypot(w, h) / 2
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    out = np.empty((POINTS, 2, 6), np.float32)
    for i, (d, axis) in enumerate((((xx - (w - 1) / 2) / half, 1), ((yy - (h - 1) / 2) / half, 0))):
        out[:, i, 0] = r.ravel()[at]
        out[:, i, 1] = (d / np.maximum(r, 1e-6)).ravel()[at]
        out[:, i, 5] = np.maximum(out[:, i, 0], 0.05)
        out[:, i, 2:5] = (np.gradient(sig, axis=axis) * half).reshape(-1, 3)[at]
    return out


def _not_below(G, b):
    """The x >= 0 that is nearest to solving G x = b. For the brightness: a lens takes light away towards
    the corners and a hotspot adds some in the middle, so it never gets brighter on the way out. What does
    is in the photos, such as a dark subject in the middle of several."""
    x = np.maximum(np.linalg.solve(G, b), 0)
    for _ in range(300):
        for i in range(len(b)):
            x[i] = max(0.0, x[i] + (b[i] - G[i] @ x) / G[i, i])
    return x


def _learned(s):
    """(RINGS, 3) logarithm of red, green and blue by distance, from slopes() stacked."""
    r, way = s[..., 0, None], s[..., 1, None]
    at = ((np.arange(RINGS) + 0.5) / RINGS)[:, None]
    glow = np.exp(-(r / WIDTHS) ** 2) * (-2 * r / WIDTHS ** 2) * way
    dark = -DARK * r ** (DARK - 1) * way                   # darker corners, only for the brightness
    both = np.concatenate([glow, dark], -1).astype(np.float32)
    shapes = np.concatenate([np.exp(-(at / WIDTHS) ** 2), -at ** DARK], -1)
    curves = []
    for c in range(3):
        n = len(WIDTHS) + (0 if c else len(DARK))
        A, y = both[..., :n], s[..., 2 + c]
        e = y - np.median(y, axis=1, keepdims=True)
        f = None
        for _ in range(20):                                # edges count for less and less
            size = 0.7 * np.median(np.abs(e), axis=(1, 2), keepdims=True) + 1e-3
            wt = s[..., 5] / (size ** 2 + e ** 2)
            tot = wt.sum(1, keepdims=True)
            am = (wt[..., None] * A).sum(1, keepdims=True) / tot[..., None]
            ym = (wt * y).sum(1, keepdims=True) / tot
            B, Y = (A - am).reshape(-1, n), (y - ym).ravel()
            BW = B * wt.reshape(-1, 1)
            G = (BW.T @ B).astype(np.float64)
            G += 3e-4 * np.trace(G) / n * np.eye(n)
            b = (BW.T @ Y).astype(np.float64)
            x = np.linalg.solve(G, b) if c else _not_below(G, b)
            e = (Y - B @ x.astype(np.float32)).reshape(y.shape)
            last, f = f, shapes[:, :n] @ x
            if last is not None and np.abs(f - last).max() < 1e-4:
                break
        curves.append(f - np.median(f[24:30]))
    lum, green, blue = curves
    red = lum - (green + blue) / 3
    return np.stack([red, red + green, red + blue], 1)


def learn(found, focal35=None):
    """The light a lens adds and takes away, from slopes() of LEAST or more ordinary photos: measure()'s
    result with "profile": (RINGS, 3) logarithms, and "apart": how far the photos disagree, percent."""
    s = np.stack(found)
    # each half of the photos by itself: half their difference is about how far off all of them may be
    a, b = _learned(s[::2]), _learned(s[1::2])
    use = slice(1, 34)
    off = np.abs(a - b)[use].mean(1) / 2
    return _result(_learned(s), focal35, round(100 * float(np.sqrt((off ** 2).mean())), 1))


def _result(prof, focal35, apart):
    out = measure(prof, focal35)
    out.update(profile=prof, apart=apart)
    h, w = 160, 240
    out["picture"] = np.exp(spread(prof - out["dark"], h, w)).astype(np.float32)
    out["picture"] /= np.median(out["picture"][(_radius(h, w) > 0.62) & (_radius(h, w) < 0.8)], axis=0)
    return out


JOIN = 4                          # apertures it takes to use them for each other
EASE = 0.3                        # how far the colour may bend from one stop to the next, against its uncertainty


def _joined(stops, profs, counts):
    """The profiles of several apertures, corrected with each other: a hotspot's colour changes gradually
    from stop to stop, so what jumps up and down is the photos. On photos with a known hotspot added this
    took a quarter to a third off the errors that differ between apertures. Brightness is left alone,
    because the dark corners do change suddenly when a wide lens is stopped down."""
    f = np.asarray(stops, float)
    x, n = 2 * np.log2(f), len(f)
    bend = np.zeros((n - 2, n))
    for i in range(n - 2):
        a, b = x[i + 1] - x[i], x[i + 2] - x[i + 1]
        free = 0.15 if f[i] < 1.8 else 0.3 if f[i] < 2.5 else 1.0      # wide open more can change
        bend[i, i:i + 3] = free / a, -free * (1 / a + 1 / b), free / b
    sure = np.diag(np.asarray(counts, float) / np.mean(counts))
    mix = np.linalg.solve(sure + bend.T @ bend / EASE ** 2, sure)
    p = np.asarray(profs, float)
    lum = p.mean(-1, keepdims=True)
    return lum + np.einsum("ij,jrc->irc", mix, p - lum)


def join(found, focal35=None):
    """learn()'s results at several apertures, [(f-number, result, photos)] from the widest, corrected with
    each other. As many results."""
    if len(found) < JOIN:
        return [m for _f, m, _n in found]
    profs = _joined([f for f, _m, _n in found], [m["profile"] for _f, m, _n in found], [n for _f, _m, n in found])
    return [_result(p, focal35, m["apart"]) for p, (_f, m, _n) in zip(profs, found)]


def lens_shaped(prof):
    """A profile as only a lens can have it: its brightness falls, or stays, on the way out."""
    at = ((np.arange(RINGS) + 0.5) / RINGS)[:, None]
    A = np.concatenate([np.exp(-(at / WIDTHS) ** 2), -at ** DARK, np.ones_like(at), -np.ones_like(at)], 1)
    lum, wt = prof.mean(1), np.maximum(at, 0.05)
    x = _not_below((A * wt).T @ A + 1e-6 * np.eye(A.shape[1]), (A * wt).T @ lum)
    return prof + (A @ x - lum)[:, None]


def profile_of(fmap):
    """A flat field map's profile."""
    lg = np.log(np.maximum(fmap, 1e-4))
    lg = (lg + lg[::-1, ::-1]) / 2
    r = _radius(*lg.shape[:2])
    p = np.array([np.median(lg[np.abs(r - (k + 0.5) / RINGS) < 0.6 / RINGS + 0.005], axis=0) for k in range(RINGS)])
    return p - np.median(p[24:30], axis=0)


def only_spot(fmap, focal35=None):
    """The hotspot alone in a flat field map, without the lens's own dark corners: (map or None if there is
    none to take off, measure()'s result). Its colour goes completely, its brightness as far as the middle
    stands out."""
    p = profile_of(fmap)
    m = measure(p, focal35)
    if m["colour"] < FAINT and m["bright"] < CLEAR:
        return None, m
    at = (np.arange(RINGS) + 0.5) / RINGS
    light = np.mean([np.log1p(max(v, 0) / 100 * _shape(at, m["size"] / 100)) for v in m["rgb"]], 0)
    return np.exp(spread(light[:, None] + p - p.mean(1, keepdims=True), *fmap.shape[:2])).astype(np.float32), m


SURE = 0.4                        # so much of a hotspot has to show, in every part of the photo


def amount(light, spot):
    """How much of a hotspot (a map from only_spot, of the same lens at another setting) is in a photo, by its colour in
    the smooth areas: (part, 0 to 1; whether every part of the photo says so). light: from light_in()."""
    import ir_lens as L
    s = slopes(light, 1)
    if s is None:
        return 0.0, False
    prof = profile_of(L.turned_as(spot, light.shape))
    colour = prof[:, 2] - prof[:, 0]
    if np.ptp(colour) < 0.02:                              # only brighter: a photo can't tell that from its subject
        return 0.0, False
    at = (np.arange(RINGS) + 0.5) / RINGS
    along = np.interp(s[:, 0, 0], at, np.gradient(colour, at))
    X, y, wt0 = along[:, None] * s[..., 1], s[..., 4], s[..., 5]

    def fit(k):
        x, v, w0 = X[k], y[k], wt0[k]
        a, e = 0.0, v - np.median(v, axis=0)
        for _ in range(30):                                # edges count for less and less
            size = 0.7 * float(np.median(np.abs(e))) + 1e-3
            w = w0 / (size ** 2 + e ** 2)
            xm, vm = (w * x).sum(0) / w.sum(0), (w * v).sum(0) / w.sum(0)
            a = float((w * (x - xm) * (v - vm)).sum() / max((w * (x - xm) ** 2).sum(), 1e-9))
            e = v - vm - a * (x - xm)
        return a
    side = ((np.arctan2(s[:, 1, 1], s[:, 0, 1]) + np.pi) / (np.pi / 2)).astype(int) % 4
    whole, parts = fit(slice(None)), [fit(side != k) for k in range(4)]
    return min(1.0, max(0.0, whole)), min(whole, *parts) >= SURE and max(parts) - min(parts) <= 0.5 * max(1.0, whole)


def improved(stops, maps):
    """Flat field maps of one lens and filter at several apertures (0: not known), from the widest, made
    better without their photos: light from one side, dips in the middle and marks go, and their colours are
    corrected with each other. As profiles."""
    profs = []
    for m in maps:
        profs.append(lens_shaped(profile_of(m)))
    return list(_joined(stops, profs, [1] * len(profs))) if len(profs) >= JOIN and all(stops) else profs


def spread(prof, h, w):
    """A profile as a picture."""
    r, at = _radius(h, w), (np.arange(RINGS) + 0.5) / RINGS
    return np.dstack([np.interp(r, at, prof[:, c]) for c in range(3)])
