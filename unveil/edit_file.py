"""Edit files (.unveil): the edits of one or more photos, to take from the phone to the PC or back.
No GUI here, and nothing of Android's: both use it.

A zip file with
    edits.json          {"unveil_edits": 1, "version", "from": "pc" or "phone", "edits": [{"photo", "edit", "when"}]}
    masks/<name>.png    the finished smart masks those edits use (unveil/smart_masks.py)
"photo" is {"id", "name", "size"}. The id is made from what is in the photo's file, so a photo is known again
in any folder and under any name. The photo itself isn't in the file.

"edit" is as Develop keeps it, with two things of the phone ("filter", "cleaning") and, in "params", only
what differs from the defaults. Whatever the side that opens it has no use for, such as the RAW engine on
the phone or a setting of a newer Unveil, is put under "kept" in its own edit, and goes back into the next
file: nothing is lost on the way there and back."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import os
import re
import time
import zipfile
from pathlib import Path

from . import core, library as LB, on_photo as OP, smart_masks as SM
from .core import C

ENDING = ".unveil"
FORMAT = 1
PC = ("look", "steps", "action_label", "raw_wb", "engine", "highlights", "trim")      # beside "params"
PHONE = ("look", "steps", "raw_wb", "filter", "cleaning")
OWN = ("params", "kept", "path", "when", "name", "size", "version", "before", "recovered", "raw_wb_gains", "raw_wb_from")
CLEANING = {"standard": "Standard", "hq": "High quality", "nind": "High quality"}     # the phone's word for "nr_method"
MOST_JSON, MOST_MASK, MOST_MASKS, MOST_SIDE = 100_000_000, 20_000_000, 400_000_000, 8000
_ID, _MASK = re.compile(r"[0-9a-f]{32}"), re.compile(r"[0-9a-f]{20}")
_MASK_KEYS = {"name", "on", "shapes", "range", "invert", "opacity", "mask_blur"} | {s[1] for s in OP.ADJ_SLIDERS}
if importlib.util.find_spec("ir_areas"):                   # masks with a look of their own
    _MASK_KEYS |= {"look", "look_amount", "soften", "grow", "color", "color_hue"}


def photo_id(path):
    """What tells this photo from others: made from everything in its file. (As the phone files its edits.)"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for part in iter(lambda: f.read(1 << 20), b""):
            h.update(part)
    return h.hexdigest()[:32]


# ---------------------------------------------------------------- an edit on its way
def outgoing(settings, **more):
    """A photo's settings as they go into a file. more: "filter" and "cleaning"."""
    kept, usual = settings.get("kept") or {}, C.default_params()
    out = dict(kept.get("top") or {})
    out.update({k: v for k, v in {**settings, **more}.items() if k not in OWN and v is not None})
    out["params"] = dict(kept.get("params") or {})
    params = settings.get("params") or {}
    out["params"].update({k: v for k, v in {**params, **C.merge_params(params)}.items() if k not in usual or v != usual[k]})
    gains = core.RAW_WB_CHOICES.get(out.get("raw_wb"), "")
    if "," in gains:                                       # the user's own: the other side can't know it
        out["raw_wb_gains"] = gains
        e = next((e for e in LB.filter_wb().saved if e["name"] == out["raw_wb"]), None)
        out["raw_wb_from"] = [e["camera"], e["filter"]] if e else ["", ""]
    return json.loads(json.dumps(out))


def incoming(edit, mine):
    """The settings of a file's edit for this side, which uses `mine` (PC or PHONE); the rest under "kept"."""
    usual, params = C.default_params(), edit["params"]
    out = {k: copy.deepcopy(edit[k]) for k in mine if k in edit}
    out["params"] = C.merge_params(copy.deepcopy({k: v for k, v in params.items() if k in usual}))
    kept = {"params": {k: v for k, v in params.items() if k not in usual},
            "top": {k: v for k, v in edit.items() if k not in mine and k not in OWN and k != "filter"}}
    if mine is PC:
        method, cleaning = out["params"]["nr_method"], edit.get("cleaning")
        if cleaning in CLEANING.values() and CLEANING.get(method) != cleaning:
            out["params"]["nr_method"] = next(k for k, v in CLEANING.items() if v == cleaning)
        if cleaning != "Off":                              # (the PC has no such choice)
            kept["top"].pop("cleaning", None)
    elif "cleaning" not in edit:
        out["cleaning"] = CLEANING.get(out["params"]["nr_method"], "Standard")
    kept = copy.deepcopy({k: v for k, v in kept.items() if v})
    if kept:
        out["kept"] = kept
    return out


def cleaning_of(settings):
    """What the phone calls the RAW noise reduction of a PC's edit."""
    method = (settings.get("params") or {}).get("nr_method", "standard")
    off = ((settings.get("kept") or {}).get("top") or {}).get("cleaning") == "Off" and method == "standard"
    return "Off" if off else CLEANING.get(method, "Standard")


def own_white_balance(edit):
    """The name of the edit's RAW white balance here. One the user measured on the other side is added."""
    name, gains = edit.get("raw_wb"), edit.get("raw_wb_gains")
    if not name or not gains or core.RAW_WB_CHOICES.get(name) == gains:
        return name
    camera, tag = (list(edit.get("raw_wb_from") or []) + ["", ""])[:2]
    return LB.filter_wb().take(name, [float(x) for x in gains.split(",")], camera, tag)


def _same_kind(v, usual):
    if isinstance(usual, bool):
        return isinstance(v, bool)
    if isinstance(usual, (int, float)):
        return isinstance(v, (int, float)) and math.isfinite(v)
    return v is None or usual is None or isinstance(v, type(usual))


def _checked(e):
    """One of a file's edits, or an error when something in it can't be right."""
    photo, edit = e["photo"], e["edit"]
    if not _ID.fullmatch(photo["id"]) or not isinstance(photo["name"], str):
        raise ValueError("no photo")
    usual = C.default_params()
    for k, v in edit["params"].items():
        if k in usual and not _same_kind(v, usual[k]):
            raise ValueError(k)
    for k, kind in (("look", str), ("raw_wb", str), ("filter", str), ("cleaning", str), ("steps", list), ("engine", str),
                    ("highlights", str), ("action_label", str), ("trim", list), ("raw_wb_gains", str)):
        if k in edit and not isinstance(edit[k], kind):
            raise ValueError(k)
    if "raw_wb_gains" in edit:
        gains = [float(x) for x in edit["raw_wb_gains"].split(",")]
        if len(gains) != 3 or not all(0 < x < 1000 for x in gains):
            raise ValueError("white balance")
    if any(s.get("type") is None for a in edit["params"].get("local") or [] for s in a.get("shapes") or []):
        raise ValueError("mask")
    if any(not _same_kind(s.get("unsure", 0), 0) for a in edit["params"].get("local") or [] for s in a.get("shapes") or []):
        raise ValueError("unsure")
    C.build_steps(C.merge_params({k: v for k, v in edit["params"].items() if k in usual}), edit.get("steps") or [])
    size = photo.get("size")
    return {"photo": {"id": photo["id"], "name": re.split(r"[\\/]", photo["name"])[-1][:200],
                      "size": size if isinstance(size, int) else None},
            "edit": edit, "when": str(e.get("when") or "")[:19]}


# ---------------------------------------------------------------- what looks different here
def differs(edit, phone, version="", raw=True):
    """([what this side can't do, so the photo looks different], [what it shows, but can't change])."""
    p = C.merge_params({k: v for k, v in edit["params"].items() if k in C.default_params()})
    usual = C.default_params()
    cant, fixed = [], []
    masks = p["local"] or []
    if phone:
        if raw and str(edit.get("engine")).startswith("Darktable"):
            cant.append("Darktable's RAW development")
        if raw and p["mono_raw"]:
            cant.append("black and white from the sensor")
        if raw and p["nr_method"] == "nind":
            cant.append("AI noise reduction (High quality stands in for it)")
        if p["lens_on"]:
            cant.append("lens correction")
        if p["flat"] or p["flat_auto"]:
            cant.append("the flat field")
        if p["hdr"]:
            cant.append("HDR")
        for name, keys in (("tone equalizer", ("teq",)), ("highlight curve", ("tone_curve",)), ("single colours", ("points",)),
                           ("protected skin", ("skin",)), ("hotspot sliders", ("hot_bright", "hot_blue", "hot_green"))):
            if any(p[k] != usual[k] for k in keys):
                fixed.append(name)
        if any((a.get("look") or {}).get("name") for a in masks) and "look" in _MASK_KEYS:
            fixed.append("looks of masks")
    else:
        if raw and edit.get("cleaning") == "Off":
            cant.append("no cleaning (the PC always cleans RAW photos)")
        if p["flat"] and not p["flat_auto"]:
            from . import lenses
            if p["flat"] not in [n for n, _i in lenses.flats()]:
                cant.append(f"the flat field '{p['flat']}', which isn't on this computer")
    if any(k not in usual for k in edit["params"]) or \
            any(k not in PC + PHONE + OWN for k in edit) or any(set(a) - _MASK_KEYS for a in masks):
        cant.append("settings of a newer Unveil" + (f" ({version})" if version else ""))
    return cant, fixed


def in_words(things):
    """"a", "a and b", "a, b and c"."""
    things = list(dict.fromkeys(things))
    return " and ".join([", ".join(things[:-1])] * (len(things) > 1) + things[-1:])


# ---------------------------------------------------------------- the file
def _mask_names(x):
    """The finished masks anywhere in an edit."""
    if isinstance(x, dict):
        return {n for k, v in x.items() for n in ([v] if k in ("mask", "doubts") and isinstance(v, str) and _MASK.fullmatch(v) else _mask_names(v))}
    return {n for v in x for n in _mask_names(v)} if isinstance(x, list) else set()


def write(path, edits, made_on):
    """edits: [{"photo": {"id", "name", "size"}, "edit": outgoing(...), "when"}]. Complete or not at all."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    about = {"unveil_edits": FORMAT, "version": core.VERSION, "from": made_on, "edits": edits}
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("edits.json", json.dumps(about))
            for name in sorted(_mask_names([e["edit"] for e in edits])):
                data = SM._read(name)
                if data:                                   # (one that is gone is found again, or said to be lost)
                    z.writestr(zipfile.ZipInfo(f"masks/{name}.png", time.localtime()[:6]), data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


class Box:
    """What is in an edit file. bad: how many of its edits are damaged and left out."""

    def __init__(self, version, made_on, edits, masks, bad):
        self.version, self.made_on, self.edits, self.masks, self.bad = version, made_on, edits, masks, bad

    def keep_masks(self, edit):
        """Put the masks of this edit where the other finished masks are."""
        for name in _mask_names(edit):
            if name in self.masks:
                SM.take(name, self.masks[name])


def _whole_mask(name, data):
    """Whether this is the mask of that name: a picture of a sensible size that wasn't changed."""
    if hashlib.sha256(data).hexdigest()[:20] != name or data[:8] != b"\x89PNG\r\n\x1a\n":
        return False
    return all(0 < int.from_bytes(data[at:at + 4], "big") <= MOST_SIDE for at in (16, 20))


def read(path):
    """The Box of an edit file; ValueError, in words that can be shown, when it isn't one."""
    try:
        with zipfile.ZipFile(path) as z:
            info = z.getinfo("edits.json")
            if info.file_size > MOST_JSON:
                raise ValueError("it is too big")
            d = json.loads(z.read(info).decode("utf-8"))
            kind, found = d["unveil_edits"], d["edits"]
            if kind == FORMAT:
                masks, room = {}, MOST_MASKS
                for i in z.infolist():
                    m = re.fullmatch(r"masks/([0-9a-f]{20})\.png", i.filename)
                    room -= i.file_size
                    if m and i.file_size <= MOST_MASK and room > 0:
                        data = z.read(i)
                        if _whole_mask(m[1], data):
                            masks[m[1]] = data
    except OSError:
        raise
    except Exception as e:                                 # noqa: BLE001  (whatever a damaged zip file brings)
        raise ValueError("this isn't an edit file from Unveil, or it is damaged") from e
    if kind != FORMAT:
        raise ValueError("this edit file was made by a newer Unveil: update this one first")
    edits, bad = [], 0
    for e in found if isinstance(found, list) else []:
        try:
            edits.append(_checked(e))
        except Exception as err:                           # noqa: BLE001
            core.alog(f"Edit file: an edit in {path} is damaged: {err}", "warning")
            bad += 1
    if not edits:
        raise ValueError("there is no edit in this file that can be used")
    return Box(str(d.get("version") or "")[:20], d.get("from"), edits, masks, bad)


# ---------------------------------------------------------------- on the PC: which photo is which
def find_photos(edits, files, more=lambda: ()):
    """[(edit, photo or None, sure)] for a file's edits. files: where to look first; more(): further photos, asked
    for only when some weren't found. Not sure: only the name is the same."""
    ids, out = {}, [(e, None, False) for e in edits]

    def same(f, e):
        try:
            if f not in ids:
                ids[f] = photo_id(f)
            return ids[f] == e["photo"]["id"]
        except OSError:
            return False

    def look(files):
        left = [i for i, (_e, _f, sure) in enumerate(out) if not sure]
        sizes = {edits[i]["photo"]["size"] for i in left} - {None}
        names = {edits[i]["photo"]["name"].casefold() for i in left}
        by_size, by_name = {}, {}
        for f in dict.fromkeys(map(str, files)):
            try:
                n = os.stat(f).st_size
            except OSError:
                continue
            if n in sizes:
                by_size.setdefault(n, []).append(f)
            if Path(f).name.casefold() in names:
                by_name.setdefault(Path(f).name.casefold(), []).append(f)
        for i in left:
            photo = edits[i]["photo"]
            named = by_name.get(photo["name"].casefold(), [])
            hit = next((f for f in by_size.get(photo["size"], named if photo["size"] is None else []) if same(f, edits[i])), None)
            if hit or (named and not out[i][1]):
                out[i] = (edits[i], hit or named[0], bool(hit))
    look(files)
    if any(not sure for _e, _f, sure in out):
        look(more())
    return out


def for_pc(box, e, path):
    """The complete settings for a photo on this computer."""
    from . import batch as BT, edit_copy as EC
    edit = e["edit"]
    box.keep_masks(edit)
    new = EC.fresh(path, edit.get("filter") if edit.get("filter") in LB.FILTERS else None)
    new.update(engine=next(iter(BT.RAW_ENGINES)))          # the phone develops as Unveil does
    new.update(incoming(edit, PC))
    new["raw_wb"] = own_white_balance(edit) or new["raw_wb"]
    return new


def give(box, todo, progress=None):
    """Give photos on the PC their edits. todo: [(edit, photo)]. Returns what edit_copy.paste does, so that
    edit_copy.take_back undoes it. The edit a photo had stays in its history."""
    from . import develop_store as DS, edit_copy as EC, edit_history as EH
    done, same, failed = {}, 0, []
    what = "Edit from the phone" if box.made_on == "phone" else "Edit from a file"
    for i, (e, path) in enumerate(todo):
        try:
            own, new = DS.get(path), for_pc(box, e, path)
            tag = e["edit"].get("filter")
            if tag in LB.FILTERS and tag and not LB.tags().get(path):
                LB.tags().set([path], tag)
            if own is not None and EH.same_edit(EC._core(own), new):
                same += 1
            else:
                if own is not None:
                    h = EH.read(path)
                    steps = h["steps"][:h["at"] + 1]
                    if not steps or not EH.same_edit(steps[-1], EC._core(own)):
                        steps.append(EH.Step(EC._core(own), "Edit so far"))
                    EH.write(path, h["versions"], steps + [EH.Step(new, what)], len(steps))
                DS.put(path, new)
                done[str(path)] = (own, EC._core(DS.get(path)))
        except Exception as err:                           # noqa: BLE001  (the others still get theirs)
            failed.append((str(path), str(err)))
        if progress:
            progress(i + 1, len(todo))
    return {"done": done, "same": same, "left": {}, "failed": failed}


def from_pc(todo, progress=None):
    """The edits of photos on the PC, for write(). todo: [(photo, its filter tag, its settings)]."""
    out = []
    for i, (path, tag, settings) in enumerate(todo):
        out.append({"photo": {"id": photo_id(path), "name": Path(path).name, "size": os.stat(path).st_size},
                    "edit": outgoing(settings, filter=tag or "", cleaning=cleaning_of(settings)), "when": settings.get("when", "")})
        if progress:
            progress(i + 1, len(todo))
    return out
