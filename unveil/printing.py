"""Printing, without the window: the choices, where photos go on the page, and each photo at the
size it is printed. The window and the printer itself are in print_window.py.

Lengths are millimetres from the paper's top left corner."""
from __future__ import annotations

import copy
import os
from collections import namedtuple
from pathlib import Path

import cv2
import numpy as np

import ir_export as X

from . import batch as BT, core, develop_store as DS, export_opts as EO, ir_thumbs as IT, review_util as RU
from .core import C, H

DPI = 300                         # photos are made at this many pixels per inch
SOFT = 150                        # fewer real pixels per inch than this look soft on paper
GRIDS = {1: (1, 1), 2: (1, 2), 4: (2, 2), 6: (2, 3), 9: (3, 3), 12: (3, 4), 20: (4, 5), 30: (5, 6)}  # upright page
PER_PAGE = {str(n): "1" if n == 1 else f"{n}, small" if n >= 20 else str(n) for n in GRIDS}
PAGE = {"auto": "Automatic", "portrait": "Portrait", "landscape": "Landscape"}
SIZES = {"fit": "As large as fits", "9x13": "9 \u00d7 13 cm", "10x15": "10 \u00d7 15 cm", "13x18": "13 \u00d7 18 cm",
         "15x20": "15 \u00d7 20 cm", "20x30": "20 \u00d7 30 cm", "30x40": "30 \u00d7 40 cm"}
FILL = {"whole": "Whole photo", "fill": "Fill the space (cuts edges off)"}
CAPTION = {"none": "None", "name": "File name"}
SHARPEN = {"off": "Off", "glossy": "Glossy paper", "matte": "Matte paper"}
COLOURS = {"printer": "Matched by the printer", "profile": "Matched with a paper profile"}
INTENT = {"perceptual": "Perceptual", "relative": "Relative colorimetric"}
DEFAULTS = {"printer": "", "paper": "", "page": "auto", "per_page": "1", "size": "fit", "fill": "whole", "margin": 10.0,
            "gap": 5.0, "turn": False, "repeat": 1.0, "caption": "none", "sharpen": "glossy", "strength": "standard",
            "colours": "printer", "profile": "", "intent": "perceptual"}
_LISTS = {"page": PAGE, "per_page": PER_PAGE, "size": SIZES, "fill": FILL, "caption": CAPTION, "sharpen": SHARPEN,
          "strength": EO.STRENGTH, "colours": COLOURS, "intent": INTENT}
RANGES = {"margin": (0, 50), "gap": (0, 30), "repeat": (1, 30)}
CAPTION_MM, TEXT_MM = 5.0, 3.0    # room under a photo for its caption, and the height of its letters
SMALLEST = 8.0                    # a photo's space can't be narrower than this

# what to print: its file, other files of the same photo, and its edit if that isn't the saved one
Item = namedtuple("Item", "path others settings", defaults=((), None))
# a photo on the page. crop: the part of the photo shown (0..1); turned: a quarter turn;
# reduced: the size asked for didn't fit
Place = namedtuple("Place", "x y w h turned crop reduced")


def clean(d):
    """All the choices, with the default for any that is missing or not understood."""
    out = dict(DEFAULTS)
    for k, v in (d if isinstance(d, dict) else {}).items():
        if k in _LISTS:
            if isinstance(v, str) and v in _LISTS[k]:
                out[k] = v
        elif k in RANGES:
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if v == v:
                out[k] = min(RANGES[k][1], max(RANGES[k][0], v))
        elif k == "turn":
            out[k] = bool(v)
        elif k in out:
            out[k] = str(v or "").strip()
    return out


def load():
    return clean(core.load_state().get("print"))


def save(o):
    core.save_state({"print": clean(o)})


# ================================================================ the page
def cells(o, paper, landscape):
    """The spaces for photos, [(x, y, w, h)], row by row. paper: (width, height) held upright."""
    pw, ph = sorted(paper, reverse=landscape)
    cols, rows = sorted(GRIDS[int(o["per_page"])], reverse=landscape)
    m, gap = o["margin"], o["gap"]
    w, h = (pw - 2 * m - gap * (cols - 1)) / cols, (ph - 2 * m - gap * (rows - 1)) / rows
    return [(m + c * (w + gap), m + r * (h + gap), w, h) for r in range(rows) for c in range(cols)]


def place(o, aspect, cell):
    """Where a photo (aspect: width / height) goes in its space."""
    x, y, w, h = cell
    if o["caption"] != "none":
        h -= CAPTION_MM
    best = None
    for turned in (False, True) if o["turn"] else (False,):
        a = 1 / aspect if turned else aspect
        bw, bh, reduced = w, h, False
        if o["size"] != "fit":
            bw, bh = sorted((float(n) * 10 for n in o["size"].split("x")), reverse=a >= 1)
            s = min(1.0, w / bw, h / bh)
            reduced = s < 0.999
            bw, bh = bw * s, bh * s
        kept_w, kept_h = 1.0, 1.0
        if o["fill"] == "fill":
            kept_w, kept_h = min(1.0, bw / bh / a), min(1.0, a * bh / bw)
        else:
            bw, bh = min(bw, bh * a), min(bh, bw / a)
        score = bw * bh * kept_w * kept_h
        if best is None or score > best[0] * 1.02:
            if turned:                                  # the crop is of the photo as it was before the turn
                kept_w, kept_h = kept_h, kept_w
            crop = ((1 - kept_w) / 2, (1 - kept_h) / 2, (1 + kept_w) / 2, (1 + kept_h) / 2)
            best = score, Place(x + (w - bw) / 2, y + (h - bh) / 2, bw, bh, turned, crop, reduced)
    return best[1]


def landscape(o, paper, aspects):
    """Whether this page is used lying down: as chosen, or as its photos come out larger."""
    if o["page"] != "auto":
        return o["page"] == "landscape"

    def area(lying):
        got = [place(o, a, c) for a, c in zip(aspects, cells(o, paper, lying))]
        return sum(p.w * p.h * (p.crop[2] - p.crop[0]) * (p.crop[3] - p.crop[1]) for p in got)
    return area(True) > area(False) * 1.02


def page(o, paper, aspects):
    """(landscape, [Place]) for the photos of one page."""
    lying = landscape(o, paper, aspects)
    return lying, [place(o, a, c) for a, c in zip(aspects, cells(o, paper, lying))]


def pages(o, n):
    """Which photos are on each page: [[index, ...], ...]."""
    k = int(o["per_page"])
    order = [i for i in range(n) for _ in range(int(o["repeat"]))]
    return [order[i:i + k] for i in range(0, len(order), k)]


def pixels_per_inch(p, size):
    """How many of the photo's own pixels (size: width, height) there are per inch of paper."""
    return size[0] * (p.crop[2] - p.crop[0]) / ((p.h if p.turned else p.w) / 25.4)


def problem(o, paper):
    """What stops printing with these choices, or ""."""
    low = CAPTION_MM if o["caption"] != "none" else 0
    if any(min(w, h - low) < SMALLEST for lying in (False, True) for _x, _y, w, h in cells(o, paper, lying)):
        return "There is no room for the photos: make the margin or the gap smaller, or put fewer on a page."
    if o["colours"] == "profile":
        return profile_problem(o["profile"])
    return ""


# ================================================================ colours
def profile_problem(path):
    from PIL import ImageCms
    if not path:
        return "Choose the paper's colour profile, or let the printer match the colours."
    try:
        kind = ImageCms.getOpenProfile(str(path)).profile.xcolor_space.strip()
    except Exception:
        return f"This colour profile can't be read: {path}"
    return "" if kind == "RGB" else f"This profile is for {kind} printing. Choose an RGB profile for your paper."


def to_profile(rgb, path, intent):
    """A photo (uint8 RGB, sRGB) in the numbers a printer needs for this paper."""
    import io
    from PIL import Image, ImageCms
    how = {"perceptual": ImageCms.Intent.PERCEPTUAL, "relative": ImageCms.Intent.RELATIVE_COLORIMETRIC}[intent]
    out = ImageCms.profileToProfile(Image.fromarray(rgb), io.BytesIO(X.icc_profile("srgb")), str(path),
                                    renderingIntent=how, outputMode="RGB",
                                    flags=0x2000)       # black point compensation (its name is new in Pillow 10.3)
    return np.asarray(out)


# ================================================================ the photos
def items(entries):
    """(Items, videos left out) for photos selected in the Library."""
    out, videos = [], 0
    for e in entries:
        if H.is_video(Path(e["path"])):
            videos += 1
        else:
            out.append(Item(str(e["path"]), tuple(str(f) for f in (e.get("twin"), *(e.get("outputs") or [])) if f)))
    return out, videos


def recipe(item):
    """(file, Develop settings) to print a photo with, or None for the camera's own picture. Its
    edit counts also while the Library is set to show the camera's pictures."""
    if item.settings is not None:
        return item.path, item.settings
    for f in (item.path, *item.others):
        s = DS.get(f)
        if s and os.path.exists(f):
            return f, s
    return IT.recipe(item.path)


def preview(item, long_side):
    """A small copy (uint8 RGB) and the (width, height) of the photo at full size."""
    return IT.sized_as(recipe(item), item.path, long_side)


def full(item, dt=None, stop=None):
    """The finished photo at full size, float RGB, as Export would save it.
    stop: a threading.Event that ends the AI noise reduction early (then it raises ai_noise.Stopped)."""
    got = recipe(item)
    if got is None:
        return C.to_float(RU.load_rgb(item.path, 10 ** 6))
    m = core.load_settings().get("map")
    return BT.developed(got[0], copy.deepcopy(got[1]), m if m and Path(m).is_file() else None, dt, stop)[0]


def uses_darktable(its):
    got = [recipe(i) for i in its]
    return any(g and H.is_raw(Path(g[0])) and BT.RAW_ENGINES.get(g[1].get("engine")) == "darktable" for g in got)


def picture(img, p, o):
    """A full-size photo ready for its place: cut, turned, at its printed size, sharpened and
    with its colours matched (uint8 RGB)."""
    h, w = img.shape[:2]
    x0, y0, x1, y1 = p.crop
    img = img[round(y0 * h):max(round(y0 * h) + 1, round(y1 * h)), round(x0 * w):max(round(x0 * w) + 1, round(x1 * w))]
    if p.turned:
        img = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    size = max(1, round(p.w / 25.4 * DPI)), max(1, round(p.h / 25.4 * DPI))
    small = size[0] <= img.shape[1]
    img = np.clip(cv2.resize(img, size, interpolation=cv2.INTER_AREA if small else cv2.INTER_CUBIC), 0, 1)
    out = (np.clip(X.sharpen(img, o["sharpen"], o["strength"]), 0, 1) * 255 + 0.5).astype(np.uint8)
    return to_profile(out, o["profile"], o["intent"]) if o["colours"] == "profile" else out
