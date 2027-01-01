"""Library logic (no GUI): filter tags, star ratings and colour labels in XMP
sidecars Darktable also reads, each photo's status, and SD-card import.

Original photos are only ever read. Ratings, labels and keywords (keywords.py) go into a sidecar next
to the photo named the way Darktable names them ("DSC_0001.NEF.xmp"); an
existing sidecar keeps everything else in it (Darktable's edit history etc.).
Filter tags are Unveil's own, kept in the data folder (library.json).
"""
from __future__ import annotations

import hashlib
import html
import os
import re
import shutil
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from . import core
from .core import F, H
import ir_heif
from ir_files import patiently, read_json, write_json

# filter tag -> (label, RAW white balance choice in Clean/Develop, look family)
FILTERS = {
    "": ("Not tagged", None, None),
    "none": ("No filter (visible light)", "As shot (camera)", "any"),
    "vis": ("Visible bandpass / hot mirror", "As shot (camera)", "any"),
    # 550nm: no D90 white balance measured yet; the 590nm one is the nearest (both orange long-pass)
    "550": ("Kolari 550nm / Tiffen Orange 21", "LifePixel Super Color 590nm", "550"),
    "590": ("Super Color 590nm", "LifePixel Super Color 590nm", "590"),
    "665": ("665nm", "As shot (camera)", "665"),
    "720": ("Hoya R72 / 720nm", "Hoya R72 infrared", "720"),
    "850": ("850nm (deep infrared, black and white)", "Hoya R72 infrared", "850"),
    "470": ("470nm (hyper color)", "As shot (camera)", "470"),
    "full": ("Full spectrum (no filter)", "As shot (camera)", "full"),
    "uv": ("UV bandpass", "As shot (camera)", "uv"),
    "irchrome": ("Kolari IR Chrome", "As shot (camera)", "irchrome"),
    "candy": ("Kolari Candy Chrome", "As shot (camera)", "candy"),
    "blueir": ("Blue + IR (NDVI, Super Blue)", "As shot (camera)", "blueir"),
    "redir": ("Red + IR dual-band (NDVI)", "As shot (camera)", "redir"),
    "ha": ("H-alpha narrowband (night sky)", "As shot (camera)", "ha"),
    "dual": ("Dual-band H-alpha + OIII (night sky)", "As shot (camera)", "dual"),
}
# What each filter gives (shown in Develop): (the look, how much colour is left, stops of
# light it costs on a converted camera compared with no filter, what to try first).
# Stops for 470-850 are the usual published figures (ir.dev's filter reference); the
# others are left out where no reliable number exists.
FILTER_INFO = {
    "none": ("visible light only", "full colour", None, "the normal looks"),
    "vis": ("visible light only (infrared blocked)", "full colour", None, "the normal looks"),
    "470": ("near-natural colour with an infrared tint; skin looks right", "most colour", 0.5,
            "the Hyper color looks, without a channel swap"),
    "550": ("strong false colour: deep reds and blues", "lots of colour", 1.0,
            "Aerochrome by white balance, or a swap"),
    "590": ("golden-orange foliage and blue sky after a red/blue swap", "lots of colour", 1.0,
            "a red/blue swap, Aerochrome looks"),
    "665": ("strong colour with more infrared contrast and brighter foliage", "medium colour", 1.5,
            "a red/blue swap, the 665nm looks"),
    "720": ("glowing white foliage and dark sky", "a little colour", 2.0,
            "a red/blue swap for blue sky, or black and white"),
    "850": ("black and white: foliage glows white, sky goes dark", "almost no colour", 4.0,
            "the 850nm black and white looks"),
    "full": ("everything from UV to infrared at once (pink or magenta)", "colour depends on any lens filter",
             None, "Original, or tag the filter you put on the lens"),
    "uv": ("ultraviolet only", "false colour from the lens and filter", None, "the UV looks"),
    "irchrome": ("Aerochrome-like red foliage straight from the camera", "lots of colour", None,
                 "the IR Chrome looks"),
    "candy": ("pink foliage and turquoise sky after a swap", "lots of colour", None, "the Candy Chrome looks"),
    "blueir": ("blue light + infrared, for plant health (NDVI)", "two channels", None, "the NDVI looks"),
    "redir": ("red light + infrared, for plant health (NDVI)", "two channels", None, "the NDVI looks"),
    "ha": ("hydrogen-alpha (night sky nebulae)", "one deep red line", None, "the nebula looks"),
    "dual": ("hydrogen-alpha + oxygen III (night sky)", "two lines", None, "the nebula looks"),
}


def filter_card(tag):
    """One short paragraph about a filter tag for Develop, or ''."""
    name = FILTERS.get(tag, ("", None, None))[0]
    inf = FILTER_INFO.get(tag)
    if not tag or not inf:
        return ""
    look, colour, stops, tip = inf
    out = f"Filter: {name}. Expect {look}; {colour}."
    if stops:
        n = "half a stop" if stops == 0.5 else f"{stops:g} stop{'s' if stops != 1 else ''}"
        out += f" About {n} darker than no filter."
    out += f" Its looks are listed first; try {tip}."
    return out


# What the light was like. Infrared reaches the green and blue photosites too (on the
# D90 behind a 720nm filter: green 0.56 x red, blue 0.39 x red), while the visible light
# an orange filter passes reaches almost only red. White LEDs and fluorescent tubes
# give almost no infrared. Tuned on 191 of the user's D90 and R6 Mark II RAW files
# (tests/light_probe.py, Dec 21 2026): 590nm daylight green/red 0.26-0.44, 590nm city
# night 0.17-0.26; full spectrum daylight green/red 0.75-0.96, LED-lit rooms 1.2-1.3
# (natural colours), visible-only (hot mirror) 0.95-2.5.
LOW_IR_GREEN_PER_RED = {"590": 0.17, "550": 0.17, "665": 0.15}


def light_check(tag, stats, meta=None):
    """A warning (str) when a RAW photo looks lit by LEDs or fluorescent light (little
    infrared), else ''. stats: ir_color.raw_stats; meta: ISO, shutter, aperture."""
    if not stats or tag not in LOW_IR_GREEN_PER_RED and tag not in ("720", "850", "full", "none"):
        return ""
    r, g, b = (max(1e-6, float(stats.get(k, 0))) for k in "RGB")
    if stats.get("level", 0) < 0.002:
        return ""                                         # too dark to tell
    msg = ("Little infrared in this photo's light (LED, fluorescent or street lights?). Expect it to look dim "
           "and hard to white balance; the infrared looks won't work well. Sunlight, halogen or "
           "incandescent bulbs and flash give plenty of infrared.")
    if tag in LOW_IR_GREEN_PER_RED:
        # behind an orange/red filter the green and blue photosites see infrared only:
        # almost none means the light had almost no infrared
        if g / r < LOW_IR_GREEN_PER_RED[tag] and stats.get("clip", 0) < 0.05:
            return msg
        return ""
    if tag in ("full", "none"):
        # without a filter infrared lifts red well above green; a normal-camera balance
        # (green above red) means the light had little infrared
        if g / r > FULL_LOW_IR and stats.get("clip", 0) < 0.05:
            return ("Almost no infrared reached the sensor: the colours are those of a normal camera. The light "
                    "was probably LED or fluorescent (or a hot-mirror filter was on the lens - if so, tag the "
                    "photo 'Visible bandpass / hot mirror'). Infrared looks won't do much here.")
        return ""
    ev = scene_ev(stats, meta)
    if ev is not None and ev < DEEP_IR_MIN_EV:
        return ("Very little light got through the infrared filter for this exposure - the light was probably "
                "LED or fluorescent, which gives almost no infrared. Sunlight, halogen or incandescent bulbs "
                "and flash work much better.")
    return ""


FULL_LOW_IR = 1.05                # green/red above this without a filter: visible-only light
DEEP_IR_MIN_EV = -1.0             # D90 720nm photos: 2.7 (snowy overcast) to 10.4 (sun)


def scene_ev(stats, meta):
    """How bright the scene was in the light the sensor recorded (log2 units like an EV,
    from the mean raw level, ISO, shutter and aperture), or None."""
    import math
    m = meta or {}
    t, n, iso = m.get("exposure"), m.get("fnumber"), m.get("iso")
    lv = float((stats or {}).get("level", 0))
    if not (t and n and iso and lv > 0):
        return None
    return math.log2(lv * n * n / t * 100.0 / iso)


LABELS = ["red", "yellow", "green", "blue", "purple"]          # Darktable's colour label order
LABEL_COLORS = {"red": "#e5534b", "yellow": "#d6c24a", "green": "#57ab5a", "blue": "#539bf5", "purple": "#b083f0"}
PHOTO_EXTS = set(core.PHOTO_EXTS)


def _key(path):
    """RAW and JPEG shot together share one key (same folder and name)."""
    p = Path(path)
    return f"{str(p.parent).lower()}|{p.stem.lower()}"


# ================================================================ filter tags
class TagStore:
    def __init__(self, path=None):
        self.path = Path(path or core.data_dir() / "library.json")
        self.lock = threading.Lock()
        tags = read_json(self.path, log=core.alog).get("tags")
        self.tags = {k: v for k, v in tags.items() if isinstance(v, str)} if isinstance(tags, dict) else {}

    def get(self, path):
        return self.tags.get(_key(path), "")

    def set(self, paths, tag):
        with self.lock:
            for p in paths:
                if tag:
                    self.tags[_key(p)] = tag
                else:
                    self.tags.pop(_key(p), None)
            self._save()

    def renamed(self, moved, stay=()):
        """Photos have other names now, {old path: new path}. stay: files that weren't renamed,
        such as the JPEG of a RAW that was: they keep their tag."""
        with self.lock:
            now = {_key(b): self.tags.get(_key(a)) for a, b in moved.items()}
            stay = {_key(p) for p in stay}
            tags = {k: v for k, v in self.tags.items() if k not in now}
            for a in moved:
                if _key(a) not in stay and _key(a) not in now:
                    tags.pop(_key(a), None)
            tags.update({k: v for k, v in now.items() if v})
            if tags != self.tags:
                write_json(self.path, {"tags": tags}, indent=0)
                self.tags = tags

    def _save(self):
        write_json(self.path, {"tags": self.tags}, indent=0)


_TAGS = None


def tags():
    global _TAGS
    if _TAGS is None:
        _TAGS = TagStore()
    return _TAGS


# ================================================================ your own filter white balance
class FilterWB:
    """RAW white balances measured from the user's own photos, one per camera and filter
    (filter_wb.json). Every measurement keeps its own name: measuring again adds a new one
    for photos from then on, and edits made with the earlier one keep their colours. All
    names are added to core.RAW_WB_CHOICES, so they work wherever a white balance is chosen."""

    def __init__(self, path=None):
        self.path = Path(path or core.data_dir() / "filter_wb.json")
        self.lock = threading.Lock()
        d = read_json(self.path, log=core.alog).get("saved")
        self.saved = []
        for e in d if isinstance(d, list) else []:
            try:
                g = [float(x) for x in e["gains"]]
                if len(g) == 3 and all(0 < x < 1000 for x in g) and e["name"] and e["camera"] and e["filter"]:
                    self.saved.append(dict(e, gains=g))
            except (KeyError, TypeError, ValueError):
                continue
        for e in self.saved:
            self._offer(e)

    @staticmethod
    def _offer(e):
        core.RAW_WB_CHOICES[e["name"]] = ",".join(f"{x:.5f}" for x in e["gains"])

    def _save(self, saved):
        write_json(self.path, {"saved": saved})
        self.saved = saved

    def current(self, camera, tag):
        """The name photos from this camera with this filter start with (None: nothing saved)."""
        for e in reversed(self.saved):
            if e["camera"] == camera and e["filter"] == tag and not e.get("retired"):
                return e["name"]
        return None

    def add(self, camera, tag, gains, photo=""):
        """Save a measurement as the current one for this camera and filter; returns its name."""
        with self.lock:
            day = time.strftime("%Y-%m-%d")
            base = name = f"{FILTERS[tag][0]}, {camera}, {day}"
            n = 1
            while name in core.RAW_WB_CHOICES:
                n += 1
                name = f"{base} ({n})"
            e = {"name": name, "camera": camera, "filter": tag, "gains": [round(float(x), 5) for x in gains],
                 "photo": Path(photo).name}
            self._save(self._retired(camera, tag) + [e])
            self._offer(e)
        return name

    def take(self, name, gains, camera="", tag=""):
        """One measured elsewhere, for an edit from a file: it works, but new photos don't start with it.
        Returns its name here."""
        with self.lock:
            text = ",".join(f"{float(x):.5f}" for x in gains)
            base, n = name, 1
            while core.RAW_WB_CHOICES.get(name, text) != text:
                n += 1
                name = f"{base} ({n})"
            if name not in core.RAW_WB_CHOICES:
                e = {"name": name, "camera": camera or "another camera", "filter": tag if tag in FILTERS and tag else "none",
                     "gains": [float(x) for x in gains], "retired": True}
                self._save(self.saved + [e])
                self._offer(e)
        return name

    def forget(self, camera, tag):
        """Photos opened from now on use the built-in choice again. Edits keep their colours."""
        with self.lock:
            self._save(self._retired(camera, tag))

    def _retired(self, camera, tag):
        return [dict(e, retired=True) if (e["camera"], e["filter"]) == (camera, tag) else e for e in self.saved]

    def names(self):
        return [e["name"] for e in self.saved if not e.get("retired")]


_FILTER_WB = None


def filter_wb():
    global _FILTER_WB
    if _FILTER_WB is None:
        _FILTER_WB = FilterWB()
    return _FILTER_WB


_CAMERA = {}                # (path, mtime) -> camera name


def camera_of(path):
    """The camera a photo was taken with ("" if the file doesn't say)."""
    try:
        k = (str(path), os.stat(path).st_mtime)
    except OSError:
        return ""
    if k not in _CAMERA:
        try:
            import ir_meta
            _CAMERA[k] = ir_meta.read(path).get("camera") or ""
        except Exception:
            _CAMERA[k] = ""
    return _CAMERA[k]


def wb_for(path, tag):
    """The RAW white balance name a photo with this filter tag starts with: your own for its
    camera and filter if there is one, else the built-in one (None if untagged)."""
    if tag and H.is_raw(Path(path)) and any(e["filter"] == tag and not e.get("retired") for e in filter_wb().saved):
        own = filter_wb().current(camera_of(path), tag)
        if own:
            return own
    return FILTERS.get(tag, ("", None, None))[1]


def wb_choices(now=""):
    """The white balance names to list: built in, your current ones, and the one in use."""
    own = filter_wb()
    every = {e["name"] for e in own.saved}
    out = [n for n in core.RAW_WB_CHOICES if n not in every] + own.names()
    return out + [now] if now in every and now not in out else out


def raw_wb_for(path, default=None):
    """The RAW white balance name for a photo's filter tag (None if untagged)."""
    return wb_for(path, tags().get(path)) or default


def gamut_for(tag):
    """How a newly opened photo treats colours too saturated for sRGB (params "gamut").
    NDVI is measured from the colours themselves, so its filters keep the plain values."""
    return "clip" if tag in ("blueir", "redir") else "soft"


# ================================================================ sidecars
def sidecar(path):
    return Path(str(path) + ".xmp")


_RATING = re.compile(r'xmp:Rating\s*=\s*"(-?\d+)"|<xmp:Rating>(-?\d+)</xmp:Rating>')
_UNVEIL_NS = ' xmlns:unveil="https://github.com/LordOfTheDrones/Unveil-Photography/xmp/1.0/"'
_LABELS = re.compile(r"<darktable:colorlabels>.*?</darktable:colorlabels>", re.S)


# a sidecar is read, changed and written back as a whole, from the window and from the
# background thread that saves keywords: one at a time, so neither undoes the other
SIDECAR_LOCK = threading.RLock()


def sidecar_text(path):
    """The photo's XMP sidecar, "" if it has none."""
    try:
        return patiently(lambda: sidecar(path).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return ""


def read_sidecar(path):
    """(rating 0-5 or -1 rejected, [labels]) from the photo's XMP sidecar."""
    return parse_sidecar(sidecar_text(path))


def parse_sidecar(t):
    """read_sidecar for a sidecar's text."""
    m = _RATING.search(t)
    rating = int(m.group(1) or m.group(2)) if m else 0
    labs = []
    m = _LABELS.search(t)
    if m:
        for n in re.findall(r"<rdf:li>(\d)</rdf:li>", m.group(0)):
            if int(n) < len(LABELS):
                labs.append(LABELS[int(n)])
    return rating, labs


def _labels_xml(labels):
    lis = "".join(f"<rdf:li>{LABELS.index(x)}</rdf:li>" for x in labels if x in LABELS)
    return f"<darktable:colorlabels><rdf:Seq>{lis}</rdf:Seq></darktable:colorlabels>"


def rating_decided(t):
    """Whether no stars in this sidecar means that someone took them away. Without that, stars that
    the camera or another program gave the photo still count."""
    return "unveil:noRating=" in t or "darktable:xmp_version" in t


def _say_no_stars(t):
    """The sidecar's text with a note that the photo is meant to have no stars."""
    m = re.search(r"""(<rdf:Description\b)(?:[^>"']|"[^"]*"|'[^']*')*""", t)
    if not m or "unveil:noRating=" in t:
        return t
    known = "xmlns:unveil=" in t[:m.end()]
    return t[:m.end(1)] + ("" if known else _UNVEIL_NS) + ' unveil:noRating="True"' + t[m.end(1):]


def new_sidecar(path, rating=None, labels=()):
    """The text of a sidecar for a photo that has none. Without a rating it gets the one other
    programs gave the photo, because Darktable takes the sidecar's word for it."""
    if rating is None:
        from . import keywords
        rating = keywords.outside_rating(path)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="XMP Core 4.4.0-Exiv2">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:xmpMM="http://ns.adobe.com/xap/1.0/mm/"
    xmlns:darktable="http://darktable.sf.net/"
   xmp:Rating="{rating}"
   xmpMM:DerivedFrom="{html.escape(Path(path).name)}">
   {_labels_xml(labels)}
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
"""


def drop_empty_sidecar(path):
    """A sidecar with nothing in it (a crash can leave one, also filled with zeros) makes way
    for a new one. One with anything else in it is never thrown away."""
    sc = sidecar(path)
    if sc.exists() and not sidecar_text(path).strip("\0\ufeff \r\n\t"):
        sc.unlink(missing_ok=True)


def write_sidecar(path, rating=None, labels=None):
    """Set the rating and/or colour labels, keeping the rest of an existing sidecar."""
    with SIDECAR_LOCK:
        _write_sidecar(path, rating, labels)


def _write_sidecar(path, rating, labels):
    sc = sidecar(path)
    drop_empty_sidecar(path)
    if sc.exists():
        t = sc.read_text(encoding="utf-8", errors="replace")
        if rating is not None:
            if _RATING.search(t):
                t = _RATING.sub(lambda m: f'xmp:Rating="{rating}"' if m.group(1) is not None
                                else f"<xmp:Rating>{rating}</xmp:Rating>", t, count=1)
            else:
                t = t.replace("<rdf:Description ", f'<rdf:Description xmp:Rating="{rating}" ', 1)
                if 'xmlns:xmp="' not in t:
                    t = t.replace("<rdf:Description ", '<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" ', 1)
        if labels is not None:
            new = _labels_xml(labels)
            if _LABELS.search(t):
                t = _LABELS.sub(new, t, count=1)
            elif "</rdf:Description>" in t:
                t = t.replace("</rdf:Description>", f"   {new}\n  </rdf:Description>", 1)
            elif "/>" in t.split("<rdf:Description", 1)[-1]:
                # self-closed Description: open it so the labels can go inside
                head, tail = t.split("<rdf:Description", 1)
                tail = tail.replace("/>", f">\n   {new}\n  </rdf:Description>", 1)
                t = head + "<rdf:Description" + tail
            if 'xmlns:darktable="' not in t:
                t = t.replace("<rdf:Description ", '<rdf:Description xmlns:darktable="http://darktable.sf.net/" ', 1)
        if rating == 0:
            t = _say_no_stars(t)
        now = parse_sidecar(t)
        if (rating is not None and now[0] != rating) or (labels is not None and set(now[1]) != set(labels)):
            raise ValueError(f"{sc.name} is damaged or isn't an XMP file, so nothing can be saved in it")
    else:
        t = new_sidecar(path, rating, labels or [])
        if rating == 0:
            t = _say_no_stars(t)
    tmp = sc.with_name(sc.name + ".tmp")
    tmp.write_text(t, encoding="utf-8")
    tmp.replace(sc)


# ================================================================ status
_FP = {}            # (path, size, mtime) -> fingerprint, for this session


def fingerprint(f):
    """The cleaner's identity of a photo (size + first 64 KB), cached."""
    try:
        st = os.stat(f)
    except OSError:
        return None
    k = (str(f), st.st_size, int(st.st_mtime))
    if k not in _FP:
        try:
            _FP[k] = H.fingerprint(f)
        except OSError:
            _FP[k] = None
    return _FP[k]


def cleaned_index(folder, output_root):
    """{fingerprint: [cleaned copies that still exist]} from the cleaning history in
    the output folder (and its sub-folder named like `folder`). Matching by content,
    not name: the camera reuses names (DSC_0001) in every folder."""
    out = {}
    if not output_root:
        return out
    root = Path(output_root)
    for od in (root / Path(folder).name, root):
        if not (od / H.HISTORY_NAME).is_file():
            continue
        try:
            hist = H.History(od)
        except Exception:
            continue
        for (fp, _suffix), e in hist.entries.items():
            if hist.owner.get(e["output"]) != fp:
                continue                               # a same-named photo wrote over it since
            p = od / e["output"]
            if p.is_file():
                lst = out.setdefault(fp, [])
                if p not in lst:
                    lst.append(p)
    return out


def cleaned_outputs_of(f, index):
    fp = fingerprint(f)
    return list(index.get(fp, [])) if fp else []


def list_photos(folder):
    try:
        return sorted((p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in PHOTO_EXTS),
                      key=lambda p: p.name.lower())
    except OSError:
        return []


def list_media(folder):
    """Photos and videos in a folder (the Library shows both)."""
    try:
        return sorted((p for p in Path(folder).iterdir()
                       if p.is_file() and p.suffix.lower() in PHOTO_EXTS | H.VIDEO_EXTS),
                      key=lambda p: p.name.lower())
    except OSError:
        return []


def pair_up(files):
    """[(main file, twin or None)]: a RAW with its same-named JPEG (or HIF) is one photo."""
    by = {}
    for f in files:
        by.setdefault(f.stem.lower(), []).append(f)
    out = []
    for f in files:
        grp = by[f.stem.lower()]
        raws = [g for g in grp if g.suffix.lower() in F.RAW_EXT]
        jpgs = [g for g in grp if g.suffix.lower() in F.JPEG_EXT | ir_heif.EXTS]
        if raws and jpgs and len(grp) == 2:
            if f is raws[0]:
                out.append((f, jpgs[0]))
            continue                                       # the JPEG twin goes with its RAW
        out.append((f, None))
    return out


def twin_kind(twin):
    """What the photo beside a RAW is called on its thumbnail: JPG, HIF..."""
    return "JPG" if twin.suffix.lower() in F.JPEG_EXT else twin.suffix[1:].upper()


# ================================================================ SD-card import
def card_folders():
    """Camera folders on memory cards: DCIM folders on any drive (Windows) or under
    /run/media and /media (Linux)."""
    roots = []
    if os.name == "nt":
        import ctypes
        import string
        k32 = ctypes.windll.kernel32
        mask = k32.GetLogicalDrives()
        for i, d in enumerate(string.ascii_uppercase):
            if i < 2 or not mask & (1 << i):
                continue
            if k32.GetDriveTypeW(f"{d}:\\") not in (2, 3):     # removable or local disk only (no network drives)
                continue
            p = Path(f"{d}:/DCIM")
            try:
                if p.is_dir():
                    roots.append(p)
            except OSError:
                continue
    else:
        for base in (Path("/run/media"), Path("/media")):
            try:
                roots += [p for p in base.glob("*/*/DCIM") if p.is_dir()] + [p for p in base.glob("*/DCIM") if p.is_dir()]
            except OSError:
                continue
    out = []
    for r in roots:
        try:
            out += sorted(p for p in r.iterdir() if p.is_dir())
        except OSError:
            continue
    return out


def quick_id(f):
    """Size + hash of the first 64 KB (the same as the cleaner's fingerprint)."""
    return H.fingerprint(f)


def plan_import(sources, dest_root, index_cache=None, progress=None):
    """What an import would copy: [(src, dst)] plus skipped duplicates. A photo is a
    duplicate when one with the same size and first 64 KB already sits anywhere
    under dest_root (whatever its name) or is in this import already; the same name and
    size alone isn't enough, as many cameras' RAW files are all the same size. Two photos never get the same target: two cards can both
    have a 100CANON/IMG_0001."""
    dest_root = Path(dest_root)
    have = {} if index_cache is None else index_cache
    if not have:
        for p in dest_root.rglob("*"):
            if p.is_file() and p.suffix.lower() in PHOTO_EXTS | H.VIDEO_EXTS:
                have.setdefault(p.stat().st_size, []).append(p)
    todo, dup = [], []
    taken = set()                                           # targets of this import, not on disk yet
    free = lambda p: not p.exists() and str(p).lower() not in taken
    files = []
    for folder in sources:
        files += [(Path(folder), f) for f in sorted(Path(folder).iterdir())
                  if f.is_file() and f.suffix.lower() in PHOTO_EXTS | H.VIDEO_EXTS]
    for i, (folder, f) in enumerate(files):
        if progress:
            progress(i, len(files), f.name)
        dst = dest_root / folder.name / f.name
        size = f.stat().st_size
        same = have.get(size, [])
        if same:
            fid = quick_id(f)
            match = next((s for s in same if quick_id(s) == fid), None)
            if match:
                dup.append((f, match))
                continue
        if not free(dst):                                   # same name, different photo: keep both
            k = 1
            while not free(dst.with_name(f"{dst.stem}_{k}{dst.suffix}")):
                k += 1
            dst = dst.with_name(f"{dst.stem}_{k}{dst.suffix}")
        taken.add(str(dst).lower())
        have.setdefault(size, []).append(f)
        todo.append((f, dst))
    return todo, dup


def copy_files(pairs, progress=None, stop=None, done=None):
    """Copy (never move) with size check. Returns [copied destinations]; pass a
    list as `done` to still know what was copied if a later file fails."""
    done = [] if done is None else done
    for i, (src, dst) in enumerate(pairs):
        if stop is not None and stop.is_set():
            break
        if progress:
            progress(i, len(pairs), src.name)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".part")
        try:
            shutil.copy2(src, tmp)
            if tmp.stat().st_size != src.stat().st_size:
                raise IOError(f"copy of {src.name} came out the wrong size")
            tmp.replace(dst)
        except OSError:                                     # card pulled out, disk full: no half photo left behind
            tmp.unlink(missing_ok=True)
            raise
        done.append(dst)
    return done


def folder_hash(folder):
    return hashlib.md5(str(folder).lower().encode()).hexdigest()[:10]


def now():
    return time.strftime("%Y-%m-%d %H:%M")


# ------------------------------------------------------------------ similar photos
SIM_SIDE = 512          # analysis size (embedded raw previews decode fast at this size)


def photo_signature(rgb):
    """Cheap description of a photo for finding near-duplicates:
    (64-bit gradient hash, 16x16 normalised grey thumbnail, sharpness).
    Sharpness: see sharpness()."""
    g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY) if rgb.ndim == 3 else rgb
    h, w = g.shape
    s = SIM_SIDE / max(h, w)
    if s < 1:
        g = cv2.resize(g, (max(1, round(w * s)), max(1, round(h * s))), interpolation=cv2.INTER_AREA)
    small = cv2.resize(g, (9, 8), interpolation=cv2.INTER_AREA).astype(np.int16)
    bits = (small[:, 1:] > small[:, :-1]).ravel()
    dh = int(np.packbits(bits).view(">u8")[0])
    t = cv2.resize(g, (16, 16), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
    t -= t.mean()
    t /= max(float(np.linalg.norm(t)), 1e-6)
    sharp = sharpness(g)
    return dh, t, sharp


def sharpness(g):
    """How crisp the sharpest edges are, on a ~512 px grey copy: the 99.5th percentile of the
    Laplacian over the 99.5th percentile of the gradient (a blurred edge keeps its height
    but loses its curvature), so brightness, contrast and how much of the frame is soft
    sky don't matter. A light blur first keeps sensor noise from counting as detail."""
    f = cv2.GaussianBlur(g.astype(np.float32), (0, 0), 0.7)
    lap = np.abs(cv2.Laplacian(f, cv2.CV_32F, ksize=1))
    gx = cv2.Sobel(f, cv2.CV_32F, 1, 0, ksize=1)
    gy = cv2.Sobel(f, cv2.CV_32F, 0, 1, ksize=1)
    grad = cv2.magnitude(gx, gy)
    return float(np.percentile(lap, 99.5) / max(float(np.percentile(grad, 99.5)), 1.0) * 100)


def _popcount64(x):
    x = x - ((x >> np.uint64(1)) & np.uint64(0x5555555555555555))
    x = (x & np.uint64(0x3333333333333333)) + ((x >> np.uint64(2)) & np.uint64(0x3333333333333333))
    x = (x + (x >> np.uint64(4))) & np.uint64(0x0F0F0F0F0F0F0F0F)
    return ((x * np.uint64(0x0101010101010101)) >> np.uint64(56)).astype(np.int32)


SIMILARITY = {"Identical or near-identical": (6, 0.97), "Similar (bursts, retakes)": (12, 0.90),
              "Loosely similar (same scene)": (18, 0.80)}


def similar_groups(paths, load, strictness="Similar (bursts, retakes)", progress=None, stop=None, sigs=None):
    """Group photos that look alike. load(path) -> RGB (small is fine).
    Two photos match when their gradient hashes are close AND their grey thumbnails
    correlate; groups join matches together. Returns a list of groups (2+ photos),
    each a list of dicts {path, sharp, best} sharpest first, largest groups first.
    sigs: optional dict cache path -> signature, filled in as photos are read."""
    max_bits, min_corr = SIMILARITY.get(strictness, SIMILARITY["Similar (bursts, retakes)"])
    from concurrent.futures import ThreadPoolExecutor
    paths = list(paths)
    sigs = {} if sigs is None else sigs

    def sig(p):
        if stop is not None and stop():
            return p, None
        try:
            return p, photo_signature(load(p))
        except Exception:
            return p, None
    todo = [p for p in paths if str(p) not in sigs]
    done = len(paths) - len(todo)
    workers = max(1, min(4, (os.cpu_count() or 2)))     # decoding previews releases the GIL
    with ThreadPoolExecutor(workers, thread_name_prefix="similar") as ex:
        for p, sg in ex.map(sig, todo):
            if stop is not None and stop():
                raise RuntimeError("stopped")
            sigs[str(p)] = sg
            done += 1
            if progress:
                progress(done, len(paths))
    ok = [p for p in paths if sigs.get(str(p)) is not None]
    n = len(ok)
    if n < 2:
        return []
    hashes = np.array([sigs[str(p)][0] for p in ok], np.uint64)
    thumbs = np.stack([sigs[str(p)][1] for p in ok])
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i in range(n - 1):                      # row by row: memory stays O(n)
        d = _popcount64(hashes[i] ^ hashes[i + 1:])
        cand = np.nonzero(d <= max_bits)[0]
        if not len(cand):
            continue
        corr = thumbs[i + 1 + cand] @ thumbs[i]
        for j in cand[corr >= min_corr]:
            a, b = find(i), find(i + 1 + int(j))
            if a != b:
                parent[b] = a
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    out = []
    for members in groups.values():
        if len(members) < 2:
            continue
        g = sorted(({"path": ok[i], "sharp": sigs[str(ok[i])][2]} for i in members), key=lambda d: -d["sharp"])
        for k, d in enumerate(g):
            d["best"] = k == 0
        out.append(g)
    out.sort(key=lambda g: (-len(g), str(g[0]["path"])))
    return out
