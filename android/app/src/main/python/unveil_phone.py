"""What the Android app asks of Unveil's engine: open a photo, show it with a look, save it. Nothing
here is Android's own, so it runs and is tested on a computer too (android/tests). One photo is open
at a time, and the app calls from one background thread."""
import copy
import json
import os
import pkgutil
import sys
import threading
import time
from pathlib import Path


def _unpack_opencv():
    """Chaquopy unpacks a library from the app when Python imports it, but the Flet project's OpenCV
    loads its own by path, before that: unpack it first. Nothing to do on a computer."""
    for finder in map(pkgutil.get_importer, sys.path):
        if hasattr(finder, "extract_if_changed") and finder.isdir("cv2"):
            for name in finder.listdir("cv2"):
                if name.endswith(".so"):
                    finder.extract_if_changed(f"cv2/{name}")


_unpack_opencv()
import cv2  # noqa: E402
import unveil  # noqa: E402,F401  (finds the engine)
import ir_color as C  # noqa: E402
from unveil import batch as B, core, export_opts as EO  # noqa: E402

PREVIEW = 2000                         # long edge of the picture on the screen, in pixels
_open = {}                             # path, img, small, headroom, info


class _Watch:
    """The time a job takes and the most memory the app holds meanwhile (MB)."""

    def __enter__(self):
        self.most, self._done, self._t0 = _memory(), threading.Event(), time.perf_counter()
        self._thread = threading.Thread(target=self._look, daemon=True)
        self._thread.start()
        return self

    def _look(self):
        while not self._done.wait(0.01):
            self.most = max(self.most, _memory())

    def __exit__(self, *_):
        self._done.set()
        self._thread.join()
        self.most = max(self.most, _memory())
        self.seconds = time.perf_counter() - self._t0

    def result(self, **more):
        return json.dumps(dict(more, seconds=round(self.seconds, 3), memory=round(self.most)))


def _memory():
    """What Android counts: memory of the app's own, also when it was moved to compressed memory."""
    if not os.path.exists("/proc/self/status"):
        return 0                       # the self-test on Windows
    kb = 0
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith(("RssAnon:", "VmSwap:")):
                kb += int(line.split()[1])
    return kb / 1000


def looks():
    return json.dumps([p["name"] for p in C.BUILTIN_PRESETS])


def white_balances():
    return json.dumps(list(core.RAW_WB_CHOICES))


def open_photo(path, clean=True, white_balance="As shot (camera)", hotpixel_map=None):
    """Load a photo at full size. clean: hot pixels, noise spikes and noise reduction, as on the PC."""
    _open.clear()                      # two big photos at once would take twice the memory
    with _Watch() as w:
        raw = C.RAW_HEADROOM
        img, info = C.load_photo(path, hotpixel_map or None, raw_wb=core.RAW_WB_CHOICES[white_balance], headroom=raw,
                                 clean=clean)
        s = min(1.0, PREVIEW / max(img.shape[:2]))
        small = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else img
    _open.update(path=path, img=img, small=small, headroom=raw if info["kind"] == "raw" else 1.0, info=info)
    return w.result(width=img.shape[1], height=img.shape[0], raw=info["kind"] == "raw", repaired=info.get("repaired", 0))


def recipe(look, exposure=0.0, swap=False):
    """(params, steps) of a built-in look, as Develop applies it to a photo without edits of its own."""
    p = next(p for p in C.BUILTIN_PRESETS if p["name"] == look)
    steps = [dict(s, supported=s.get("supported", True), enabled=s.get("enabled", True))
             for s in copy.deepcopy(p.get("steps") or [])]
    params, steps, _ = C.lift_to_params(steps, copy.deepcopy(p.get("params") or {}))
    params = C.merge_params(params)
    params["exposure"] = float(params["exposure"]) + float(exposure)
    if swap:
        steps = steps + [dict(copy.deepcopy(C.SWAP_STEP), supported=True, enabled=True)]
    return params, steps


def _shown(look, exposure, swap):
    params, steps = recipe(look, exposure, swap)
    h, w = _open["img"].shape[:2]
    small = _open["small"]
    steps = C.build_steps(params, steps, _open["headroom"])
    s = min(1.0, 900 / max(small.shape[:2]))
    analysis = C.to_float(cv2.resize(small, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else small)
    ctx = C.measure(steps, analysis, w, C.mask_context(params, w, h, None))
    ctx = dict(ctx, scale=small.shape[1] / w, origin=(0, 0))
    return C.to_u8(C.run_steps_banded(C.to_float(small), steps, ctx))


def preview(look, exposure=0.0, swap=False):
    """(a JPEG for the screen, what it took)."""
    with _Watch() as w:
        ok, data = cv2.imencode(".jpg", cv2.cvtColor(_shown(look, exposure, swap), cv2.COLOR_RGB2BGR),
                                [cv2.IMWRITE_JPEG_QUALITY, 92])
    return data.tobytes(), w.result()


def save(out, look, exposure=0.0, swap=False):
    """The open photo at full size with a look, as a JPEG: the same work as the PC's Save."""
    with _Watch() as w:
        params, steps = recipe(look, exposure, swap)
        done = B.render(_open["img"], params, steps, _open["path"], _open["headroom"])
        EO.save_photo(Path(out), done, _open["path"], dict(EO.DEFAULTS, meta="camera"))
    return w.result(bytes=os.path.getsize(out))
