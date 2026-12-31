"""Which photos the Library shows and in what order (no GUI): by lens and by filter tag, and sorting.

An entry is a photo as the Library keeps it (LibraryTab._read_entries). about() gives what has to be read from the photo
itself: its lens and when it was taken. An entry without "lens" hasn't been read yet."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from . import lenses as LN
from . import library as LB
from . import my_lenses as ML
from .core import H

GROUPS = ("filter", "lens")
OWN, NAME, TAKEN, FILTER, LENS, RATING = "", "name", "taken", "filter", "lens", "rating"
_TAG_ORDER = {t: i for i, t in enumerate(LB.FILTERS) if t}


def sorts(album):
    """[(key, name)] of the orders to choose from. OWN is how the photos come: an album's own order, or a
    folder's by name."""
    return ([(OWN, "Album order"), (NAME, "Name")] if album else [(OWN, "Name")]) + [
        (TAKEN, "Date taken"), (FILTER, "Filter"), (LENS, "Lens"), (RATING, "Rating")]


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
    """{"lens", "lens_name", "taken"} of a photo; twin: the JPEG of a RAW, for what the RAW doesn't say."""
    lens, taken = ("", ""), ""
    if Path(path).suffix.lower() not in H.VIDEO_EXTS:
        for f in filter(None, (path, twin)):
            m = LN.meta_for(f) or {}
            lens = lens if lens[0] else lens_of(m)
            taken = taken or _time(m.get("taken"))
            if lens[0] and taken:
                break
    if not taken:                                            # a video, or a photo without camera data: the file's date
        try:
            taken = time.strftime("%Y:%m:%d %H:%M:%S", time.localtime(os.stat(path).st_mtime))
        except (OSError, ValueError, OverflowError):
            taken = ""
    return {"lens": lens[0], "lens_name": lens[1], "taken": taken}


def day(taken):
    """"2026:12:22 11:30:07" as "2026-12-22 11:30"."""
    return taken[:10].replace(":", "-") + taken[10:16]


# ------------------------------------------------------------------ show or hide
def value(e, group):
    """A photo's filter tag or lens; None: its lens isn't known yet."""
    return (e.get("tag") or "") if group == "filter" else e.get("lens")


class Choice:
    """The filters and lenses that are chosen, and whether only those are shown or they are hidden."""

    def __init__(self):
        self.on = {g: set() for g in GROUPS}
        self.hide = {g: False for g in GROUPS}

    def __len__(self):
        return sum(map(len, self.on.values()))

    def clear(self, group=None):
        for g in GROUPS if group is None else (group,):
            self.on[g].clear()

    def allows(self, e, groups=GROUPS):
        for g in groups:
            if self.on[g]:
                v = value(e, g)
                if v is None or (v in self.on[g]) == self.hide[g]:
                    return False
        return True

    def saved(self):
        """For open_work, or None if nothing is chosen."""
        return {g: {"on": sorted(self.on[g]), "hide": self.hide[g]} for g in GROUPS if self.on[g]} or None

    def restore(self, d):
        self.clear()
        for g in GROUPS:
            x = d.get(g) if isinstance(d, dict) else None
            if isinstance(x, dict) and isinstance(x.get("on"), list):
                self.on[g] = {v for v in x["on"] if isinstance(v, str) and (g != "filter" or v in LB.FILTERS)}
                self.hide[g] = bool(x.get("hide"))


def _natural(text):
    """So that a 50mm lens comes before a 100mm one."""
    return [(0, float(t), "") if t[0].isdigit() else (1, 0, t) for t in re.findall(r"\d+(?:\.\d+)?|[^\d]+", text.lower())]


def toggles(entries, choice, group, names):
    """[(value, how many photos)] of a group, in the order to show them, "" (not tagged, or no lens recorded) last.
    The numbers follow what is chosen in the other group. names: {lens: its name}."""
    n = {v: 0 for v in choice.on[group]}
    others = [g for g in GROUPS if g != group]
    for e in entries:
        v = value(e, group)
        if v is not None:
            n[v] = n.get(v, 0) + choice.allows(e, others)
    order = _by_filter if group == "filter" else lambda v: (not v, _natural(names.get(v, v)))
    return [(v, n[v]) for v in sorted(n, key=order)]


def _by_filter(tag):
    return not tag, _TAG_ORDER.get(tag, 99)


# ------------------------------------------------------------------ order
def arrange(entries, by, backwards=False):
    """The entries in order. Photos that are equal stay in the order they came in; by filter they go by lens after that,
    and by lens they go by filter. What isn't known comes last, also backwards."""
    if by == OWN:
        return entries[::-1] if backwards else list(entries)
    if by == RATING:                                         # the best first
        return sorted(entries, key=lambda e: e["rating"], reverse=not backwards)
    if by == NAME:
        return sorted(entries, key=lambda e: Path(e["path"]).name.lower(), reverse=backwards)
    if by == TAKEN:
        known = lambda e: bool(e.get("taken"))  # noqa: E731
        what = lambda e: e["taken"]  # noqa: E731
        out = list(entries)
    else:
        flt = lambda e: _by_filter(e.get("tag") or "")  # noqa: E731
        lens = lambda e: (not e.get("lens"), _natural(e.get("lens_name") or ""))  # noqa: E731
        what, then = (flt, lens) if by == FILTER else (lens, flt)
        known = lambda e: bool(e.get("tag" if by == FILTER else "lens"))  # noqa: E731
        out = sorted(entries, key=then)
    return sorted(filter(known, out), key=what, reverse=backwards) + [e for e in out if not known(e)]
