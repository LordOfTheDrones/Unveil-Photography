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


def take_hotspot(img, todo, args):
    """Take the hotspot off a picture (uint8 or uint16, changed in place). In words, or ""."""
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
    gain = 1 / np.clip(spot, 0.05, None).astype(np.float32)
    top = np.iinfo(img.dtype).max
    if not _TABLES or _TABLES[0] != top:
        at = np.arange(65536, dtype=np.float32) / 65535
        _TABLES[:] = [top, C.to_linear(np.arange(top + 1, dtype=np.float32) / top).astype(np.float32),
                      (C.to_gamma(at) * top + 0.5).astype(img.dtype)]
    _top, linear, curve = _TABLES
    xs = ((np.arange(w, dtype=np.float32) + 0.5) * spot.shape[1] / w - 0.5)[None]

    def strip(a, b):
        ys = ((np.arange(a, b, dtype=np.float32) + 0.5) * spot.shape[0] / h - 0.5)[:, None]
        g = cv2.remap(gain, np.repeat(xs, b - a, 0), np.repeat(ys, w, 1), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        lin = look_up(np.ascontiguousarray(img[a:b]), linear)
        white = np.clip((lin.min(-1, keepdims=True) - WHITE) / (1 - WHITE), 0, 1)
        lin *= g + (1 - g) * white
        img[a:b] = look_up(cv2.multiply(lin, (65535.0,) * 3 + (0.0,), dtype=cv2.CV_16U), curve)
    in_strips(strip, h)
    return SPOT_OFF + note
