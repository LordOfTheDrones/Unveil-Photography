"""Which photos the Library shows, in what order and under which headings (no GUI): by lens, filter tag, camera, stars,
label, day and exposure.

An entry is a photo as the Library keeps it (LibraryTab._read_entries). about() gives what has to be read from the photo
itself: its lens and camera, when it was taken and with what exposure. An entry without "lens" hasn't been read yet."""
from __future__ import annotations

import datetime
import math
import os
import re
import time
from pathlib import Path

from . import lenses as LN
from . import library as LB
from . import my_lenses as ML
from .core import H

GROUPS = {"filter": "Filter", "lens": "Lens", "camera": "Camera", "rating": "Stars", "label": "Colour label", "aperture": "Aperture",
          "focal": "Focal length", "iso": "ISO"}
ALWAYS = ("filter", "lens")                                  # the others have buttons when they are asked for
READ = {"lens", "camera", "aperture", "focal", "iso"}        # what about() gives
OWN, NAME, TAKEN, FILTER, LENS, RATING = "", "name", "taken", "filter", "lens", "rating"
CAMERA, LABEL, APERTURE, FOCAL, ISO = "camera", "label", "aperture", "focal", "iso"
STEPS = {"day": "Day", "month": "Month", "year": "Year"}
_TAG_ORDER = {t: i for i, t in enumerate(LB.FILTERS) if t}
_FOCALS = ((20, "Up to 20 mm"), (35, "21 to 35 mm"), (60, "36 to 60 mm"), (100, "61 to 100 mm"), (200, "101 to 200 mm"),
           (math.inf, "Over 200 mm"))
_ISOS = ((200, "Up to ISO 200"), (800, "ISO 201 to 800"), (3200, "ISO 801 to 3200"), (12800, "ISO 3201 to 12800"),
         (math.inf, "Over ISO 12800"))
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def sorts(album):
    """[(key, name)] of the orders to choose from. OWN is how the photos come: an album's own order, or a
    folder's by name."""
    return ([(OWN, "Album order"), (NAME, "Name")] if album else [(OWN, "Name")]) + [
        (TAKEN, "Date taken"), (FILTER, "Filter"), (LENS, "Lens"), (RATING, "Rating"), (LABEL, "Colour label"),
        (CAMERA, "Camera"), (APERTURE, "Aperture"), (FOCAL, "Focal length"), (ISO, "ISO")]


# ------------------------------------------------------------------ a photo's lens and time
def lens_of(meta):
    """(what tells this lens from others, its name to show), "" and "" if the photo doesn't say."""
    meta = meta or {}
    id_, r = LN.lens_id(meta), meta.get("lens_range") or ()
    if not ML.says_lens(id_):
        return "", ""
    own = ML.store().named(id_)
    if own:
        return id_, own["name"]
    if meta.get("lens"):
        return id_, " ".join(str(meta["lens"]).split())
    return id_, ML.words({"focal": r[:2], "widest": r[2:4]})


def _time(text):
    """A camera's "2026:12:22 11:30:07" if it is a date, else ""."""
    t = str(text or "").strip()
    return t[:19] if re.match(r"[12]\d{3}:[01]\d:[0-3]\d", t) and t[5:7] != "00" else ""


def about(path, twin=None):
    """{"lens", "lens_name", "taken", "camera", "aperture", "focal", "iso"} of a photo ("" or 0 if it doesn't say);
    twin: the JPEG of a RAW, for what the RAW doesn't say."""
    lens, taken, more = ("", ""), "", {"camera": "", "aperture": 0, "focal": 0, "iso": 0}
    if Path(path).suffix.lower() not in H.VIDEO_EXTS:
        for f in filter(None, (path, twin)):
            m = LN.meta_for(f) or {}
            lens = lens if lens[0] else lens_of(m)
            taken = taken or _time(m.get("taken"))
            more["camera"] = more["camera"] or " ".join(str(m.get("camera") or "").split())
            for k, name in (("aperture", "fnumber"), ("focal", "focal"), ("iso", "iso")):
                more[k] = more[k] or _number(m.get(name))
            if lens[0] and taken:
                break
    if not taken:                                            # a video, or a photo without camera data: the file's date
        try:
            taken = time.strftime("%Y:%m:%d %H:%M:%S", time.localtime(os.stat(path).st_mtime))
        except (OSError, ValueError, OverflowError):
            taken = ""
    return {"lens": lens[0], "lens_name": lens[1], "taken": taken, **more}


def taken_with(files):
    """(when a photo was taken, its camera) as the photo itself says, "" if it doesn't. files: a RAW and its JPEG."""
    taken = camera = ""
    for f in files:
        m = LN.meta_for(f) or {}
        taken, camera = taken or _time(m.get("taken")), camera or " ".join(str(m.get("camera") or "").split())
    return taken, camera


def _number(x):
    try:
        x = float(x or 0)
    except (TypeError, ValueError):
        return 0
    return round(x, 1) if 0 < x < 1e7 else 0


def day(taken):
    """"2026:12:22 11:30:07" as "2026-12-22 11:30"."""
    return taken[:10].replace(":", "-") + taken[10:16]


def day_name(date):
    """"2026", "2026:12" or "2026:12:22" in words."""
    n = [int(x) for x in date.split(":")]
    if len(n) < 2:
        return date
    month = f"{MONTHS[(n[1] - 1) % 12]} {n[0]}"
    if len(n) < 3:
        return month
    try:
        return f"{_DAYS[datetime.date(*n).weekday()]} {n[2]} {month}"
    except ValueError:                                       # no such day
        return f"{n[2]} {month}"


# ------------------------------------------------------------------ show or hide
def _step(x, steps):
    return next((str(i) for i, (most, _name) in enumerate(steps) if round(x) <= most), "") if x else ""


def values(e, group):
    """What a photo has of a group, as texts ("": nothing), or None if that isn't known yet."""
    if group in READ and "lens" not in e:
        return None
    if group == "filter":
        return (e.get("tag") or "",)
    if group == "rating":
        return (str(max(-1, min(5, e.get("rating") or 0))),)
    if group == "label":
        return tuple(e.get("labels") or ()) or ("",)
    x = e.get(group) or ""
    if group == "aperture":
        return (f"{x:g}" if x else "",)
    return (_step(x, _FOCALS if group == "focal" else _ISOS),) if group in ("focal", "iso") else (x,)


def words(group, v, names=None):
    """(short, in full) for a value of a group. names: {lens: its name}."""
    if group == "filter":
        short = LN.filter_name(v) or "Not tagged"
        return short[0].upper() + short[1:], LB.FILTERS.get(v, (v,))[0]
    if group == "rating":
        n = int(v)
        return ("★" * n or "No stars" if n >= 0 else "Rejected",) * 2
    if group == "label":
        return (v.capitalize() or "No label",) * 2
    if group == "lens":
        return ((names or {}).get(v) or v or "No lens recorded",) * 2
    if group == "camera":
        return (v or "No camera recorded",) * 2
    if not v:
        return ("Not recorded",) * 2
    return (f"f/{v}" if group == "aperture" else (_FOCALS if group == "focal" else _ISOS)[int(v)][1],) * 2


class Choice:
    """What is chosen in each group, and whether only those photos are shown or they are hidden. date: only photos of that
    year, month or day ("2026", "2026:12", "2026:12:22"). off: everything is shown for now."""

    def __init__(self):
        self.on = {g: set() for g in GROUPS}
        self.hide = {g: False for g in GROUPS}
        self.date, self.off = "", False

    def __len__(self):
        return sum(map(len, self.on.values())) + bool(self.date)

    def clear(self, group=None):
        for g in GROUPS if group is None else (group,):
            self.on[g].clear()
        if group is None:
            self.date, self.off = "", False

    def reads(self):
        """Does it depend on what is read from the photos?"""
        return bool(self.date) or any(self.on[g] for g in READ)

    def allows(self, e, groups=tuple(GROUPS), date=True):
        if self.off:
            return True
        for g in groups:
            if self.on[g]:
                v = values(e, g)
                if v is None or any(x in self.on[g] for x in v) == self.hide[g]:
                    return False
        return not (date and self.date) or (e.get("taken") or "").startswith(self.date)

    def saved(self):
        """For open_work, or None if nothing is chosen."""
        if not self:
            return None
        return dict({g: {"on": sorted(self.on[g]), "hide": self.hide[g]} for g in GROUPS if self.on[g]}, date=self.date, off=self.off)

    def restore(self, d):
        self.clear()
        if not isinstance(d, dict):
            return
        for g in GROUPS:
            x = d.get(g)
            if isinstance(x, dict) and isinstance(x.get("on"), list):
                self.on[g] = {v for v in x["on"] if isinstance(v, str) and _known(g, v)}
                self.hide[g] = bool(x.get("hide"))
        date = d.get("date")
        self.date = date if isinstance(date, str) and re.fullmatch(r"\d{4}(:\d\d){0,2}", date) else ""
        self.off = bool(self) and bool(d.get("off"))


def _known(group, v):
    if group == "filter":
        return v in LB.FILTERS
    if group in ("rating", "focal", "iso"):
        return v in {"rating": ("-1", *"012345"), "focal": ("", *"012345"), "iso": ("", *"01234")}[group]
    return group != "label" or not v or v in LB.LABELS


def _natural(text):
    """So that a 50mm lens comes before a 100mm one."""
    return [(0, float(t), "") if t[0].isdigit() else (1, 0, t) for t in re.findall(r"\d+(?:\.\d+)?|[^\d]+", text.lower())]


def toggles(entries, choice, group, names):
    """[(value, how many photos)] of a group, in the order to show them, "" (not tagged, or no lens recorded) last.
    The numbers follow what is chosen in the other groups. names: {lens: its name}."""
    n = {v: 0 for v in choice.on[group]}
    others = [g for g in GROUPS if g != group]
    for e in entries:
        vs = values(e, group)
        if vs is not None:
            ok = choice.allows(e, others)
            for v in vs:
                n[v] = n.get(v, 0) + ok
    order = {"filter": _by_filter, "rating": lambda v: -int(v), "label": _by_label,
             "lens": lambda v: (not v, _natural(names.get(v, v)))}.get(group, lambda v: (not v, _natural(v)))
    return [(v, n[v]) for v in sorted(n, key=order)]


def dates(entries, choice):
    """{"2026": photos, "2026:12": ..., "2026:12:22": ...}: what there is of each year, month and day, the newest first."""
    n = {}
    for e in entries:
        t = e.get("taken")
        if t and choice.allows(e, date=False):
            for k in (t[:4], t[:7], t[:10]):
                n[k] = n.get(k, 0) + 1
    if choice.date:
        n.setdefault(choice.date, 0)
        for k in (choice.date[:4], choice.date[:7]):
            n.setdefault(k, 0)
    return dict(sorted(n.items(), key=lambda x: [-int(v) for v in x[0].split(":")]))


def _by_filter(tag):
    return not tag, _TAG_ORDER.get(tag, 99)


def _by_label(lab):
    return LB.LABELS.index(lab) if lab in LB.LABELS else 99


# ------------------------------------------------------------------ order
def _sorted(entries, by, backwards=False, step=None):
    """What isn't known comes last, also backwards. The best rating comes first. step: only by the day, month or year."""
    if by == RATING:
        return sorted(entries, key=lambda e: e["rating"], reverse=not backwards)
    what = {NAME: lambda e: Path(e["path"]).name.lower(),
            TAKEN: lambda e: (e.get("taken") or "")[:_LONG[step] if step else None],
            FILTER: lambda e: _by_filter(e.get("tag") or ""),
            LENS: lambda e: _natural(e.get("lens_name") or ""),
            CAMERA: lambda e: _natural(e.get("camera") or ""),
            LABEL: lambda e: _by_label((e.get("labels") or [""])[0])}.get(by, lambda e: e.get(by) or 0)
    has = {NAME: "path", FILTER: "tag", LABEL: "labels"}.get(by, by)
    known, rest = [], []
    for e in entries:
        (known if e.get(has) else rest).append(e)
    return sorted(known, key=what, reverse=backwards) + rest


_LONG = {"year": 4, "month": 7, "day": 10}


def arrange(entries, by, backwards=False, then="", step="day"):
    """The entries in order. then: the order of photos that are equal. Without it they stay in the order they came in, but by
    filter they go by lens after that, and by lens they go by filter. With it, dates are equal within a day (step)."""
    if by == OWN:
        return entries[::-1] if backwards else list(entries)
    if then == by:
        then = ""
    first = then or {FILTER: LENS, LENS: FILTER}.get(by)
    out = _sorted(entries, first) if first else entries
    return _sorted(out, by, backwards, step if then else None)


# ------------------------------------------------------------------ headings
def headings(entries, by, step="day"):
    """[(where it starts, its text)] for photos in the order arrange() gave. By name there are none."""
    if by in (OWN, NAME):
        return []
    out, last = [], None
    for i, e in enumerate(entries):
        if by == TAKEN:
            t = (e.get("taken") or "")[:_LONG[step]]
            key, text = t, None
        else:
            v = values(e, by)
            key = v and v[0]
            text = "" if v is None else words(by, v[0], {v[0]: e.get("lens_name")})[1]
        if i == 0 or key != last:
            out.append((i, (day_name(key) if key else "No date") if by == TAKEN else text or "Not read yet"))
            last = key
    return out
