"""Batch Develop: give many photos a Develop look and save them at full size,
exactly as Develop's Save would (same loading, same recipe, same names).
No GUI here; the Library tab runs develop_many() in a background thread."""
from __future__ import annotations

import copy
import math
import os
from pathlib import Path

import cv2

import ir_hdr as HD
from ir_files import plain_reason, write_picture

from . import ai_noise as NR, core, darktable as DT, develop_store as DS, export_opts as EO, hotspot_log as HL, library as LB
from . import smart_masks as SM, video as V
from .core import C, H

SAVE_FORMATS = {"TIFF (16-bit)": ".tif", "JPEG": ".jpg", "PNG (16-bit)": ".png"}
RAW_ENGINES = {"Unveil (fast)": "unveil", "Darktable": "darktable"}
SIZES = {"Full size": 0, "Long edge 6000 px": 6000, "Long edge 4000 px": 4000, "Long edge 3000 px": 3000,
         "Long edge 2048 px (web)": 2048, "Long edge 1600 px": 1600, "Long edge 1080 px (social)": 1080}
DT_BASE_EV = 1.0                  # Darktable's plain render is ~1 stop darker than Unveil's (measured on D90 NEFs)
PER_PHOTO = ("wb", "wb_axes", "temp", "tint", "exposure",      # belong to one photo, not to a look
             "spots", "spots_ref", "angle", "crop", "aspect", "persp_v", "persp_h", "local",
             "skin", "skin_amount", "skin_size", "skin_area")

# where each photo's settings come from
OWN_ELSE_CURRENT = "own_else_current"   # its own saved settings, otherwise the current Develop settings
CURRENT_ALL = "current_all"             # the current Develop settings for every photo
OWN_ONLY = "own_only"                   # only photos that have their own saved settings


def look_slug(settings):
    look = (settings.get("look") or "").replace("My look: ", "") or settings.get("action_label") or "color"
    look = "".join(ch if ch.isalnum() else "_" for ch in look.split(" (")[0]).strip("_")[:30]
    return look or "color"


def out_path(src, settings, out_dir, ext, long_edge=0, options=None):
    src = Path(src)
    stem = src.stem[:-6] if src.stem.endswith("_clean") else src.stem
    size = f"_{int(long_edge)}px" if long_edge else ""
    return Path(out_dir) / f"{stem}_{look_slug(settings)}{size}{EO.suffix(options)}{ext}"


def source_for(entry):
    """Which file of a Library entry to develop, and its saved settings (or None).
    A file with remembered settings wins (the original, then a cleaned copy);
    otherwise a RAW original (it is cleaned with the hot-pixel map while loading),
    otherwise a cleaned copy (hot pixels already fixed), otherwise the original."""
    path, twin = Path(entry["path"]), entry.get("twin")
    candidates = [path] + ([Path(twin)] if twin else []) + [Path(o) for o in entry.get("outputs") or []]
    for c in candidates:
        s = DS.get(c)
        if s:
            return c, s
    if V.is_video(path):                  # a video: its hot-pixel-cleaned copy if there is one
        vids = [Path(o) for o in entry.get("outputs") or [] if V.is_video(o)]
        return (vids[0] if vids else path), None
    for c in (path, Path(twin) if twin else None):
        if c is not None and H.is_raw(c):
            return c, None
    outs = [Path(o) for o in entry.get("outputs") or [] if Path(o).suffix.lower() in (".tif", ".tiff", ".jpg", ".jpeg", ".png")]
    outs.sort(key=lambda o: o.suffix.lower() not in (".tif", ".tiff"))      # TIFF (16-bit) first
    return (outs[0] if outs else path), None


def settings_for(src, own, current, mode, tag=None, copy_wb=False, tag_wb=True):
    """The settings to use for one photo, or None to leave it out."""
    if own and mode != CURRENT_ALL:
        return own
    if mode == OWN_ONLY:
        return None
    s = copy.deepcopy(current)
    s.pop("trim", None)                   # a video's cut belongs to that video
    if not copy_wb:                       # the current photo's picked neutral / exposure aren't this photo's
        d = C.default_params()
        params = C.merge_params(s.get("params"))
        for k in PER_PHOTO:
            params[k] = copy.deepcopy(d[k])
        s["params"] = params
    else:
        s["params"] = SM.for_another_photo(s.get("params"))
    if tag_wb and tag and H.is_raw(Path(src)):
        wb = LB.wb_for(src, tag)
        if wb and wb in core.RAW_WB_CHOICES:
            s["raw_wb"] = wb
    return s


def _own_name(out, folder, photo, seen):
    """The name to save under: with the photo's folder in it if another photo has the plain one."""
    if seen.get(str(out).lower(), photo) == photo:
        return out
    first = out.with_name(f"{out.stem}_{folder or 'copy'}{out.suffix}")
    name, k = first, 1
    while seen.get(str(name).lower(), photo) != photo:
        k += 1
        name = first.with_name(f"{first.stem}_{k}{first.suffix}")
    return name


def plan(entries, current, mode, copy_wb=False, tag_wb=True, out_dir=None, ext=".tif", skip_existing=True,
         long_edge=0, options=None):
    """[(src, settings, out)] for the photos that will be developed, and the counts of
    photos left out: {"no_settings": n, "exists": n, "same": n} (same: a RAW and its JPEG
    chosen separately). Photos with the same name in different folders all get their own file."""
    todo, left = [], {"no_settings": 0, "exists": 0, "same": 0}
    seen = {}                              # file to be saved -> the photo it is for, without its ending
    for e in entries:
        src, own = source_for(e)
        s = settings_for(src, own, current, mode, e.get("tag"), copy_wb, tag_wb)
        if s is None:
            left["no_settings"] += 1
            continue
        vid = V.is_video(src)
        out = out_path(src, s, out_dir, V.out_suffix(src, V.ffmpeg()) if vid else ext, 0 if vid else long_edge,
                       None if vid else options)
        photo = os.path.normcase(os.path.abspath(Path(e["path"]).with_suffix("")))
        out = _own_name(out, Path(e["path"]).parent.name, photo, seen)
        if str(out).lower() in seen:
            left["same"] += 1
            continue
        seen[str(out).lower()] = photo
        if skip_existing and out.exists():
            left["exists"] += 1
            continue
        todo.append((src, s, out))
    return todo, left


def resize_long(img, long_edge):
    """Shrink so the long edge is at most long_edge px (never enlarges)."""
    h, w = img.shape[:2]
    if not long_edge or max(h, w) <= long_edge:
        return img
    s = long_edge / max(h, w)
    return cv2.resize(img, (max(1, round(w * s)), max(1, round(h * s))), interpolation=cv2.INTER_AREA)


def develop_one(src, settings, out, hotpixel_map=None, dt=None, stop=None, quality=95, long_edge=0, options=None,
                unsure=None):
    """Load, colour and save one photo (full size unless long_edge is set; JPEG at
    `quality`), with the export choices in options (export_opts; not for videos).
    unsure: a list that gets (photo, names of its masks that may be wrong). Returns the saved path."""
    src, out = Path(src), Path(out)
    if out.resolve() == src.resolve():
        raise ValueError("would overwrite the photo itself")
    if V.is_video(src):
        note = V.export_with_settings(src, settings, out, stop=stop)
        if note.startswith("stopped"):
            raise RuntimeError("stopped")
        return out
    result, info = developed(src, settings, hotpixel_map, dt, stop)
    result = resize_long(result, long_edge)
    out.parent.mkdir(parents=True, exist_ok=True)
    EO.save_photo(out, result, src, options, quality, hdr=info.get("hdr"))
    save_legends(out, info)
    if info.get("unsure"):
        core.alog(f"Batch develop: {src}: check these masks, they may be wrong: {', '.join(info['unsure'])}", "warning")
        if unsure is not None:
            unsure.append((src, info["unsure"]))
    return out


def developed(src, settings, hotpixel_map=None, dt=None, stop=None):
    """Load and colour one photo: (the finished photo at full size, what render says about it)."""
    src = Path(src)
    params = C.merge_params(copy.deepcopy(settings.get("params") or {}))
    LB.filter_wb()                                     # your own white balances have names too
    raw_wb = core.RAW_WB_CHOICES.get(settings.get("raw_wb"), "as-shot")
    use_dt = (RAW_ENGINES.get(settings.get("engine"), "unveil") == "darktable" and H.is_raw(src) and dt is not None)
    headroom = C.RAW_HEADROOM if H.is_raw(src) else 1.0
    if use_dt:
        hl = DT.HIGHLIGHT_MODES.get(settings.get("highlights"), 5)
        img, _ = dt.develop(src, hotpixel_map, raw_wb, exposure=DT_BASE_EV + float(params.get("exposure", 0))
                            - math.log2(headroom), highlights=hl)
        params["exposure"] = 0.0                       # Darktable applied it already
    else:
        img, _ = NR.load(src, hotpixel_map, raw_wb, headroom, params["gamut"] == "soft", params["mono_raw"],
                         NR.method_of(params), stop=stop)
    info = {}
    return render(img, params, settings.get("steps") or [], src, headroom, info=info), info


def save_legends(out, info):
    """A photo saved with an NDVI look gets its colour scale next to it as
    <name>_legend.png (values at the ends and middle). Returns the files written."""
    import ir_ndvi as NV
    out = Path(out)
    files = []
    for k, (scale, lo, hi) in enumerate(NV.legends_for(info.get("steps"), info.get("ctx"))):
        f = out.with_name(f"{out.stem}_legend{'' if k == 0 else k + 1}.png")
        img = NV.legend(scale, lo, hi, width=800, height=70)
        if write_picture(f, cv2.cvtColor((img * 255 + 0.5).astype("uint8"), cv2.COLOR_RGB2BGR)):
            files.append(f)
    return files


def render(base, params, action_steps, src, headroom=1.0, meta=None, dust=None, progress=None, extras=None,
           info=None):
    """A developed photo -> the finished full-size photo (float RGB), exactly as Develop:
    dust, flat field, lens, spots, straighten / tilt / crop, then the recipe with this
    photo's noise model and the masks placed on it. info: a dict that gets the recipe
    ("steps", "ctx") and, with HDR on, the gain map ("hdr", see ir_hdr)."""
    from . import dustmap as DM
    from . import lenses as LN
    meta = meta if meta is not None else LN.meta_for(src)
    if dust is None:
        dust = DM.spots_for(base, src) if params.get("auto_dust") else []
    ex = extras if extras is not None else LN.prepare_extras(params, meta, src)
    stages = {}
    work = C.prepare(base, params, dust, ex, stages)
    if HL.is_corrected(params):
        HL.corrected(src, meta, params, ex.get("flat_note"), base, stages.get("lens", base))
    unsure = []
    params = SM.ready_to_render(params, stages.get("lens", base), unsure)
    steps = C.build_steps(params, action_steps, headroom)
    h, w = work.shape[:2]
    s = min(1.0, 900 / max(w, h))
    analysis = C.to_float(cv2.resize(work, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA))
    ctx = C.measure(steps, analysis, w, C.mask_context(params, base.shape[1], base.shape[0], ex.get("focal35")))
    if params.get("nr_lum") or params.get("nr_color"):
        ctx["nlf"] = LN.noise_model(stages.get("lens", work), meta)   # measured before spots and crop, as Develop
    out = C.render_full(work, steps, ctx, progress=progress)
    if info is not None:
        info.update(params=params, steps=steps, ctx=ctx, unsure=unsure, hdr=HD.gain_map(work, out, params, headroom) if params.get("hdr") else None)
    return out


def develop_many(todo, hotpixel_map=None, dt=None, stop=None, progress=None, workers=1, quality=95, long_edge=0,
                 options=None, unsure=None):
    """Develop every (src, settings, out), `workers` at a time. progress(i, n, src,
    error_or_None) as each finishes. Returns (done, failed) where failed is
    [(src, error text)], both in the order given."""
    import threading
    from concurrent.futures import ThreadPoolExecutor
    n = len(todo)
    results = [None] * n
    count = [0]
    lock = threading.Lock()
    if dt is not None and workers > 1:
        dt.set_parallel(workers)

    def one(i):
        src, settings, out = todo[i]
        if stop is not None and stop.is_set():
            return
        err = None
        try:
            results[i] = (True, develop_one(src, settings, out, hotpixel_map, dt, stop, quality, long_edge, options, unsure))
        except Exception as e:                     # one bad photo doesn't stop the rest
            err = plain_reason(e, src)
            results[i] = (False, (src, err))
            core.alog(f"Batch develop: {src} failed: {err} [{e}]", "warning", exc=True)
        with lock:
            count[0] += 1
            k = count[0]
        if progress:
            progress(k, n, src, err)

    workers = max(1, min(int(workers), n or 1))
    if workers == 1:
        for i in range(n):
            one(i)
    else:
        with ThreadPoolExecutor(workers, thread_name_prefix="batch-develop") as ex:
            list(ex.map(one, range(n)))
    done = [r[1] for r in results if r and r[0]]
    failed = [r[1] for r in results if r and not r[0]]
    return done, failed
