"""What cleaning takes out of a photo besides hot pixels, in the worker that cleans it: a light leak, from
the RAW data, and the lens's infrared hotspot, from the picture made of it. Which photo needs what is
decided beforehand (unveil/fixes.py). No GUI here.

args.fixes: {file: {"hotspot": key, "near": the map is from another setting of the lens, "leaks": [(key, most)]}}, args.fix_maps: {key: small map}."""
from __future__ import annotations

import cv2
import numpy as np

import ir_hotspot as HS
import ir_leak as LK
from ir_hotpixel_fix import in_strips, look_up

SPOT_OFF = "hotspot taken off"
WHITE = 0.95                      # from here on (linear) a photo is overexposed: white has to stay white
AROUND = 1 / 36                   # the hotspot at a place comes from the light around it, this far (of the long side)
MOST = 0.7                        # at most this part of a colour is taken away: dark things keep their detail
_TABLES = []


def of(args, f):
    """What is to be done to this photo, or {}."""
    return getattr(args, "fixes", {}).get(str(f)) or {}


def take_leaks(frame, todo, args):
    """Take the light leaks out of a RAW photo's data, where it shows them. In words, or ""."""
    if not todo.get("leaks"):
        return ""
    much = 0.0
    for key, most in todo["leaks"]:
        shape = args.fix_maps[key]
        a, sure = LK.amount(LK.small(frame), shape)
        if sure and LK.FAINT <= 100 * a <= most:
            LK.take_out(frame, shape, a)
            much += 100 * a
    return f"light leak of {much:.1f}% taken out" if much else ""


def _around(img, linear):
    """The light around each place of a picture, linear and small."""
    h, w = img.shape[:2]
    k = min(1.0, 900 / max(h, w))
    small = cv2.resize(img, (max(1, round(w * k)), max(1, round(h * k))), interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(look_up(np.ascontiguousarray(small), linear), (0, 0), max(small.shape[:2]) * AROUND,
                            borderType=cv2.BORDER_REPLICATE)


def take_hotspot(img, todo, args):
    """Take the hotspot off a picture (uint8 or uint16, changed in place). In words, or "".

    It is stray light, added to what is there: a dark trunk in front of a bright sky gets as much of it as the sky.
    So it is subtracted: the flat field's share of the light around each place. On an even surface that is the
    same as dividing by the flat field; dividing leaves dark things in the middle blue."""
    import ir_color as C
    import ir_lens as L
    key = todo.get("hotspot")
    if not key:
        return ""
    h, w = img.shape[:2]
    spot, note = L.turned_as(args.fix_maps[key], img.shape), ""
    if todo.get("near"):
        a, sure = HS.amount(HS.light_in(img)[0], spot)
        todo["off"] = bool(sure)
        if not sure:
            return ""
        spot, note = spot ** a, f" ({100 * a:.0f}% of the nearest flat field's)"
    share = 1 - 1 / np.clip(spot, 0.05, None).astype(np.float32)
    top = np.iinfo(img.dtype).max
    if not _TABLES or _TABLES[0] != top:
        at = np.arange(65536, dtype=np.float32) / 65535
        _TABLES[:] = [top, C.to_linear(np.arange(top + 1, dtype=np.float32) / top).astype(np.float32),
                      (C.to_gamma(at) * top + 0.5).astype(img.dtype)]
    _top, linear, curve = _TABLES
    small = _around(img, linear)                       # the light the hotspot added, small...
    small *= cv2.resize(share, small.shape[1::-1], interpolation=cv2.INTER_LINEAR)
    sh, sw = small.shape[:2]
    xs = (np.arange(w, dtype=np.float32) + 0.5) * sw / w - 0.5
    wide = cv2.remap(small, np.repeat(xs[None], sh, 0), np.repeat(np.arange(sh, dtype=np.float32)[:, None], w, 1),
                     cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)        # ...and as wide as the picture

    def added(a, b):
        """That light in rows a to b of the picture."""
        y = np.clip((np.arange(a, b, dtype=np.float32) + 0.5) * sh / h - 0.5, 0, sh - 1)
        top_row = np.minimum(y.astype(int), max(0, sh - 2))
        out, t = wide[top_row], (y - top_row)[:, None, None]
        out += (wide[np.minimum(top_row + 1, sh - 1)] - out) * t
        return out

    def strip(a, b):
        lin, light = cv2.split(look_up(np.ascontiguousarray(img[a:b]), linear)), cv2.split(added(a, b))
        most = np.full(lin[0].shape, MOST, np.float32)
        for x, off in zip(lin, light):
            cv2.max(most, cv2.divide(off, cv2.max(x, 1e-6)), dst=most)
        part = cv2.divide(MOST, most)
        darkest = cv2.min(cv2.min(lin[0], lin[1]), lin[2])
        if darkest.max() > WHITE:
            part *= 1 - np.clip((darkest - WHITE) / (1 - WHITE), 0, 1)
        lin = cv2.merge([cv2.subtract(x, cv2.multiply(off, part)) for x, off in zip(lin, light)])
        img[a:b] = look_up(cv2.multiply(lin, (65535.0,) * 3 + (0.0,), dtype=cv2.CV_16U), curve)
    in_strips(strip, h, 64)
    return SPOT_OFF + note
