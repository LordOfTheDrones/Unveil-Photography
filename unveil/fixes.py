"""What each photo needs when it is cleaned, by its camera, lens, zoom position, filter and aperture: the
lens's hotspot taken off, a light leak taken out, or nothing. The work itself is engine/ir_fixes.py. No GUI."""
from __future__ import annotations

import json
from pathlib import Path

import ir_hotspot as HS
import ir_leak as LK

from . import core
from . import leakmaps as LM
from . import lenses as LN
from .core import H
from .hotspots import full_stop

BRIGHTER = 30                     # photos may be taken in this much stronger light than those a leak map is from
MOST_TOLD = 10                    # lines in the log about photos that are left alone
WIDE = 2.7                        # wider than this only a coloured middle counts: dark corners look like a hotspot


def wanted(s):
    return bool(s.get("fix_hotspot") or s.get("fix_leaks"))


class Plan:
    """What the photos of one set need. get(path) is what engine/ir_fixes.py asks for each photo."""

    def __init__(self, s):
        self.hot, self.leaks = bool(s.get("fix_hotspot")), bool(s.get("fix_leaks"))
        self.maps, self.why, self._spots, self.about = {}, {}, {}, {}
        self._leak_maps = LM.maps() if self.leaks else []
        self.known, self.notes = {}, {}                           # notes: for the diagnostics log

    def get(self, path, other=None):
        path = str(path)
        if path not in self.known:
            try:
                self.known[path] = self._look(path)
            except Exception as e:                               # never in the way of the cleaning itself
                core.alog(f"Fixes for {path}: {e}", "warning", exc=True)
                self.known[path] = {}
        return self.known[path] or other

    def _look(self, path):
        if not H.is_raw(Path(path)):
            return {}
        meta, todo = LN.meta_for(path) or {}, {}
        note = self.notes[path] = {"lens": LN.lens_id(meta) or None, "filter": LN.tag_of(path) or None}
        if self.hot:
            key, why = self._spot(meta, path)
            if not key and why != "no hotspot":
                key = self._near(meta, path)
                if key:
                    todo["near"] = True
            if key:
                todo["hotspot"] = key
                note["flat_field"] = json.loads(key)[1 if todo.get("near") else 0]
            else:
                self.why[path], self.about[path] = why, meta
                note["hotspot_left"] = why
        leaks = []
        for i in LM.fitting(meta, self._leak_maps):
            much = i["rate"] * (meta.get("exposure") or 0) * (meta.get("iso") or 0) / 100 * BRIGHTER
            if much < LK.FAINT:                                  # far too short an exposure to show it
                continue
            if i["file"] not in self.maps:
                got = LM.load(i)
                if got is None:
                    continue
                self.maps[i["file"]] = got
            leaks.append((i["file"], min(100.0, much)))
        if leaks:
            todo["leaks"] = leaks
            note["leak_maps"] = [Path(k).name for k, _most in leaks]
        return todo

    def _spot(self, meta, path):
        got, part, words = LN.choose_flat(meta, LN.tag_of(path))
        if not got:
            return None, words
        key = json.dumps([[n for n, _i in got], round(part, 3)])
        if key not in self._spots:
            flat, words = LN.flat_for(meta, path)
            if flat is None:
                return None, words
            spot = spot_of(flat, meta)
            self._spots[key] = spot is not None
            if spot is not None:
                self.maps[key] = spot
        return (key, "") if self._spots[key] else (None, "no hotspot")

    def _near(self, meta, path):
        """The hotspot of the nearest flat field for this lens and filter, for a photo without one of its own."""
        for n, _i in LN.nearest_flats(meta, LN.tag_of(path))[:1]:
            key = json.dumps(["near", n])
            if key not in self._spots:
                flat = LN.load_flat(n)
                spot = HS.only_spot(flat, LN.focal35(meta)) if flat is not None else (None, {"colour": 0})
                self._spots[key] = spot[0] is not None and spot[1]["colour"] >= HS.FAINT      # (its colour is what is measured)
                if self._spots[key]:
                    self.maps[key] = spot[0]
            return key if self._spots[key] else None
        return None

    def look_at(self, files, stop=None):
        """Decide for all these photos. Returns lines for the log."""
        raws = [str(f) for f in files if H.is_raw(Path(f))]
        for f in raws:
            if stop is not None and stop.is_set():
                break
            self.get(f)
        return self.words(raws)

    def words(self, raws):
        n = lambda k, one, more: f"{k} {one if k == 1 else more}"  # noqa: E731
        out, todo = [], [self.known.get(f) or {} for f in raws]
        if self.hot and raws:
            k = sum("hotspot" in t and not t.get("near") for t in todo)
            if k:
                out.append(f"Hotspot: {n(k, 'photo needs', 'photos need')} it taken off.")
            k = sum(bool(t.get("near")) for t in todo)
            if k:
                out.append(f"Hotspot: {n(k, 'photo has', 'photos have')} no flat field that fits. The nearest one for the lens and "
                           "filter is tried, and used only where the hotspot shows.")
            out += self._missing(raws)
        k = sum("leaks" in t for t in todo)
        if k:
            out.append(f"Light leak: {n(k, 'photo is', 'photos are')} checked for it, and it is taken out where it shows.")
        return out

    def _missing(self, raws):
        """Which photos are left alone, and what is missing for them."""
        by = {}
        for f in raws:
            why, m = self.why.get(f), self.about.get(f) or {}
            if not why or why == "no hotspot":
                continue
            lens = m.get("lens") or ("%g-%g mm lens" % tuple(m["lens_range"][:2]) if any(m.get("lens_range") or ()) else "lens not recorded")
            what = ", ".join(x for x in (m.get("camera") or "", lens, LN.filter_name(LN.tag_of(f)) or "no filter tag") if x)
            if "was made near" in why:
                why = "no flat field near its zoom position and aperture"
            at = by.setdefault((what, why), {})
            focal, stop = m.get("focal"), full_stop(m.get("fnumber"))
            setting = " ".join(x for x in (f"{focal:g} mm" if focal else "", f"f/{stop:g}" if stop else "") if x)
            at[setting] = at.get(setting, 0) + 1
        out = []
        for (what, why), at in sorted(by.items(), key=lambda x: -sum(x[1].values())):
            k = sum(at.values())
            most = [f"{s} ({c})" for s, c in sorted(at.items(), key=lambda x: -x[1]) if s]
            out.append(f"Hotspot: {k} photo{'s' if k != 1 else ''} left as {'they are' if k != 1 else 'it is'}. {what}: {why}."
                       + (f" Taken at {', '.join(most[:6])}{f' and {len(most) - 6} other settings' if len(most) > 6 else ''}." if most else ""))
        return out[:MOST_TOLD] + ([f"Hotspot: {len(out) - MOST_TOLD} more lenses or filters without a flat field that fits."]
                                  if len(out) > MOST_TOLD else [])

    def for_workers(self):
        """The decisions as a plain dict, to send to the processes that clean."""
        return {k: v for k, v in self.known.items() if v}


def spot_of(flat, meta):
    """The hotspot alone in a flat field, or None if there is none to speak of at this aperture."""
    spot, m = HS.only_spot(flat, LN.focal35(meta))
    if spot is None or (m["colour"] < HS.FAINT and (meta.get("fnumber") or 0) < WIDE):
        return None
    return spot


def put_in(args, s, files=None, stop=None):
    """Decide what the photos need and put that in the cleaning's own settings. files None: photos that are
    still to come (watching a folder), each decided when it arrives. Returns lines for the log."""
    if not wanted(s):
        return []
    plan = Plan(s)
    if files is None:
        args.fixes, args.fix_maps, args.fix_notes = plan, plan.maps, plan.notes
        return []
    lines = plan.look_at(files, stop)
    args.fixes, args.fix_maps, args.fix_notes = plan.for_workers(), plan.maps, plan.notes
    return lines
