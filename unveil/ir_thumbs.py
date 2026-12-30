"""Thumbnails that show a photo the way you edited it, or in a quick look for its filter
tag, instead of the camera's red picture. No GUI here.

RAW files are read straight at thumbnail size: the sensor values are averaged in blocks and
then go through the same colour code as a full-size photo, so the colours match Develop."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path

import cv2
import numpy as np

from . import core, develop_store as DS, library as LB, review_util as RU
from .core import C, H

VERSION = 1                       # raise it when the pictures change: old ones are made again
BORDER = 10                       # pixels load_photo leaves off a RAW photo's edges
SWAP = "Red/blue swap + auto levels (LifePixel, Kolari)"
# the look shown for a tagged RAW photo that has no edit yet. Tags that aren't here keep the
# camera's picture: visible light, full spectrum (depends on the lens filter) and night sky.
QUICK_LOOKS = {"550": SWAP, "590": SWAP, "665": SWAP, "720": SWAP,
               "850": "Infrared black & white - 850nm (bright foliage, dark sky)",
               "470": "Hyper color 470nm - natural colour, infrared tint",
               "uv": "UV - standard false colour (PTFE white balance)",
               "irchrome": "IR Chrome - soft red (Kolari IR Chrome filter)",
               "candy": "Candy Chrome - pink foliage, turquoise sky (Kolari Candy Chrome)",
               "blueir": "Blue + IR false colour (blue sky, gold foliage)"}
_PRESETS = {p["name"]: p for p in C.BUILTIN_PRESETS}


def enabled():
    return bool(core.load_state().get("infrared_thumbs", True))


def recipe(path, others=()):
    """(file, Develop settings) to draw a photo with, or None for the camera's picture.
    others: files that are the same photo (JPEG twin, cleaned copies); an edit on any counts."""
    if not enabled():
        return None
    for f in (path, *others):
        s = DS.get(f) if f else None
        if s and os.path.exists(f):
            return str(f), s
    look = _PRESETS.get(QUICK_LOOKS.get(LB.tags().get(path)))
    if look is None or not H.is_raw(Path(path)):
        return None
    return str(path), {"params": dict(copy.deepcopy(look.get("params") or {}), gamut="soft"),
                       "steps": copy.deepcopy(look.get("steps") or []),
                       "raw_wb": LB.wb_for(path, LB.tags().get(path))}


def _raw_wb(settings):
    LB.filter_wb()                                     # your own white balances have names too
    return core.RAW_WB_CHOICES.get(settings.get("raw_wb"), "as-shot")


def small_raw(path, raw_wb, long_side, soft_gamut=False, mono=False):
    """A RAW photo at `long_side` pixels or a little more, coloured as load_photo does (without
    noise reduction; averaging does that). Returns (uint16 RGB, width, height of the full photo)."""
    fr = H.RawFrame(Path(path))
    try:
        raw = fr.raw
        if not fr.bayer:
            raise ValueError("not a Bayer sensor")
        wb = H.resolve_wb(raw, H.parse_raw_wb(raw_wb))
        u16 = H.bayer_u16(raw)
        h, w = u16.shape
        u16 = u16[BORDER:h - BORDER, BORDER:w - BORDER]
        h, w = u16.shape
        n = max(1, max(h, w) // 2 // int(long_side))       # sites of one colour averaged each way
        size = (w // 2 // n, h // 2 // n)
        cols = np.asarray(raw.raw_colors_visible)
        desc = raw.color_desc.decode() if isinstance(raw.color_desc, bytes) else str(raw.color_desc)
        got = {}
        for i in (0, 1):
            for j in (0, 1):
                plane = np.ascontiguousarray(u16[i::2, j::2][:size[1] * n, :size[0] * n])
                got.setdefault(desc[int(cols[BORDER + i, BORDER + j])], []).append(
                    cv2.resize(plane, size, interpolation=cv2.INTER_AREA).astype(np.float32))
        cam = np.dstack([np.mean(got[c], 0) for c in "RGB"]) / 65535
        if mono:
            grey = np.clip((cam * H.wb_gains(raw, wb)).mean(2) / C.RAW_HEADROOM, 0, 1)
            out = H.finish_mono(grey, raw, 16)
        else:
            out = H.finish_camera_rgb(cam, raw, 16, wb, C.RAW_HEADROOM, soft_gamut=soft_gamut)
        turned = (out.shape[0] > out.shape[1]) != (h > w)
        return (out, h, w) if turned else (out, w, h)
    finally:
        fr.close()


def _load(path, settings, params, long_side):
    from . import video as V
    if H.is_raw(Path(path)):
        return *small_raw(path, _raw_wb(settings), long_side, params["gamut"] == "soft",
                         params["mono_raw"]), C.RAW_HEADROOM
    img = RU.load_rgb(path, 10 ** 6) if V.is_video(path) else C.load_photo(path)[0]
    h, w = img.shape[:2]
    s = long_side / max(h, w)
    if s < 1:
        img = cv2.resize(img, (max(1, round(w * s)), max(1, round(h * s))), interpolation=cv2.INTER_AREA)
    return img, w, h, 1.0


def draw(path, settings, long_side):
    """The photo with these Develop settings, small (uint8 RGB)."""
    return _draw(path, settings, long_side)[0]


def _draw(path, settings, long_side):
    """draw(), and the (width, height) of the photo at full size. As Develop shows it but for
    what can't be seen at this size: noise reduction, dust and healed spots."""
    from . import lenses as LN
    params = C.merge_params(copy.deepcopy(settings.get("params") or {}))
    params.update(nr_lum=0, nr_color=0)
    # a crop is enlarged to fill the picture, so read the photo that much bigger
    x0, y0, x1, y1 = params.get("crop") or (0, 0, 1, 1)
    part = min(1.0, max(0.1, x1 - x0, y1 - y0))
    img, w, h, headroom = _load(path, settings, params, long_side / part)
    if max(img.shape[:2]) > 1.2 * long_side / part:       # (blocks of sensor pixels only come in whole sizes)
        img = RU.fit(img, round(long_side / part), round(long_side / part))
    small_w = img.shape[1]
    ex = {}
    if params.get("lens_on") or params.get("flat") or params.get("flat_auto") or params.get("persp_v") or params.get("persp_h") \
            or params.get("local"):
        ex = LN.prepare_extras(params, LN.meta_for(path), path)
    work = C.to_float(C.prepare(img, dict(params, spots=[s for s in params.get("spots") or [] if s.get("kind") in ("fill", "eye")]), (), ex))
    steps = C.build_steps(params, settings.get("steps") or [], headroom)
    full_w, full_h = (max(1, round(n * w / small_w)) for n in work.shape[1::-1])
    if steps:
        ctx = C.measure(steps, work, full_w, C.mask_context(params, w, h, ex.get("focal35")))
        work = C.run_steps(work, steps, dict(ctx, scale=work.shape[1] / full_w, full_width=full_w, origin=(0, 0)))
    return (np.clip(work, 0, 1) * 255 + 0.5).astype(np.uint8), (full_w, full_h)


def _cache_file(got, thumb_dir, name=None):
    """Where a recipe's thumbnail is kept. name: the path the photo had before."""
    src, s = got
    if thumb_dir is None:
        return None
    try:
        st = os.stat(src)
    except OSError:
        return None
    auto = ""
    if (s.get("params") or {}).get("flat_auto"):                  # another flat field may fit by now
        from . import lenses as LN
        auto = LN.flat_now(s["params"], LN.meta_for(src), src)
    if (s.get("params") or {}).get("lens_on"):                    # another lens may have been set
        from . import my_lenses as ML
        mine = ML.store().of(src)
        lens = ML.store().get(mine["lens"]) if mine else None
        auto += json.dumps([mine, lens and lens["profile"]], sort_keys=True, default=str) if lens else ""
    what = auto + json.dumps([s.get("params"), s.get("steps"), str(_raw_wb(s))], sort_keys=True, default=str)
    key = f"{os.path.normcase(os.path.abspath(name or src))}|{st.st_size}|{int(st.st_mtime)}|{RU.TW}x{RU.TH}|ir{VERSION}|{what}"
    return Path(thumb_dir) / (hashlib.md5(key.encode("utf-8")).hexdigest() + ".jpg")


def cached(got, thumb_dir):
    """The thumbnail for a recipe if it has been made before, or None."""
    f = _cache_file(got, thumb_dir)
    return RU.read_thumb(f) if f is not None else None


def thumbnail(got, thumb_dir):
    """The thumbnail for a recipe (uint8 RGB), from the disk cache when it's there."""
    rgb = cached(got, thumb_dir)
    if rgb is None:
        rgb = RU.fit(draw(*got, max(RU.TW, RU.TH) * 2), RU.TW, RU.TH)
        f = _cache_file(got, thumb_dir)
        if f is not None:
            RU.write_thumb(f, rgb)
    return rgb


def sized(path, others=(), long_side=700):
    """A larger picture for a preview, as the thumbnail (or the camera's), and the
    (width, height) of the photo at full size."""
    return sized_as(recipe(path, others), path, long_side)


def sized_as(got, path, long_side):
    """sized(), drawn with this recipe (None: the camera's picture)."""
    if got is not None:
        try:
            rgb, size = _draw(*got, long_side)
            return RU.fit(rgb, long_side, long_side) if max(rgb.shape[:2]) > long_side else rgb, size
        except Exception as e:
            core.alog(f"No infrared picture of {Path(path).name}: {e}", "warning")
    rgb = RU.load_rgb(path, 10 ** 6)
    size = rgb.shape[1::-1]
    return RU.fit(rgb, long_side, long_side) if max(size) > long_side else rgb, size


def picture(path, others=(), long_side=700):
    return sized(path, others, long_side)[0] if recipe(path, others) else RU.load_rgb(path, long_side)


def full_picture(path, others=()):
    """The photo at full size (uint8 RGB), developed as Export would (a Darktable edit is
    drawn with Unveil's own RAW engine; AI noise reduction only if it was done before)."""
    from . import ai_noise as NR
    from . import batch as BT
    got = recipe(path, others)
    if got is None:
        return RU.load_rgb(path, 10 ** 6)
    if Path(got[0]).suffix.lower() in H.VIDEO_EXTS:
        return draw(*got, 10 ** 6)
    src, s = got
    params = C.merge_params(copy.deepcopy(s.get("params") or {}))
    raw = H.is_raw(Path(src))
    headroom = C.RAW_HEADROOM if raw else 1.0
    img, _info = NR.load(src, core.load_settings().get("map"), _raw_wb(s), headroom, params["gamut"] == "soft",
                         params["mono_raw"], NR.method_of(params), wait=False)
    out = BT.render(img, params, s.get("steps") or [], src, headroom)
    return (np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8)
