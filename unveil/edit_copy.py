"""Giving many photos (parts of) one photo's edit, without exporting anything: only the
remembered Develop settings change. No GUI here."""
from __future__ import annotations

import copy
import os
from pathlib import Path

from . import batch as BT, core, develop_store as DS, library as LB, smart_masks as SM
from .core import C, R

NO_LOOK = "Original (no changes)"
# (name, label, what it is, settings in "params", other settings, ticked at first)
# "look" takes every setting in "params" that no other part names.
PARTS = [
    ("look", "Look, colour and effects", "The look and its strength, the channel mixer, colour, curves, single "
     "colours, colour grading, foliage, vignette, glow, halation and grain", (),
     ("look", "steps", "action_label"), True),
    ("wb", "White balance and exposure", "The picked neutral, Temperature, Tint and Exposure. Right for photos taken in "
     "the same light with the same camera settings", ("wb", "wb_axes", "temp", "tint", "exposure"), (), False),
    ("raw_wb", "RAW white balance", "The white balance RAW files are developed with, such as the one for your "
     "filter. Unticked, a photo without an edit gets the one of its filter tag", (), ("raw_wb",), True),
    ("raw", "RAW development", "The RAW engine and its highlights, strong colours, and black and white from the "
     "sensor", ("gamut", "mono_raw"), ("engine", "highlights"), True),
    ("tone", "Highlights, tone equalizer and HDR", "The highlight curve, the tone equalizer and the HDR settings",
     ("tone_curve", "tm_contrast", "tm_white_ev", "tm_preserve", "teq", "teq_smooth", "teq_detail", "hdr", "hdr_peak",
      "hdr_boost"), (), True),
    ("detail", "Detail and noise", "Noise reduction, sharpening, clarity, texture, dehaze and defringe",
     ("nr_method", "nr_lum", "nr_color", "sharpen", "sharpen_radius", "sharpen_mask", "clarity", "texture", "dehaze", "defringe",
      "defringe_radius"), (), True),
    ("lens", "Lens, hotspot and sensor dust", "Lens correction, flat field, infrared hotspot and automatic dust "
     "removal. Right for photos taken with the same lens",
     ("auto_dust", "lens_on", "lens_name", "lens_dist", "lens_tca", "lens_vig", "flat", "flat_auto", "flat_strength", "hot_size",
      "hot_bright", "hot_blue", "hot_green"), (), True),
    ("crop", "Crop, straighten and tilt", "The crop and its shape, the angle and the vertical / horizontal tilt",
     ("angle", "crop", "aspect", "persp_v", "persp_h"), (), False),
    ("spots", "Removed spots, filled areas and red eyes", "At the same places, so for photos of the same view, or dust that "
     "sits in the same place on all of them", ("spots",), (), False),
    ("masks", "Masks", "With the same settings. A sky, subject or background is found again on each photo; drawn "
     "shapes and picked objects stay at the same places, so for photos of the same shape", ("local",), (),
     False),
    ("skin", "Picked skin", "The skin that keeps out of the look, for photos in the same light",
     ("skin", "skin_amount", "skin_size"), (), False),
    ("skin_area", "Painted skin area", "Where picked skin is protected, at the same places, so for photos of the "
     "same view", ("skin_area",), (), False),
]
NAMES = [p[0] for p in PARTS]
FIRST = [p[0] for p in PARTS if p[5]]
# the setting of each part that is placed on the photo, relative to one photo size they share (spots_ref)
PLACED = {"spots": "spots", "masks": "local", "skin_area": "skin_area"}


def _elsewhere():
    return {k for p in PARTS for k in p[3]} | {"spots_ref"}


def keys_of(part):
    """The settings in "params" that belong to a part."""
    if part == "look":
        other = _elsewhere()
        return [k for k in C.default_params() if k not in other]
    return list(next(p[3] for p in PARTS if p[0] == part))


def fresh(path, tag=None):
    """The settings a photo without an edit starts from: as developed, by its filter tag."""
    s = core.load_settings()
    wb = LB.wb_for(path, tag)
    return {"params": C.merge_params({"gamut": LB.gamut_for(tag)}), "steps": [], "action_label": "", "look": NO_LOOK,
            "raw_wb": wb if wb in core.RAW_WB_CHOICES else next(iter(core.RAW_WB_CHOICES)),
            "engine": s.get("raw_engine") or next(iter(BT.RAW_ENGINES)), "highlights": s.get("dt_highlights") or "",
            "trim": None}


def used(settings, part):
    """Whether an edit does anything in this part."""
    params, d = C.merge_params(settings.get("params")), C.default_params()
    if part == "look":
        if settings.get("steps") or settings.get("look") not in ("", None, NO_LOOK):
            return True
    if part in ("raw_wb", "raw"):
        return True
    return any(not DS.same(params[k], d[k]) for k in keys_of(part))


def merge(own, source, parts):
    """(settings, left out): the edit `own` with these parts of `source` in place of its own.
    Spots, masks or a painted skin area are left out when what the photo keeps of the others is
    placed for a different photo size."""
    out = copy.deepcopy(own)
    a, b = C.merge_params(out.get("params")), C.merge_params(copy.deepcopy(source.get("params")))
    left = []
    kept = any(_placed(k, a[k]) for part, k in PLACED.items() if part not in parts)
    same = _same_size(a["spots_ref"], b["spots_ref"])
    for name, _label, _tip, _keys, extra, _on in PARTS:
        if name not in parts:
            continue
        if _placed(PLACED.get(name), b.get(PLACED.get(name))):
            if kept and not same:
                left.append(name)
                continue
            if not (kept and same):
                a["spots_ref"] = b["spots_ref"]
        for k in keys_of(name):
            a[k] = b[k]
        for k in extra:
            if k in source:
                out[k] = copy.deepcopy(source[k])
    out["params"] = a
    return out, left


def _placed(key, value):
    """Whether this setting has anything at a place of its own (a sky mask is found, not placed)."""
    return SM.placed(value) if key == "local" else bool(value)


def _same_size(a, b):
    """Whether places stored for photos of these sizes mean the same pixels."""
    if not a or not b:
        return a == b
    q = R.place(0, 0, a, float(b[0]), float(b[1]))
    return q is not None and q[2] == 1.0


def _core(d):
    return {k: v for k, v in (d or {}).items() if k not in ("path", "when")}


def _norm(p):
    return os.path.normcase(os.path.abspath(str(p)))


def targets(entries, source_path=None):
    """[(photo, filter tag, its edit or None)] of Library entries; the edit's own photo is left out."""
    out = []
    for e in entries:
        files = [e["path"], e.get("twin"), *(e.get("outputs") or [])]
        if source_path and _norm(source_path) in {_norm(f) for f in files if f}:
            continue
        src, own = BT.source_for(e)
        if own is None and not BT.V.is_video(src):
            src = Path(e["path"])                      # the file Develop opens
        out.append((src, e.get("tag"), own))
    return out


def paste(todo, source, parts, progress=None):
    """Give each photo of targets() these parts of the edit. Returns {"done": {path: (before, after)},
    "same": n, "left": {part: n}, "failed": [(path, error)]}."""
    done, same, left, failed = {}, 0, {}, []
    found_again = dict(source, params=SM.for_another_photo(source.get("params")))
    for i, (path, tag, own) in enumerate(todo):
        try:
            new, out = merge(own or fresh(path, tag), found_again, parts)
            for p in out:
                left[p] = left.get(p, 0) + 1
            if own is not None and DS.same(_core(own), _core(new)):
                same += 1
            else:
                DS.put(path, _core(new))
                done[str(path)] = (own, _core(new))
        except Exception as e:                         # the others still get theirs
            failed.append((str(path), str(e)))
        if progress:
            progress(i + 1, len(todo))
    return {"done": done, "same": same, "left": left, "failed": failed}


def take_back(done):
    """Undo a paste. Photos edited again since then stay as they are.
    Returns ({path: the edit it has now or None}, [paths kept])."""
    back, kept = {}, []
    for path, (before, after) in done.items():
        if not DS.same(_core(DS.get(path)), after):
            kept.append(path)
        elif before is None:
            DS.forget(path)
            back[path] = None
        else:
            DS.restore(path, before)
            back[path] = before
    return back, kept
