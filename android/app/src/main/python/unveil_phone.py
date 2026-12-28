"""What the Android app asks of Unveil's engine: open a photo, colour it as Develop does, keep the edit,
save it. Nothing here is Android's own, so it runs and is tested on a computer too. One photo is open at
a time, and the app calls from one background thread. Answers are JSON, pictures are JPEG bytes."""
import copy
import hashlib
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
import ir_files  # noqa: E402
import ir_hotpixel_fix as H  # noqa: E402
from unveil import batch as B, core, export_opts as EO, library as LB  # noqa: E402
from unveil.recipe import SWAPS, look_params  # noqa: E402

PREVIEW, QUICK, THUMB, TILE = 1800, 900, 240, 2000     # long edges, in pixels
UNDO_STEPS = 100
CLEANING = {"Off": "", "Standard": "standard", "High quality": "hq"}
ALL_LOOKS = {p["name"]: p for p in C.BUILTIN_PRESETS}
ORIGINAL = C.BUILTIN_PRESETS[0]["name"]
RAW_WB = list(core.RAW_WB_CHOICES)

# The sliders, as in Develop (unveil/develop_adjust.py): name, setting, from, to, step, decimals, unit
SECTIONS = [
    ("White balance", [("Temperature", "temp", -200, 200, 1, 0, ""), ("Tint", "tint", -200, 200, 1, 0, "")]),
    ("Light", [("Exposure", "exposure", -3, 3, 0.05, 2, " EV"), ("Contrast", "contrast", -100, 100, 1, 0, ""),
               ("Brightness", "brightness", -100, 100, 1, 0, ""), ("Midtones", "gamma", 0.3, 3, 0.01, 2, ""),
               ("Black point", "black", 0, 120, 1, 0, ""), ("White point", "white", 135, 255, 1, 0, "")]),
    ("Colour", [("Hue", "hue", -180, 180, 1, 0, "°"), ("Saturation", "saturation", -100, 100, 1, 0, ""),
                ("Vibrance", "vibrance", -100, 100, 1, 0, ""), ("Lightness", "lightness", -100, 100, 1, 0, "")]),
    ("Foliage", [("Foliage hue", "foliage_hue", -180, 180, 1, 0, "°"),
                 ("Foliage saturation", "foliage_sat", -100, 100, 1, 0, ""),
                 ("Foliage lightness", "foliage_light", -100, 100, 1, 0, "")]),
]
RANGE_SLIDERS = [("hue", "Hue", -180, 180, "°"), ("sat", "Saturation", -100, 100, ""), ("light", "Lightness", -100, 100, "")]
SWITCHES = [("auto_levels", "Auto levels"), ("auto_color", "Neutral midtones"), ("mono", "Black and white")]


def _get(params, key):
    for k in key.split("."):
        params = params[k]
    return params


def _put(params, key, value):
    *way, last = key.split(".")
    for k in way:
        params = params[k]
    params[last] = value


def _controls(p):
    """Where the app's controls stand for these settings."""
    rows = [[float(x) for x in r] for r in p["mixer"]]
    keys = [r[1] for _, rs in SECTIONS for r in rs] + [f"ranges.{r}.{k[0]}" for r in C.RANGES for k in RANGE_SLIDERS]
    return dict(values={k: float(_get(p, k)) for k in keys + ["look_amount", "swap_amount"]},
                switches={k: bool(p[k]) for k, _ in SWITCHES},
                swap=next((n for n, m in SWAPS if [[float(x) for x in r] for r in m] == rows), ""))


def choices():
    """Everything the app lists: sliders, looks, filters, white balances..."""
    default = C.default_params()

    def slider(name, key, lo, hi, step, digits, unit):
        return dict(name=name, key=key, lo=lo, hi=hi, step=step, digits=digits, unit=unit,
                    default=float(_get(default, key)), signed=lo < 0)
    sections = [dict(name=n, sliders=[slider(*r) for r in rows]) for n, rows in SECTIONS]
    ranges = [dict(name=r, sliders=[slider(n, f"ranges.{r}.{k}", lo, hi, 1, 0, u) for k, n, lo, hi, u in RANGE_SLIDERS])
              for r in C.RANGES]
    return json.dumps(dict(
        sections=sections, ranges=ranges, amount=slider("Look strength", "look_amount", 0, 150, 1, 0, "%"),
        swap_amount=slider("Swap amount", "swap_amount", 0, 100, 1, 0, "%"),
        switches=[dict(key=k, name=n) for k, n in SWITCHES], swaps=[n for n, _ in SWAPS],
        cleaning=list(CLEANING), white_balances=RAW_WB, version=core.VERSION,
        filters=[dict(tag=t, name=v[0]) for t, v in LB.FILTERS.items()],
        looks=[dict(name=n, about=p.get("about", ""), filters=p.get("filters") or []) for n, p in ALL_LOOKS.items()]))


class _Watch:
    """The time a job takes and the most memory the app holds meanwhile (MB)."""

    def __enter__(self):
        self.most, self._done, self._t0 = _memory(), threading.Event(), time.perf_counter()
        self._thread = threading.Thread(target=self._look, daemon=True)
        self._thread.start()
        return self

    def _look(self):
        while not self._done.wait(0.02):
            self.most = max(self.most, _memory())

    def __exit__(self, *_):
        self._done.set()
        self._thread.join()
        self.most = max(self.most, _memory())
        self.seconds = time.perf_counter() - self._t0

    def result(self, **more):
        return dict(more, seconds=round(self.seconds, 3), memory=round(self.most))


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


def _jpeg(img, quality=90):
    ok, data = cv2.imencode(".jpg", cv2.cvtColor(C.to_u8(img) if img.dtype != "uint8" else img, cv2.COLOR_RGB2BGR),
                            [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("the picture can't be shown")
    return data.tobytes()


def _shrunk(img, long_edge):
    s = min(1.0, long_edge / max(img.shape[:2]))
    size = (max(1, round(img.shape[1] * s)), max(1, round(img.shape[0] * s)))
    return cv2.resize(img, size, interpolation=cv2.INTER_AREA) if s < 1 else img


class Phone:
    """The open photo, its edit and the edits of all photos before it (folder/edits/<photo>.json, by what
    is in the file: a photo is known again wherever it is, whatever its name)."""

    def __init__(self, folder, hotpixel_map=None):
        self.edits = Path(folder) / "edits"
        self.map = str(hotpixel_map) if hotpixel_map else None
        self.close()

    def close(self):
        self.path = self.base = self.small = self.quick = self.analysis = self.loaded = None
        self.edit, self.history, self.at, self.id = {}, [], 0, ""
        self._recipe, self._measured = None, {}

    # ---- opening
    def open(self, path, name=""):
        self.close()                   # two big photos at once would take twice the memory
        path = Path(path)
        self.id = hashlib.sha256(path.read_bytes()).hexdigest()[:32]
        saved = self._saved()
        self.is_raw = H.is_raw(path)
        self.edit = saved or self._new_edit()
        self.name = name or path.name
        with _Watch() as w:
            self._load(path)
        self.path = path
        self.history, self.at = [copy.deepcopy(self.edit)], 0
        return self._state(took=w.result(), edited=saved is not None)

    def _new_edit(self, tag=""):
        return {"look": ORIGINAL, "params": dict(C.default_params(), gamut=LB.gamut_for(tag)), "steps": [], "filter": tag,
                "raw_wb": LB.FILTERS[tag][1] or RAW_WB[0], "cleaning": "Standard"}

    def _saved(self):
        """The edit of this photo from an earlier time; None if there is none that can be used."""
        file = self.edits / f"{self.id}.json"
        try:
            d = ir_files.read_json(file)
            if not isinstance(d.get("params"), dict):
                return None
            new = self._new_edit(d.get("filter") if d.get("filter") in LB.FILTERS else "")
            d = {k: d.get(k, v) for k, v in new.items()}
            d["params"] = C.merge_params(d["params"])
            d["raw_wb"] = d["raw_wb"] if d["raw_wb"] in RAW_WB else RAW_WB[0]
            d["cleaning"] = d["cleaning"] if d["cleaning"] in CLEANING else "Standard"
            _controls(d["params"])                   # (fails if it is damaged)
            C.build_steps(d["params"], d["steps"])
            return d
        except Exception as e:                       # noqa: BLE001  (a damaged edit must not keep a photo from opening)
            core.alog(f"Android: the edit of {self.id} can't be used: {e}", "warning")
            return None

    def _wanted(self):
        e = self.edit
        return (e["raw_wb"], e["cleaning"], e["params"]["gamut"]) if self.is_raw else ()

    def _load(self, path):
        """Read the photo at full size with the edit's white balance and cleaning, unless it is already."""
        if self.loaded == self._wanted():
            return False
        # keep nothing of the last one while the next is worked out
        self.base = self.small = self.quick = self.analysis = self.loaded = self._recipe = None
        wb, cleaning, gamut = self._wanted() or (RAW_WB[0], "Off", "clip")
        how = CLEANING[cleaning]
        hr = C.RAW_HEADROOM if self.is_raw else 1.0
        self.base, info = C.load_photo(path, self.map, raw_wb=core.RAW_WB_CHOICES[wb], headroom=hr, soft_gamut=gamut == "soft",
                                       clean=bool(how), denoise="hq" if how == "hq" else True)
        self.headroom = hr
        self.small = _shrunk(self.base, PREVIEW)
        self.quick = _shrunk(self.small, QUICK)
        self.analysis = C.to_float(_shrunk(self.base, 900))     # as unveil/batch.py measures it: same result as when saving
        self.loaded = self._wanted()
        return True

    # ---- changing
    def _state(self, **more):
        e = self.edit
        h, w = self.base.shape[:2]
        return json.dumps(dict(
            more, **_controls(e["params"]), id=self.id, name=self.name, raw=self.is_raw, width=w, height=h, look=e["look"],
            filter=e["filter"], white_balance=e["raw_wb"], cleaning=e["cleaning"], changed=self._changed(),
            undo=self.at > 0, redo=self.at < len(self.history) - 1))

    def _changed(self):
        new = self._new_edit(self.edit["filter"])
        return any(self.edit[k] != new[k] for k in ("look", "steps", "cleaning", "raw_wb")) or \
            C.merge_params(self.edit["params"]) != C.merge_params(new["params"])

    def _done(self, load=True, **more):
        """A change is complete: follow the swap, load the photo again if it needs it, remember and store it."""
        C.follow_swap(self.edit["params"], self.edit["steps"])
        self._recipe = None
        with _Watch() as w:
            again = load and self._load(self.path)
        if self.edit != self.history[self.at]:
            self.history[self.at + 1:] = [copy.deepcopy(self.edit)]
            self.history = self.history[-UNDO_STEPS:]
            self.at = len(self.history) - 1
            self._store()
        return self._state(reloaded=again, took=w.result() if again else None, **more)

    def _store(self):
        ir_files.write_json(self.edits / f"{self.id}.json",
                            dict(self.edit, name=self.name, when=time.strftime("%Y-%m-%d %H:%M:%S"), version=core.VERSION))

    def slide(self, key, value, done=True):
        _put(self.edit["params"], key, float(value))
        self._recipe = None
        return self._done() if done else self._state()

    def switch(self, key, on):
        self.edit["params"][key] = bool(on)
        return self._done()

    def swap(self, name):
        p = self.edit["params"]
        p["mixer"], p["mono"] = [[float(x) for x in r] for r in dict(SWAPS)[name]], False
        return self._done()

    def use_look(self, name):
        e = self.edit
        e["look"] = name
        e["params"], e["steps"] = look_params(ALL_LOOKS[name], e["params"])
        ndvi = any(s.get("op") == "ndvi" for s in e["steps"])
        e["params"]["gamut"] = "clip" if ndvi else LB.gamut_for(e["filter"])       # NDVI is measured from the plain colours
        return self._done()

    def use_filter(self, tag):
        """The lens filter the photo was taken with: its white balance, and which looks come first."""
        self.edit["filter"] = tag
        self.edit["raw_wb"] = LB.FILTERS[tag][1] or RAW_WB[0]
        self.edit["params"]["gamut"] = LB.gamut_for(tag)
        return self._done()

    def use_white_balance(self, name):
        self.edit["raw_wb"] = name
        self.edit["params"].update(wb=[1.0, 1.0, 1.0], temp=0, tint=0)      # a neutral picked before would come on top
        return self._done()

    def clean(self, how):
        self.edit["cleaning"] = how
        return self._done()

    def pick_neutral(self, x, y):
        """Make the place at x, y (0 to 1) neutral grey."""
        h, w = self.base.shape[:2]
        ix, iy, r = int(min(max(x, 0), 1) * (w - 1)), int(min(max(y, 0), 1) * (h - 1)), max(3, w // 400)
        part = C.to_float(self.base[max(0, iy - r):iy + r + 1, max(0, ix - r):ix + r + 1])
        gains = C.pick_neutral(part, part.shape[1] // 2, part.shape[0] // 2, r)
        self.edit["params"].update(wb=[float(g) for g in gains], temp=0, tint=0)
        return self._done()

    def reset(self):
        """The photo as it was first opened; undo brings the edit back."""
        self.edit = self._new_edit(self.edit["filter"])
        return self._done()

    def step(self, by):
        """Undo (-1) or redo (1)."""
        at = self.at + by
        if 0 <= at < len(self.history):
            self.at = at
            self.edit = copy.deepcopy(self.history[at])
            self._store()
        return self._done()

    # ---- showing
    def _steps(self, quick=False):
        """The recipe and what it measures on the photo, worked out once per change. quick: measured on a
        smaller copy, while a slider moves."""
        if self._recipe is None:
            self._recipe = C.build_steps(self.edit["params"], self.edit["steps"], self.headroom), {}
        steps, measured = self._recipe
        if quick not in measured:
            h, w = self.base.shape[:2]
            part = json.dumps([C.measured_part(steps), self.loaded], default=str)
            if self._measured.get(quick, ("", None))[0] != part:
                img = _shrunk(self.analysis, 400) if quick else self.analysis
                self._measured[quick] = part, C.measure(steps, img, w, C.mask_context(self.edit["params"], w, h, None))
            measured[quick] = self._measured[quick][1]
        return steps, measured[quick]

    def preview(self, quick=False):
        steps, ctx = self._steps(quick)
        img = self.quick if quick else self.small
        ctx = dict(ctx, scale=img.shape[1] / self.base.shape[1], origin=(0, 0))
        return _jpeg(C.run_steps_banded(C.to_float(img), steps, ctx), 85 if quick else 92)

    def original(self):
        """The photo before any colouring (only its exposure is right)."""
        steps = C.build_steps(dict(C.default_params(), gamut=self.edit["params"]["gamut"]), [], self.headroom)
        ctx = C.measure(steps, self.analysis, self.base.shape[1])
        return _jpeg(C.run_steps_banded(C.to_float(self.small), steps, dict(ctx, scale=self.small.shape[1] / self.base.shape[1],
                                                                            origin=(0, 0))))

    def area(self, x0, y0, x1, y1, pixels):
        """The part between x0, y0 and x1, y1 (0 to 1) sharp enough for a screen `pixels` wide:
        ([x0, y0, x1, y1] really shown, its JPEG)."""
        h, w = self.base.shape[:2]
        steps, ctx = self._steps()
        n = max(1, int((x1 - x0) * w / max(pixels, 1)))            # blocks of n x n of the photo's pixels
        while max((x1 - x0) * w, (y1 - y0) * h) / n > TILE:
            n += 1
        sw, sh = w // n, h // n
        a, b = max(0, int(x0 * sw)), max(0, int(y0 * sh))
        c, d = min(sw, max(a + 1, int(x1 * sw + 1))), min(sh, max(b + 1, int(y1 * sh + 1)))
        m = min(300, C.step_margin(steps, w, 1 / n)) + 2
        l, t, r, u = max(0, a - m), max(0, b - m), min(sw, c + m), min(sh, d + m)
        part = self.base[t * n:u * n, l * n:r * n]
        if n > 1:
            part = cv2.resize(part, (r - l, u - t), interpolation=cv2.INTER_AREA)
        out = C.run_steps_banded(C.to_float(part), steps, dict(ctx, scale=1 / n, full_width=w, full_height=h, origin=(l, t)))
        return json.dumps([a * n / w, b * n / h, c * n / w, d * n / h]), _jpeg(out[b - t:d - t, a - l:c - l], 92)

    def look_picture(self, name):
        """A small picture of the photo in this look."""
        params, steps = look_params(ALL_LOOKS[name], self.edit["params"])
        small = _shrunk(self.analysis, THUMB)
        steps = C.build_steps(params, steps, self.headroom)
        ctx = C.measure(steps, small, self.base.shape[1])
        return _jpeg(C.run_steps(small.copy(), steps, dict(ctx, scale=small.shape[1] / self.base.shape[1],
                                                           full_width=self.base.shape[1], origin=(0, 0))), 80)

    def thumbnail(self):
        """The photo as it is now, for the list of recent photos."""
        return _jpeg(_shrunk(cv2.imdecode(_np(self.preview(True)), cv2.IMREAD_COLOR)[..., ::-1].copy(), 480), 85)

    # ---- saving
    def save(self, out, long_edge=0, quality=95, place=True):
        """The whole photo as a JPEG, by the same work as Save on the PC. place: keep where it was taken."""
        with _Watch() as w:
            done = B.render(self.base, self.edit["params"], self.edit["steps"], self.path, self.headroom)
            done = B.resize_long(done, int(long_edge))
            EO.save_photo(Path(out), done, self.path, dict(EO.DEFAULTS, meta="all" if place else "camera"), int(quality))
        return json.dumps(w.result(bytes=os.path.getsize(out), width=done.shape[1], height=done.shape[0]))


def _np(data):
    import numpy as np
    return np.frombuffer(data, np.uint8)
