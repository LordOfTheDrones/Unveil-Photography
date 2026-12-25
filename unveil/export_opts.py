"""The choices for saving photos that aren't part of an edit: colour space, sharpening,
watermark and metadata. Develop's Export and Develop selected share them; they are kept in
Unveil's window state. With the defaults a photo is saved exactly as without them.
No GUI here (the controls are in export_panel.py)."""
from __future__ import annotations

import os
from pathlib import Path

import cv2
import numpy as np

import ir_export as X
import ir_xmp
import ir_hdr as HD

from . import core
from . import keywords as KW
from .core import C

SPACES = {"srgb": "sRGB", "srgb_icc": "sRGB, with its profile", "p3": "Display P3", "adobe": "Adobe RGB (1998)",
          "prophoto": "ProPhoto RGB"}
SHARPEN = {"off": "Off", "screen": "Screen", "glossy": "Glossy paper", "matte": "Matte paper"}
STRENGTH = {"low": "Low", "standard": "Standard", "high": "High"}
MARKS = {"none": "None", "text": "Text", "picture": "Picture"}
POSITIONS = {"br": "Bottom right", "bc": "Bottom centre", "bl": "Bottom left", "c": "Centre", "tr": "Top right",
             "tc": "Top centre", "tl": "Top left"}
COLOURS = {"auto": "White or black", "white": "White", "black": "Black"}
META = {"all": "Everything", "camera": "Camera details, no location", "copyright": "Author and copyright only",
        "none": "None"}
DEFAULTS = {"space": "srgb", "sharpen": "off", "strength": "standard",
            "mark": "none", "mark_text": "", "mark_file": "", "mark_pos": "br", "mark_size": 4.0, "mark_opacity": 60.0,
            "mark_colour": "auto", "meta": "all", "keywords": True, "author": "", "copyright": ""}
_LISTS = {"space": SPACES, "sharpen": SHARPEN, "strength": STRENGTH, "mark": MARKS, "mark_pos": POSITIONS,
          "mark_colour": COLOURS, "meta": META}
_RANGES = {"mark_size": (1, 50), "mark_opacity": (5, 100)}
MARK_KEYS = tuple(k for k in DEFAULTS if k.startswith("mark"))
META_KEYS = ("meta", "keywords", "author", "copyright")


def clean(d):
    """All the choices, with the default for any that is missing or not understood."""
    out = dict(DEFAULTS)
    d = d if isinstance(d, dict) else {}
    for k, v in d.items():
        if k in _LISTS:
            if isinstance(v, str) and v in _LISTS[k]:
                out[k] = v
        elif k in _RANGES:
            try:
                out[k] = min(_RANGES[k][1], max(_RANGES[k][0], float(v)))
            except (TypeError, ValueError):
                pass
        elif k == "keywords":
            out[k] = bool(v)
        elif k in out:
            out[k] = str(v or "").strip()
    if "keywords" not in d and out["meta"] in ("camera", "copyright"):
        out["keywords"] = False                         # chosen before Unveil 1.19, to say less
    return out


def load():
    return clean(core.load_state().get("export"))


def save(d):
    core.save_state({"export": clean(d)})


def marked(o):
    """Whether there is a watermark to draw."""
    return bool(o["mark"] == "text" and o["mark_text"] or o["mark"] == "picture" and o["mark_file"])


def problem(o):
    """What stops a photo from being saved with these choices, or ""."""
    if o["mark"] == "text" and not o["mark_text"]:
        return "Type the watermark's text, or set Watermark to None."
    if o["mark"] == "picture":
        if not o["mark_file"]:
            return "Choose the watermark's picture, or set Watermark to None."
        try:
            X.load_logo(o["mark_file"])
        except Exception:
            return f"The watermark's picture can't be opened: {o['mark_file']}"
    return ""


def suffix(o):
    """For the file name, so a copy with other choices doesn't replace the plain one."""
    if not o:
        return ""
    return ({"p3": "_P3", "adobe": "_AdobeRGB", "prophoto": "_ProPhoto"}.get(o["space"], "")
            + ("" if o["sharpen"] == "off" else f"_{o['sharpen']}") + ("_mark" if marked(o) else ""))


def describe(o):
    """The choices that aren't the default, in a few words ("" if there are none)."""
    bits = []
    if o["space"] != "srgb":
        bits.append(SPACES[o["space"]])
    if o["sharpen"] != "off":
        bits.append(f"sharpened for {SHARPEN[o['sharpen']].lower()} ({STRENGTH[o['strength']].lower()})")
    if marked(o):
        bits.append("watermark")
    if o["meta"] != "all":
        bits.append(f"metadata: {META[o['meta']][0].lower() + META[o['meta']][1:]}")
    elif o["author"] or o["copyright"]:
        bits.append("your author and copyright")
    if o["meta"] != "none" and o["keywords"] != (o["meta"] == "all"):
        bits.append("with keywords" if o["keywords"] else "without keywords")
    return ", ".join(bits)


def plain(o):
    """Whether photos are saved as if there were no such choices."""
    return not o or not describe(o)


def draw_mark(img, o):
    """The watermark on a photo (float32 RGB, changed in place)."""
    return X.watermark(img, o["mark_text"] if o["mark"] == "text" else "",
                       o["mark_file"] if o["mark"] == "picture" else "",
                       o["mark_pos"], o["mark_size"], o["mark_opacity"], o["mark_colour"])


def apply(img, o):
    """The finished photo, at the size it is saved, with sharpening, watermark and colour space."""
    img = C.to_float(img)                               # (a copy: the caller's photo stays as it is)
    img = X.sharpen(img, o["sharpen"], o["strength"])
    if marked(o):
        img = draw_mark(img, o)
    return X.convert(img, "srgb" if o["space"] == "srgb_icc" else o["space"])


def tags(o, meta):
    """The (main, exposure) tags Unveil writes itself, or None. meta: ir_meta.read of the photo."""
    if o["meta"] == "none":
        return None
    f = {}
    if o["meta"] == "camera":
        f = {k: meta.get(k) for k in ("make", "model", "lens", "iso", "fnumber", "focal", "focal35", "exposure",
                                      "taken")}
    for k in ("author", "copyright"):                   # yours, otherwise what the camera wrote
        f[k] = o[k] or (meta.get(k) if o["meta"] != "all" else "")
    if o["space"] != "srgb" or o["meta"] == "camera":
        f["colour_space"] = "srgb" if o["space"].startswith("srgb") else o["space"]
    main, sub = X.exif_tags(f)
    return (main, sub) if main or sub else None


def _keywords(src):
    """(the photo's keywords, whether the photo has any inside)."""
    try:
        return KW.for_export(src), bool(KW.inside(src))
    except Exception as e:                              # the photo itself is still saved
        core.alog(f"Couldn't read the keywords of {src}: {e}", "error", exc=True)
        return [], False


def _save_hdr(out, img, src, o, quality, meta, gain, xmp):
    """A JPEG with its gain map. Programs need its profile to show it right, so it always has one."""
    o = dict(o or DEFAULTS)
    if o["space"] == "srgb":
        o["space"] = "srgb_icc"
    h, w = img.shape[:2]
    size = (max(1, (w + 1) // 2), max(1, (h + 1) // 2))
    if gain.shape != size[::-1]:
        gain = cv2.resize(gain, size, interpolation=cv2.INTER_AREA)
    if marked(o):                                       # a watermark must not glow
        plain_, own = C.to_float(img), draw_mark(C.to_float(img), o)
        there = (np.abs(own - plain_).max(2) > 0.004).astype(np.float32)
        gain = np.where(cv2.resize(there, size, interpolation=cv2.INTER_AREA) > 0, 0, gain).astype(np.float32)
    out = Path(out)
    tmp = out.with_name(out.stem + ".hdr.part" + out.suffix)  # under the real name only once it is complete
    try:
        save_photo(tmp, img, src, o, quality, meta)
        HD.attach(tmp, gain, xmp)
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return out


def save_photo(out, img, src, o=None, quality=95, meta=None, hdr=None):
    """C.save_result with these choices and the photo's keywords (o: None or the defaults, and
    no keywords: exactly as without).
    hdr: the gain map of a photo with HDR on (ir_hdr.gain_map); only JPEG files hold it."""
    o = o or DEFAULTS
    words, had = ([], False) if o["meta"] == "none" else _keywords(src)
    xmp = ir_xmp.packet(words) if o["keywords"] else b""
    # keywords are written here, never copied: some may have been taken away in the Library
    no_copy = list(ir_xmp.EXIFTOOL_NAMES) if words or had else []
    if hdr is not None and Path(out).suffix.lower() in (".jpg", ".jpeg"):
        return _save_hdr(out, img, src, o, quality, meta, hdr, xmp)
    if plain(o):
        return C.save_result(out, img, src, quality=quality, keep_tags=no_copy, xmp=xmp)
    if meta is None:
        from . import lenses as LN
        meta = LN.meta_for(src)
    space = "srgb" if o["space"] == "srgb_icc" else o["space"]
    keep = [t for k, names in (("author", ("Artist", "XPAuthor", "Creator", "By-line")),
                               ("copyright", ("Copyright", "Rights", "CopyrightNotice"))) if o[k] for t in names]
    if o["space"] != "srgb":
        keep += ["ColorSpace", "InteropIndex"]
    return C.save_result(out, apply(img, o), src if o["meta"] == "all" else None, quality=quality,
                         icc=b"" if o["space"] == "srgb" else X.icc_profile(space), tags=tags(o, meta),
                         keep_tags=keep + no_copy, xmp=xmp)
