"""The steps of a photo's edit and its saved versions, kept in the data folder
(develop/history/<hash>.json) so both are still there after the photo or Unveil was
closed. No GUI here."""
from __future__ import annotations

import copy
import json
import os
import time

from . import core, develop_store as DS
from .core import C

MAX_BYTES = 3_000_000              # long brush strokes add up: the oldest steps go first
EMPTY = {"versions": [], "steps": [], "at": 0}
_GROUPS = {"wb": "White balance picked", "wb_axes": "", "mixer": "Channel mixer", "const": "Channel mixer",
           "gray": "Channel mixer", "mono": "Channel mixer", "ranges": "Colour ranges", "curves": "Curves",
           "grade": "Colour grading", "points": "Single colours", "skin": "Picked skin", "skin_area": "Protected skin area", "spots_ref": "",
           "crop": "Crop", "aspect": "Crop shape", "teq": "Tone equalizer", "local": "Masks",
           "auto_levels": "Auto levels", "auto_color": "Neutral midtones", "auto_dust": "Sensor dust",
           "tone_curve": "Highlight curve", "hdr": "HDR", "lens_on": "Lens correction", "lens_name": "Lens correction",
           "lens_dist": "Lens correction", "lens_tca": "Lens correction", "lens_vig": "Lens correction",
           "flat": "Flat field", "gamut": "Strong colours", "mono_raw": "Black and white from the sensor",
           "nr_method": "RAW noise reduction"}
_TOP = {"look": "Look", "raw_wb": "RAW white balance", "engine": "RAW engine", "highlights": "RAW highlights",
        "steps": "Photoshop action", "action_label": "Photoshop action", "trim": "Video start / end"}
_NAMES = {"hdr_peak": "HDR brightest", "hdr_boost": "HDR highlight boost",
          "hot_size": "Hotspot size", "hot_bright": "Hotspot brightness", "hot_blue": "Hotspot colour",
          "hot_green": "Hotspot green", "flat_strength": "Flat field strength", "grade_blend": "Grading overlap",
          "grade_balance": "Grading balance"}      # sliders whose label needs its section's title


class Step(dict):
    """One state of the edit (the same keys as Develop's settings), what led to it, and when.
    Never changed once made: steps share their settings."""

    def __init__(self, settings, what="", when=None):
        super().__init__(settings)
        self.what = what
        self.when = when if when is not None else now()


def now():
    return time.strftime("%Y-%m-%d %H:%M")


def _file(path):
    d = DS.folder() / "history"
    d.mkdir(parents=True, exist_ok=True)
    return d / DS._file(path).name


# ------------------------------------------------------------------ what changed
def equal(a, b):
    """Whether two settings are the same, also as 0 and 0.0, or as a tuple and a list."""
    if a == b:
        return True
    return json.loads(json.dumps(a, default=str)) == json.loads(json.dumps(b, default=str))


def _spots(a, b):
    n = len(b) - len(a)
    if n > 1 and equal(b[:len(a)], a):
        return f"{n} spots removed"
    if abs(n) != 1:
        return "Spots"
    longer, shorter = (b, a) if n > 0 else (a, b)
    odd = next((s for i, s in enumerate(longer) if i >= len(shorter) or s != shorter[i]), {})
    what, done = {"fill": ("Filled area", "Area filled"), "eye": ("Red eye", "Red eye fixed")}.get(
        odd.get("kind"), ("Spot", "Spot removed"))
    return done if n > 0 else f"{what} taken back"


def describe(before, after, sliders=None):
    """In a few words what changed between two states. sliders: {setting: (label, format)}."""
    a, b = C.merge_params(before.get("params")), C.merge_params(after.get("params"))
    if after.get("look") != before.get("look") and after.get("look"):
        return f"Look: {after['look']}"
    top = [k for k in _TOP if not equal(before.get(k), after.get(k))]
    if "action_label" in top and after.get("action_label"):
        return f"Photoshop action: {after['action_label']}"
    out = []
    for k in top:
        out.append(f"{_TOP[k]}: {after[k]}" if k in ("raw_wb", "engine", "highlights") else _TOP[k])
    for k in b:
        if equal(a[k], b[k]):
            continue
        if k == "spots":
            out.append(_spots(a[k], b[k]))
        elif k in _GROUPS:
            out.append(_GROUPS[k])
        elif k in (sliders or {}):
            label, fmt = sliders[k]
            try:
                label = _NAMES.get(k, label)
                out.append(f"{label} {fmt.format(float(b[k]))}")
            except (TypeError, ValueError, AttributeError):
                out.append(label)
        else:
            out.append(k.replace("_", " ").capitalize())
    out = [w for w in dict.fromkeys(out) if w]
    if len(out) > 3:
        return f"{len(out)} settings"
    return ", ".join(out) or "Changed"


# ------------------------------------------------------------------ the file
def _pack(steps):
    """Each step as what differs from the one before it."""
    out, last = [], None
    for s in steps:
        d = {"what": s.what, "when": s.when}
        if last is None:
            d["all"] = dict(s)
        else:
            p, q = last.get("params") or {}, s.get("params") or {}
            d["params"] = {k: v for k, v in q.items() if k not in p or p[k] != v}
            d["top"] = {k: v for k, v in s.items() if k != "params" and (k not in last or last[k] != v)}
            gone = [k for k in p if k not in q]
            if gone:
                d["gone"] = gone
        out.append(d)
        last = s
    return out


def _unpack(packed):
    out, cur = [], None
    for d in packed:
        if "all" in d:
            cur = d["all"]
        else:
            params = {k: v for k, v in (cur.get("params") or {}).items() if k not in d.get("gone", ())}
            params.update(d["params"])
            cur = dict(cur, **d["top"])
            cur["params"] = params
        out.append(Step(cur, d.get("what", ""), d.get("when", "")))
    return out


def read(path):
    """{"versions": [{"name", "when", "settings"}], "steps": [Step], "at": the step the photo is at}."""
    try:
        f = _file(path)
        text = f.read_text(encoding="utf-8")
    except OSError:
        return copy.deepcopy(EMPTY)
    try:
        d = json.loads(text)
        versions = [v for v in d.get("versions") or [] if v.get("name") and v["settings"].get("params") is not None]
        steps = _unpack(d.get("steps") or [])
        return {"versions": versions, "steps": steps, "at": min(max(int(d.get("at", 0)), 0), max(len(steps) - 1, 0))}
    except Exception as e:                             # keep it: the next save would write over it
        core.alog(f"Develop: the history of {path} can't be read ({e})", "warning")
        try:
            os.replace(f, f.with_suffix(".bad"))
        except OSError:
            pass
        return copy.deepcopy(EMPTY)


def write(path, versions, steps, at):
    """Remember the versions and steps; with nothing worth keeping there is no file."""
    f = _file(path)
    if not versions and len(steps) < 2:
        try:
            f.unlink()
        except OSError:
            pass
        return
    steps = list(steps)
    packed = [json.dumps(d) for d in _pack(steps)]
    room = MAX_BYTES - sum(map(len, packed))
    cut = 0
    while room < 0 and cut < at:                       # never the step the photo is at
        room += len(packed[cut])
        cut += 1
    if cut:
        steps, at = steps[cut:], at - cut
        packed[:cut + 1] = [json.dumps(d) for d in _pack(steps[:1])]
    head = json.dumps({"path": str(path), "versions": versions, "at": at})
    text = head[:-1] + ', "steps": [' + ", ".join(packed) + "]}"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(f)


def renamed(old, new):
    """The photo has another name now: its steps and versions go with it."""
    a, b = _file(old), _file(new)
    if a != b and b.exists():                          # left by an earlier photo of that name
        os.replace(b, b.with_suffix(".bad"))
    try:
        text = a.read_text(encoding="utf-8")
    except FileNotFoundError:
        return
    try:
        text = json.dumps(dict(json.loads(text), path=str(new)))
    except (ValueError, TypeError):                    # damaged: read() says so when it is opened
        pass
    tmp = b.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(b)
    if a != b:
        a.unlink(missing_ok=True)


def free_name(versions, name=""):
    """A version name that isn't taken: 'Version 3', or 'Sunset (2)'."""
    names = {v["name"].casefold() for v in versions}
    name = name.strip()
    if name and name.casefold() not in names:
        return name
    n = 2 if name else 1
    while True:
        t = f"{name} ({n})" if name else f"Version {n}"
        if t.casefold() not in names:
            return t
        n += 1


def same_edit(a, b):
    """Whether two states are the same edit, also when one was saved by an older Unveil."""
    if a is None or b is None:
        return a is b
    f = lambda s: dict({k: v for k, v in s.items() if v}, params=C.merge_params(s.get("params")))
    return equal(f(a), f(b))
