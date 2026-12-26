"""How a RAW file's noise is reduced while it is developed: Standard, High quality, or with the
NIND model (ir_denoise.py), which is an optional download. No GUI here.

The model takes minutes for a photo, so what it made is kept in the data folder (ai_noise/, at
most KEEP_MB, the ones not used for longest go first) and used for the preview, saving, printing
and the slideshow alike."""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

import numpy as np

import ir_denoise as D

from . import core, models
from .core import C, H

METHODS = {"Standard": "standard", "High quality": "hq", "AI (NIND)": "nind"}
MODEL = "nind.onnx"
PACK = models.Pack("noise", "AI noise reduction", (
    models.File(MODEL, "https://github.com/darktable-org/darktable-ai/releases/download/release-5.8.0/denoise-nind.dtmodel",
                "5d615c5026a3c579455b9082f72b91e109adb54f4125b5b5cde45983bd6776b2", 59138823,
                inside="denoise-nind/model.onnx", download_size=55008210,
                download_sha256="c03fdab9297bcf5e50053f9a3e2460bb6b1de0cc2d776c1159ede49a3fe91426"),),
    licence="GPL-3.0", credit="NIND denoise by Benoit Brummer (UCLouvain), packaged by the darktable project",
    link="https://github.com/darktable-org/darktable-ai")
MISSING = ("AI noise reduction hasn't been downloaded on this computer. Get it in Settings > AI models, "
           "or choose High quality in Develop (Adjust > Detail)")
VERSION = 1                          # raised when the same photo would come out differently
KEEP_MB = 4000

Stopped = D.Stopped
_one = threading.Lock()              # one photo at a time: the model uses the whole processor and about 2 GB
_kept = {}                           # the last photo that couldn't be written to the disk: key -> (img, info)


def method_of(params):
    m = (params or {}).get("nr_method")
    return m if m in METHODS.values() else "standard"


def key_of(path, hotpixel_map, raw_wb, headroom, soft, mono):
    """What the finished photo depends on, as a file name; None if a file can't be read. The photo
    counts by what is in it, not by its name: renamed or moved, it needn't be done again."""
    try:
        size = Path(path).stat().st_size
        h = hashlib.sha1()
        with open(path, "rb") as f:
            for at in (0, size // 2, max(0, size - 65536)):
                f.seek(at)
                h.update(f.read(65536))
        ms = Path(hotpixel_map).stat().st_mtime if hotpixel_map else 0
    except OSError:
        return None
    what = [VERSION, size, h.hexdigest(), str(hotpixel_map or ""), ms, str(raw_wb), float(headroom), bool(soft), bool(mono)]
    return hashlib.sha1(json.dumps(what).encode()).hexdigest()


def folder():
    d = core.data_dir() / "ai_noise"
    d.mkdir(parents=True, exist_ok=True)
    return d


def is_done(key):
    return key is not None and (key in _kept or (folder() / f"{key}.npy").is_file())


def _finished(key, path):
    """The photo (img, info) the model made earlier, or None."""
    here = {"path": str(path), "name": Path(path).name}
    if key in _kept:
        img, info = _kept[key]
        return img.copy(), {**info, **here}
    f = folder() / f"{key}.npy"
    if key is None or not f.is_file():
        return None
    try:
        img = np.load(f, allow_pickle=False)
        info = json.loads(f.with_suffix(".json").read_text(encoding="utf-8"))
        os.utime(f)                                      # used now: it is among the last to go
        return img, {**info, **here}
    except (OSError, ValueError, EOFError) as e:
        core.alog(f"AI noise reduction: {f.name} can't be used: {e}", "warning")
        _delete(f)
        return None


def _delete(f):
    for x in (f, f.with_suffix(".json")):
        try:
            x.unlink(missing_ok=True)
        except OSError:
            pass


def _keep(key, img, info):
    _kept.clear()
    if key is None:
        return
    f = folder() / f"{key}.npy"
    part = f.with_suffix(".part")
    try:
        f.with_suffix(".json").write_text(json.dumps(info, default=float), encoding="utf-8")
        with open(part, "wb") as out:
            np.save(out, img, allow_pickle=False)
        part.replace(f)
        _prune(f)
    except OSError as e:
        core.alog(f"AI noise reduction: the photo can't be kept on the disk: {e}", "warning")
        part.unlink(missing_ok=True)
        _delete(f)
        _kept[key] = (img.copy(), dict(info))


def _prune(newest):
    files = sorted(folder().glob("*.npy"), key=lambda p: (p == newest, p.stat().st_mtime), reverse=True)
    total = 0
    for f in files:
        total += f.stat().st_size
        if total > KEEP_MB * 1e6 and f != newest:
            _delete(f)


def clean(path, hotpixel_map=None, raw_wb="as-shot", headroom=1.0, soft=False, mono=False, progress=None, stop=None):
    """(img, info) of a RAW file with the model's noise reduction, as C.load_photo gives them. Takes
    minutes unless it was done before: call it from a background thread. progress(0..1);
    stop: a threading.Event (then it raises Stopped)."""
    key = key_of(path, hotpixel_map, raw_wb, headroom, soft, mono)
    while not _one.acquire(timeout=0.2):
        if stop is not None and stop.is_set():
            raise Stopped("stopped")
    try:
        got = _finished(key, path)                        # also: made while this one was waiting
        if got is not None:
            return got
        if not PACK.ready():
            raise RuntimeError(MISSING if PACK.works_here else models.not_here() + " Or choose High quality in "
                               "Develop (Adjust > Detail)")
        t0 = time.time()
        img, info = C.load_photo(path, hotpixel_map, raw_wb=raw_wb, headroom=headroom, denoise=False,
                                 soft_gamut=soft, mono=mono)
        out = D.reduce_noise(img, lambda x: models.run(MODEL, {"input": x})[0], headroom,
                             bright=H.denoise_hq(img, 1.0, 1.0) if headroom != 1 else None, progress=progress, stop=stop)
        if info.get("mono"):                              # grey stays grey
            out = np.repeat((out.astype(np.float32).mean(2, keepdims=True) + 0.5).astype(np.uint16), 3, axis=2)
        info["nr"] = "nind"
        core.alog(f"AI noise reduction: {Path(path).name} in {time.time() - t0:.0f}s")
        _keep(key, out, info)
        return out, info
    finally:
        models.unload()                                   # it holds a lot of memory
        _one.release()


def load(path, hotpixel_map=None, raw_wb="as-shot", headroom=1.0, soft=False, mono=False, method="standard",
         wait=True, stop=None):
    """C.load_photo with the chosen noise reduction (for RAW files; others have none). info["nr"] says
    which was used. wait=False: with "nind", what the model made earlier, or else High quality."""
    raw = H.is_raw(Path(path))
    if raw and method == "nind":
        if wait:
            return clean(path, hotpixel_map, raw_wb, headroom, soft, mono, stop=stop)
        got = _finished(key_of(path, hotpixel_map, raw_wb, headroom, soft, mono), path)
        if got is not None:
            return got
        method = "hq"
    hq = {"denoise": "hq"} if raw and method == "hq" else {}
    img, info = C.load_photo(path, hotpixel_map, raw_wb=raw_wb, headroom=headroom, soft_gamut=soft, mono=mono, **hq)
    if raw:
        info["nr"] = "hq" if hq else "standard"
    return img, info
