"""AI noise reduction for a developed photo (no GUI).

The model is NIND, a U-Net by Benoit Brummer (UCLouvain) trained on the Natural Image Noise
Dataset: real photos of the same scenes at low and high ISO. The model file is GPL-3.0 and
isn't part of Unveil: it is downloaded when someone asks for it.

It learned ordinary colour photos, so three things are done differently for infrared:
  * it sees the photo at its normal brightness: RAW files are developed two stops darker to
    keep what white balance pushed above white (headroom), and that is undone for the model
  * what is brighter than white, which the model can't show, comes from the "bright" photo
    given beside it, faded in just below white
  * broad colours stay the photo's own: on infrared the model drifts by a visible amount,
    so only what is finer than HOLD pixels is taken from it
"""
from __future__ import annotations

import cv2
import numpy as np

TILE, EDGE = 768, 32                # the model's fixed input size; what is thrown away at a tile's edges
HOLD = 24.0                         # pixels: broader colours than this stay the photo's own
FADE = (0.80, 0.95)                 # of white (as light): from the model's photo to the bright one


class Stopped(Exception):
    """Cancelled before it was finished."""


def _to_light(x):
    from ir_color import to_linear
    return to_linear(x)


def _to_gamma(x):
    return np.where(x < 0.018, 4.5 * x, 1.099 * np.power(np.maximum(x, 0.018), 0.45) - 0.099).astype(np.float32)


def _starts(n, step):
    return range(0, max(n, 1), step)


def _broad(light, small):
    """The broad colours of a photo, at 1/8 size."""
    return cv2.GaussianBlur(cv2.resize(light, small, interpolation=cv2.INTER_AREA), (0, 0), HOLD / 8,
                            borderType=cv2.BORDER_REFLECT_101)


def reduce_noise(img, run, headroom=1.0, bright=None, progress=None, stop=None):
    """The photo (uint16 RGB, as load_photo gives it) without its noise, in the same form.

    run(x): the model, float32 (1, 3, TILE, TILE) in 0..1 -> the same shape
    bright: the same photo, used where it is brighter than white (with headroom only; None:
    the photo itself)
    progress(0..1) after each tile; stop: a threading.Event, looked at before each tile."""
    h, w = img.shape[:2]
    hr = float(headroom)
    bright = img if bright is None else bright
    step = TILE - 2 * EDGE
    ys, xs = _starts(h, step), _starts(w, step)
    border = cv2.BORDER_REFLECT_101 if min(h, w) > TILE else cv2.BORDER_REFLECT
    padded = cv2.copyMakeBorder(img, EDGE, TILE, EDGE, TILE, border)
    done = np.empty((h, w, 3), np.uint16)               # the model's photo, at normal brightness
    n, k = len(ys) * len(xs), 0
    for y in ys:
        for x in xs:
            if stop is not None and stop.is_set():
                raise Stopped()
            part = padded[y:y + TILE, x:x + TILE].astype(np.float32) / 65535
            if hr != 1.0:
                part = _to_gamma(np.clip(_to_light(part) * hr, 0, 1))
            out = run(np.ascontiguousarray(part.transpose(2, 0, 1)[None]))[0].transpose(1, 2, 0)
            ch, cw = min(step, h - y), min(step, w - x)
            core = out[EDGE:EDGE + ch, EDGE:EDGE + cw]
            if not np.isfinite(core).all():
                raise RuntimeError("the noise reduction model gave no usable picture")
            done[y:y + ch, x:x + cw] = np.clip(core, 0, 1) * 65535 + 0.5
            k += 1
            if progress:
                progress(k / n)
    return _put_back(img, done, bright, hr)


def _put_back(img, done, bright, hr):
    """The model's photo with the photo's own broad colours, and its highlights above white."""
    h, w = img.shape[:2]
    small = (max(1, round(w / 8)), max(1, round(h / 8)))
    own, new = np.empty((h, w, 3), np.float32), np.empty((h, w, 3), np.float32)
    rows = range(0, h, 512)
    for y in rows:                                      # as light; a band at a time saves memory
        own[y:y + 512] = np.minimum(_to_light(img[y:y + 512].astype(np.float32) / 65535) * hr, 1)
        new[y:y + 512] = _to_light(done[y:y + 512].astype(np.float32) / 65535)
    e = 1e-4
    ratio = (_broad(own, small) + e) / (_broad(new, small) + e)
    del own
    out = np.empty_like(img)
    ratio = cv2.resize(ratio, (w, h), interpolation=cv2.INTER_LINEAR)
    for y in rows:
        light = np.clip(new[y:y + 512] * ratio[y:y + 512], 0, 1)
        if hr != 1.0:
            top = _to_light(bright[y:y + 512].astype(np.float32) / 65535) * hr
            t = np.clip((top.max(-1, keepdims=True) - FADE[0]) / (FADE[1] - FADE[0]), 0, 1)
            t = t * t * (3 - 2 * t)
            light = (light * (1 - t) + top * t) / hr
        out[y:y + 512] = np.clip(_to_gamma(light), 0, 1) * 65535 + 0.5
    return out
