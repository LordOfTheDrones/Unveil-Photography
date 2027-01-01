"""Photo loading and labels for Unveil's Review tab (from the old Review tab)."""
from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

import cv2
import numpy as np

from .core import F, H
import ir_heif

VIDEO_EXTS = H.VIDEO_EXTS

TW, TH, PAD = 168, 112, 10                 # thumbnail size and spacing
SCALES = (1, 2, 3, 4)                      # how many times that the Library's larger thumbnails are
STATUS_TEXT = {"blurry": "Out of focus", "motion": "Motion blur", "soft": "Slightly soft",
               "ok": "Sharp", "night": "Night / astro", "dark": "Too dark", "blank": "No detail",
               "missed": "Focus missed face", "burst_soft": "Softer than burst",
               "error": "Couldn't read"}
STATUS_COLOR = {"blurry": "#e5534b", "motion": "#e0923a", "soft": "#d6c24a", "ok": "#57ab5a",
                "missed": "#e0923a", "burst_soft": "#d98b5f",
                "night": "#7d8590", "dark": "#7d8590", "blank": "#7d8590", "error": "#7d8590"}
DECISION_TEXT = {"keep": "Keeping", "delete": "Marked for deletion", "deleted": "Cleaned copies deleted"}
SHOW = {"To review (flagged, not decided)": "todo", "All flagged": "flagged",
        "Softer frames in bursts": "burst", "All bursts (sharpest marked \u2605)": "bursts",
        "Spot check (random sample)": "spot",
        "Marked for deletion": "marked", "Not judged (dark, blank, night)": "skipped",
        "Everything checked": "all"}
SORTS = ("Blurriest first", "File name", "Folder, then name", "Time taken")


def exif_text(r):
    """'1/100 s  f/4.5  ISO 3200  48 mm  (18-200mm f/3.5-5.6)' from a record's EXIF fields."""
    parts = []
    t = r.get("exposure")
    if t:
        parts.append(f"1/{round(1 / t)} s" if t < 1 else f"{t:g} s")
    if r.get("fnumber"):
        parts.append(f"f/{r['fnumber']:g}")
    if r.get("iso"):
        parts.append(f"ISO {r['iso']}")
    if r.get("focal"):
        parts.append(f"{r['focal']:g} mm")
    txt = "  ".join(parts)
    if r.get("lens"):
        txt += f"  ({r['lens']})"
    if r.get("shake_stops", 0) >= 1:
        txt += f"  - {r['shake_stops']:.1f} stops slower than the hand-holding rule"
    return txt


def load_rgb(path, long_side):
    """Colour copy (uint8 RGB) of a photo with its long side about `long_side`;
    raw files use their embedded JPEG preview."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext in VIDEO_EXTS:                        # a frame a little way in (past fades and focusing)
        from .video import info, read_frame
        rgb = read_frame(p, int(info(p)["frames"] * 0.1))
        h, w = rgb.shape[:2]
        s = long_side / max(h, w)
        if s < 1:
            rgb = cv2.resize(rgb, (max(1, round(w * s)), max(1, round(h * s))), interpolation=cv2.INTER_AREA)
        return rgb
    if ext in ir_heif.EXTS:
        rgb = ir_heif.load(p, long_side)[0]
        if rgb.dtype != np.uint8:
            rgb = cv2.convertScaleAbs(rgb, alpha=1 / 257)
        return fit(rgb, long_side, long_side) if max(rgb.shape[:2]) > long_side else rgb
    buf = None
    if ext in F.RAW_EXT:
        b = F.raw_preview_bytes(p)
        if b is not None:
            buf = np.frombuffer(b, np.uint8)
    elif ext in F.JPEG_EXT:
        buf = np.fromfile(str(p), np.uint8)
    img = None
    if buf is not None:
        for flag in (cv2.IMREAD_REDUCED_COLOR_8, cv2.IMREAD_REDUCED_COLOR_4,
                     cv2.IMREAD_REDUCED_COLOR_2, cv2.IMREAD_COLOR):
            img = cv2.imdecode(buf, flag)
            if img is None or max(img.shape[:2]) >= long_side * 0.9:
                break
    else:
        img = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        g = F.load_grey(p, long_side)
        img = cv2.cvtColor((g * 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    if img.dtype != np.uint8:
        img = (img / 257).astype(np.uint8)
    if ext in F.RAW_EXT:                          # the preview inside a raw file is stored unrotated
        img = F.orient_image(img, F.raw_orientation(p))
    h, w = img.shape[:2]
    s = long_side / max(h, w)
    if s < 1:
        img = cv2.resize(img, (max(1, round(w * s)), max(1, round(h * s))), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(img, cv2.COLOR_BGR2RGB)


def fit(rgb, w, h):
    ih, iw = rgb.shape[:2]
    s = min(w / iw, h / ih)
    if abs(s - 1) > 0.01:
        rgb = cv2.resize(rgb, (max(1, int(iw * s)), max(1, int(ih * s))),
                         interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
    return rgb


def thumb_path(src, thumb_dir, name=None, scale=1):
    """Where a photo's thumbnail is kept (None: nowhere). The Library, Review and Develop
    tabs use the same files, so each thumbnail is made once. name: the path the photo had before. scale: how many times
    TW x TH (the Library's larger thumbnails)."""
    if thumb_dir is None:
        return None
    try:
        st = os.stat(src)
    except OSError:
        return None
    # CR3 thumbnails were grey before 1.7.2
    key = (f"{os.path.normcase(os.path.abspath(name or src))}|{st.st_size}|{int(st.st_mtime)}|{TW * scale}x{TH * scale}|upright"
           + ("|colour" if str(src).lower().endswith(".cr3") else ""))
    return Path(thumb_dir) / (hashlib.md5(key.encode("utf-8")).hexdigest() + ".jpg")


def read_thumb(f):
    """A cached thumbnail (uint8 RGB), or None."""
    try:
        bgr = cv2.imdecode(np.fromfile(str(f), np.uint8), cv2.IMREAD_COLOR) if f.exists() else None
    except (OSError, cv2.error):
        return None
    return None if bgr is None else cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def write_thumb(f, rgb):
    """Written under another name first: another tab may be reading it."""
    ok, buf = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85])
    if ok:
        tmp = f.with_suffix(f".{threading.get_ident()}.tmp")
        try:
            buf.tofile(str(tmp))
            tmp.replace(f)
        except OSError:
            tmp.unlink(missing_ok=True)


def take_thumb(f):
    """A cached thumbnail's file, taken out of the cache, or None."""
    try:
        data = f.read_bytes()
        f.unlink()
        return data
    except OSError:
        return None


def put_thumb(f, data):
    """Put a file from take_thumb() back under another name; None: there is no thumbnail."""
    try:
        if data is None:
            f.unlink(missing_ok=True)
        else:
            f.write_bytes(data)
    except OSError:                                    # half a file would be shown
        f.unlink(missing_ok=True)


def make_thumb(draw, where, scale=1):
    """A thumbnail from the disk cache, or made and kept there. draw(long side) gives the picture, where(scale) its file or
    None. With a larger one the usual one is made too: it is little work once the photo is read."""
    f = where(scale)
    rgb = read_thumb(f) if f is not None else None
    if rgb is None:
        full = draw(max(TW, TH) * (2 if scale == 1 else scale))
        for n in {1, scale}:
            got, f = fit(full, TW * n, TH * n), where(n)
            if f is not None and (n == scale or not f.exists()):
                write_thumb(f, got)
            rgb = got if n == scale else rgb
    return rgb


def thumbnail(src, thumb_dir, scale=1):
    """The camera's own picture of a photo or video (uint8 RGB), from the disk cache when it's there."""
    return make_thumb(lambda long: load_rgb(src, long), lambda n: thumb_path(src, thumb_dir, scale=n), scale)
