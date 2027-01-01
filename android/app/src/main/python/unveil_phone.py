"""What the Android app asks of Unveil's engine: open a photo, colour it as Develop does, keep the edit,
save it. Nothing here is Android's own, so it runs and is tested on a computer too. One photo is open at
a time, and the app calls from one background thread. Answers are JSON, pictures are JPEG bytes."""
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
import ir_faces  # noqa: E402
import ir_files  # noqa: E402
import ir_grade as G  # noqa: E402
import ir_hotpixel_fix as H  # noqa: E402
import ir_redeye  # noqa: E402
import ir_retouch as R  # noqa: E402
import ir_smart  # noqa: E402
import ir_tone as T  # noqa: E402
import numpy as np  # noqa: E402
from unveil import batch as B, core, edit_file as EF, export_opts as EO, lenses as LN, library as LB, models, on_photo as OP, smart_masks as SM  # noqa: E402
from unveil.recipe import ASPECTS, CAMERA, CURVE_NAMES, GRADE_ZONES, SWAPS, look_params  # noqa: E402

PREVIEW, QUICK, THUMB, TILE = 1800, 900, 240, 2000     # long edges, in pixels
UNDO_STEPS = 100
RED = [[[1.0, 0.1, 0.1]]]                    # over the photo, where a mask works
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
    ("Grading", [("Overlap", "grade_blend", 0, 100, 1, 0, ""), ("Balance", "grade_balance", -100, 100, 1, 0, "")]),
    ("Glow", [("IR film glow", "glow", 0, 100, 1, 0, "%"), ("Glow size", "glow_radius", 0.1, 3, 0.1, 1, "%"),
              ("Halation", "halation", 0, 100, 1, 0, "%"), ("Halation size", "halation_radius", 0.3, 3, 0.1, 1, "")]),
    ("Grain", [("Grain", "grain", 0, 100, 1, 0, "%"), ("Grain size", "grain_size", 0.5, 4, 0.1, 1, ""),
               ("Grain colour", "grain_color", 0, 100, 1, 0, "%")]),
    ("Vignette", [("Vignette", "vignette", -100, 100, 1, 0, ""), ("Vignette size", "vignette_size", 0, 100, 1, 0, ""),
                  ("Vignette softness", "vignette_feather", 0, 100, 1, 0, "")]),
    ("Toning", [("Shadows blue/yellow", "shadow_tone", -100, 100, 1, 0, ""),
                ("Highlights blue/yellow", "highlight_tone", -100, 100, 1, 0, "")]),
    ("Detail", [("Clarity", "clarity", -100, 100, 1, 0, ""), ("Texture", "texture", -100, 100, 1, 0, ""),
                ("Dehaze", "dehaze", -100, 100, 1, 0, ""), ("Sharpen", "sharpen", 0, 150, 1, 0, ""),
                ("Sharpen radius", "sharpen_radius", 0.5, 3, 0.1, 1, " px"),
                ("Sharpen edges only", "sharpen_mask", 0, 100, 1, 0, "")]),
    ("Noise", [("Noise: brightness", "nr_lum", 0, 100, 1, 0, ""), ("Noise: colour", "nr_color", 0, 100, 1, 0, ""),
               ("Defringe", "defringe", 0, 100, 1, 0, ""), ("Fringe width", "defringe_radius", 1, 10, 0.5, 1, " px")]),
    ("Frame", [("Straighten", "angle", -45, 45, 0.05, 2, "°"), ("Vertical tilt", "persp_v", -30, 30, 0.1, 1, "°"),
               ("Horizontal tilt", "persp_h", -30, 30, 0.1, 1, "°")]),
]
FRAME = ("angle", "persp_v", "persp_h")
GRADE_SLIDERS = [(0, "Hue", 0, 360, "°"), (1, "Strength", 0, 100, ""), (2, "Brightness", -100, 100, "")]
RANGE_SLIDERS = [("hue", "Hue", -180, 180, "°"), ("sat", "Saturation", -100, 100, ""), ("light", "Lightness", -100, 100, "")]
# the sliders of one mask; a range of brightness or colour has its own scale (see _mask)
MASK_SLIDERS = [(n, k, lo, hi, 0.05 if k == "exposure" else 1, 2 if k == "exposure" else 0,
                 " EV" if k == "exposure" else "°" if k == "hue" else "") for n, k, lo, hi, *_ in OP.ADJ_SLIDERS]
MASK_OWN = [("Strength", "opacity", 0, 100, 1, 0, "%", 100), ("Mask blur", "mask_blur", 0, 50, 1, 0, " px", 0)]
MASK_RANGE = [("From", "range.lo", 0, 100, 1, 0, "%", 0), ("To", "range.hi", 0, 100, 1, 0, "%", 100),
              ("Range softness", "range.feather", 0, 50, 1, 0, "%", 10)]
# what a finger paints with, kept by the app itself; sizes are the radius in % of the photo's width
TOOLS = [("Spot size", "spot", 0.05, 5, 0.05, 2, "%", 0.5), ("Brush size", "fill", 0.1, 20, 0.1, 1, "%", 1.5),
         ("Brush size", "brush", 0.2, 25, 0.1, 1, "%", 5), ("Brush softness", "soft", 0, 100, 1, 0, "%", 50),
         ("Brush strength", "flow", 5, 100, 1, 0, "%", 100)]
SHAPES = {"brush": "Brush", "gradient": "Gradient", "ellipse": "Ellipse", "range": "Range"}
LEAST = 0.002                                # a smaller share of the photo than this isn't a find
SHOWN = ("spots", "spots_ref", "angle", "crop", "persp_v", "persp_h") + CAMERA      # what comes before the colours
SWITCHES = [("auto_levels", "Auto levels"), ("auto_color", "Neutral midtones"), ("mono", "Black and white")]


def _get(params, key):
    for k in key.split("."):
        params = params[int(k) if isinstance(params, list) else k]
    return params


def _put(params, key, value):
    *way, last = key.split(".")
    for k in way:
        params = params[k]
    params[int(last) if isinstance(params, list) else last] = value


def _controls(p):
    """Where the app's controls stand for these settings."""
    rows = [[float(x) for x in r] for r in p["mixer"]]
    keys = [r[1] for _, rs in SECTIONS for r in rs] + [f"ranges.{r}.{k[0]}" for r in C.RANGES for k in RANGE_SLIDERS]
    keys += [f"grade.{z}.{k[0]}" for z in GRADE_ZONES for k in GRADE_SLIDERS]
    return dict(values={k: float(_get(p, k)) for k in keys + ["look_amount", "swap_amount"]},
                switches={k: bool(p[k]) for k, _ in SWITCHES},
                curves={c: [[float(x), float(y)] for x, y in G.curve_points(p["curves"].get(c))] for c in CURVE_NAMES},
                aspect=p["aspect"] if p["aspect"] in ASPECTS else "Original",
                swap=next((n for n, m in SWAPS if [[float(x) for x in r] for r in m] == rows), ""))


def choices():
    """Everything the app lists: sliders, looks, filters, white balances..."""
    default = C.default_params()

    def slider(name, key, lo, hi, step, digits, unit, at=None):
        return dict(name=name, key=key, lo=lo, hi=hi, step=step, digits=digits, unit=unit,
                    default=float(_get(default, key) if at is None else at), signed=lo < 0)
    sections = [dict(name=n, sliders=[slider(*r) for r in rows]) for n, rows in SECTIONS]
    ranges = [dict(name=r, sliders=[slider(n, f"ranges.{r}.{k}", lo, hi, 1, 0, u) for k, n, lo, hi, u in RANGE_SLIDERS])
              for r in C.RANGES]
    zones = [dict(name=name, sliders=[slider(n, f"grade.{z}.{k}", lo, hi, 1, 0, u) for k, n, lo, hi, u in GRADE_SLIDERS])
             for z, name in GRADE_ZONES.items()]
    return json.dumps(dict(
        sections=sections, ranges=ranges, zones=zones, spot_kinds=[dict(tag=k, name=n) for n, k in OP.SPOT_KINDS.items()],
        smart=[dict(tag=k, name=n) for k, n in SM.NAMES.items() if k in SM.ONE], tools=[slider(*t) for t in TOOLS], mask_sliders=[slider(*m, 0) for m in MASK_SLIDERS],
        mask_own=[slider(*m) for m in MASK_OWN], mask_range=[slider(*m) for m in MASK_RANGE],
        channels=[dict(tag=k, name=n) for n, k in OP.RANGE_CHANNELS.items()], aspects=list(ASPECTS),
        curves=[dict(tag=c, name=n) for c, n in CURVE_NAMES.items()], amount=slider("Look strength", "look_amount", 0, 150, 1, 0, "%"),
        swap_amount=slider("Swap amount", "swap_amount", 0, 100, 1, 0, "%"),
        switches=[dict(key=k, name=n) for k, n in SWITCHES], swaps=[n for n, _ in SWAPS],
        cleaning=list(CLEANING), white_balances=RAW_WB, version=core.VERSION,
        filters=[dict(tag=t, name=v[0]) for t, v in LB.FILTERS.items()],
        looks=[dict(name=n, about=p.get("about", ""), filters=p.get("filters") or []) for n, p in ALL_LOOKS.items()]))


def models_in(folder):
    """Where the app puts the models that come with it."""
    ir_faces.FOLDERS.append(Path(folder))
    models.SHIPPED, ir_smart.FOLDER = Path(folder), str(folder)


def run_models_with(java):
    """The app's own ONNX Runtime (Models in UnveilApp.kt) runs the AI models."""
    models.RUNNER = lambda path: _JavaModel(java.load(str(path)))


class _JavaModel:
    def __init__(self, java):
        self.java = java

    def run(self, _outputs, inputs):
        for name, a in inputs.items():
            a = np.ascontiguousarray(a)
            self.java.feed(name, a.dtype.name, ",".join(map(str, a.shape)), a.tobytes())
        return [np.frombuffer(bytes(self.java.data(k)), self.java.type(k)).reshape([int(n) for n in self.java.shape(k).split(",") if n])
                for k in range(self.java.run())]


class _Stop:
    """What models.py looks at while it downloads: the listener's Cancel."""
    def __init__(self, listener):
        self.listener = listener

    def is_set(self):
        return self.listener is not None and bool(self.listener.stop())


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
        self._listener, self._told = None, 0.0
        self.close()

    def close(self):
        self.path = self.base = self.whole = self.loaded = self.meta = self.noise = self.healed = None
        self._finder = None                                    # (what the photo was developed with, SM.Finder)
        models.unload()
        self._healed_as, self.mask_shown = "", None
        self.framing = False                                   # the whole photo is on the screen, to crop it
        self._unframe()
        self.edit, self.history, self.at, self.id = {}, [], 0, ""
        self._recipe, self._measured = None, {}
        LB.filter_wb()                                         # the user's own white balances that came with edits

    # ---- how far a job is
    def report_to(self, listener):
        """Opening, reading again and saving call listener.at(0..1) as they go on."""
        self._listener = listener

    def _reached(self, x):
        if self._listener is not None and (x >= self._told + 0.005 or x == 0):
            self._told = x
            self._listener.at(float(x))

    def _between(self, lo, hi):
        """progress(0..1) of one part of a job."""
        return lambda x: self._reached(lo + (hi - lo) * x)

    def _unframe(self):
        """Forget the photo as straightened and cropped, and what was measured on it."""
        self.work = self.small = self.quick = self.analysis = self._framed = self._recipe = None

    # ---- opening
    def open(self, path, name=""):
        self.close()                   # two big photos at once would take twice the memory
        self._reached(0)
        path = Path(path)
        self.id, self.size = EF.photo_id(path), path.stat().st_size
        saved, before = self._saved()
        self.is_raw = H.is_raw(path)
        self.edit = saved or self._new_edit()
        self.name = name or path.name
        with _Watch() as w:
            self.meta = LN.meta_for(path)
            self._load(path)
            try:
                self._frame()
                self._state()
            except Exception as e:                   # noqa: BLE001  (spots or masks that can't be used)
                if saved is None:
                    raise
                core.alog(f"Android: the edit of {self.id} can't be used: {e}", "warning")
                saved, self.edit = None, self._new_edit()
                self._load(path)
                self._frame()
            self._find_waiting()
        self.path = path
        self.history = [copy.deepcopy(e) for e in (before, self.edit) if e is not None]
        self.at = len(self.history) - 1
        return self._state(took=w.result(), edited=saved is not None)

    def _new_edit(self, tag=""):
        return {"look": ORIGINAL, "params": dict(C.default_params(), gamut=LB.gamut_for(tag)), "steps": [], "filter": tag,
                "raw_wb": LB.FILTERS[tag][1] or RAW_WB[0], "cleaning": "Standard"}

    def _saved(self):
        """(the edit of this photo from an earlier time, the one it had before an edit file replaced that);
        None for what isn't there or can't be used."""
        d = ir_files.read_json(self._file(self.id))
        return self._usable(d), self._usable(d.get("before") or {})

    def _usable(self, d):
        """A stored edit as this version of the app works with it, or None."""
        try:
            if not isinstance(d.get("params"), dict):
                return None
            d = EF.incoming(EF.outgoing(d), EF.PHONE)          # what an older app had no use for is perhaps used now
            new = self._new_edit(d.get("filter") if d.get("filter") in LB.FILTERS else "")
            d = {**{k: d.get(k, v) for k, v in new.items()}, **({"kept": d["kept"]} if d.get("kept") else {})}
            d["raw_wb"] = d["raw_wb"] if d["raw_wb"] in core.RAW_WB_CHOICES else RAW_WB[0]
            d["cleaning"] = d["cleaning"] if d["cleaning"] in CLEANING else "Standard"
            _controls(d["params"])                   # (fails if it is damaged)
            C.build_steps(d["params"], d["steps"])
            return d
        except Exception as e:                       # noqa: BLE001  (a damaged edit must not keep a photo from opening)
            core.alog(f"Android: the edit of {self.id} can't be used: {e}", "warning")
            return None

    def _find_waiting(self):
        """An edit from the PC can have a sky or subject that nobody has looked for yet: find it, if its model is here."""
        found = False
        for s in SM.waiting(self.edit["params"]):
            need = SM.NEEDS.get(s.get("kind"))
            if need and SM.PACK.works_here and not SM.PACK.missing_bytes(need):
                try:
                    s.update(self._find(s["kind"], box=s.get("box"), points=s.get("points") or [])[0], invert=bool(s.get("invert")))
                    found = True
                except Exception as e:               # noqa: BLE001  (the mask says that it is lost)
                    core.alog(f"Android: a mask can't be found: {e}", "warning")
        if found:
            self._recipe = None

    def _wanted(self):
        e = self.edit
        return (e["raw_wb"], e["cleaning"], e["params"]["gamut"]) if self.is_raw else ()

    def _load(self, path):
        """Read the photo at full size with the edit's white balance and cleaning, unless it is already."""
        if self.loaded == self._wanted():
            return False
        self._reached(0)
        # keep nothing of the last one while the next is worked out
        self.base = self.whole = self.loaded = self.noise = self.healed = self._finder = None
        self._healed_as = ""
        self._unframe()
        wb, cleaning, gamut = self._wanted() or (RAW_WB[0], "Off", "clip")
        how = CLEANING[cleaning]
        hr = C.RAW_HEADROOM if self.is_raw else 1.0
        self.base, info = C.load_photo(path, self.map, raw_wb=core.RAW_WB_CHOICES[wb], headroom=hr, soft_gamut=gamut == "soft",
                                       clean=bool(how), denoise="hq" if how == "hq" else True, progress=self._between(0.03, 0.9))
        self.headroom = hr
        self.loaded = self._wanted()
        return True

    # ---- the frame: straightened, tilted and cropped
    def _geometry(self):
        """(angle, crop, tilt) as they are used on this photo."""
        p, (h, w) = self.edit["params"], self.base.shape[:2]
        if p.get("spots_ref") and R.place(0, 0, p["spots_ref"], w, h) is None:
            return 0.0, None, None                             # made on a photo of another shape
        return float(p["angle"] or 0), p["crop"], C.persp_of(p, LN.focal35(self.meta))

    def _view(self):
        """What the pictures on the screen show; a new one when anything before the colours changes."""
        p = self.edit["params"]
        return json.dumps([self.framing, self.loaded, [p[k] for k in SHOWN]], default=str)

    def _frame(self):
        """The photo as straightened and cropped, unless it is already. While the crop is being chosen
        only small copies of it, which takes no time."""
        view = self._view()
        if self._framed == view:
            return
        self._unframe()
        p = self.edit["params"]
        spots = json.dumps([self.loaded, p["spots"], p["spots_ref"], [p[k] for k in CAMERA]], default=str)
        if self._healed_as != spots:                           # they are done before the photo is turned and cropped
            self.healed = self.whole = None
            self.healed = C.prepare(self.base, dict(p, angle=0.0, crop=None, persp_v=0.0, persp_h=0.0), (),
                                    LN.prepare_extras(p, self.meta))
            self.whole = _shrunk(self.healed, PREVIEW)
            self._healed_as = spots
        if self.framing:
            angle, crop, tilt = self._geometry()
            self.small = R.apply_geometry(self.whole, angle, [0, 0, 1, 1], tilt)
            self.analysis = C.to_float(_shrunk(R.apply_geometry(self.whole, angle, crop, tilt), 900))
        else:
            self.work = R.apply_geometry(self.healed, *self._geometry())
            self.small = _shrunk(self.work, PREVIEW)
            self.analysis = C.to_float(_shrunk(self.work, 900))    # as unveil/batch.py measures it: same result as when saving
        self.quick = _shrunk(self.small, QUICK)
        self._framed = view

    def _size(self):
        """Width and height of the finished photo."""
        h, w = self.base.shape[:2]
        angle, crop, tilt = self._geometry()
        return (w, h) if R.is_identity(w, h, angle, crop, tilt) else R.geometry(w, h, angle, crop, tilt)[1:]

    def _crop(self):
        """The crop on the whole (turned) photo, also when none was chosen."""
        h, w = self.base.shape[:2]
        angle, crop, tilt = self._geometry()
        if crop:
            return [float(v) for v in crop]
        return R.auto_crop(w, h, angle, persp=tilt) if abs(angle) > 1e-3 or tilt else [0.0, 0.0, 1.0, 1.0]

    def _set_crop(self, crop):
        """Keep this crop, made smaller where it would show empty corners."""
        h, w = self.base.shape[:2]
        p = self.edit["params"]
        angle, _, tilt = self._geometry()
        crop = R.fit_crop(w, h, angle, crop, tilt)
        whole = [round(v, 5) for v in crop] == [0, 0, 1, 1] and abs(angle) < 1e-3 and not tilt
        p["crop"] = None if whole else [round(float(v), 6) for v in crop]

    def _own_frame(self):
        """This photo's shape goes with its crop: on a photo of another shape it isn't used."""
        h, w = self.base.shape[:2]
        p = self.edit["params"]
        if not p["spots_ref"] or R.place(0, 0, p["spots_ref"], w, h) is None:
            p.update(spots=[], skin_area=[], spots_ref=[w, h])

    def frame(self, on):
        """Show the whole photo to choose its crop, or the result again."""
        self.framing = bool(on)
        return self._done()

    def crop(self, x0, y0, x1, y1):
        self._own_frame()
        self._set_crop([x0, y0, x1, y1])
        return self._done()

    def _ratio(self):
        a = ASPECTS.get(self.edit["params"]["aspect"], "orig")
        return self.base.shape[1] / self.base.shape[0] if a == "orig" else a

    def aspect(self, name):
        """The shape of the crop: the largest one that fits."""
        self._own_frame()
        self.edit["params"]["aspect"] = name
        h, w = self.base.shape[:2]
        angle, _, tilt = self._geometry()
        if self._ratio():
            self._set_crop(R.auto_crop(w, h, angle, self._ratio(), tilt))
        return self._done()

    def _turn(self, **to):
        """Turn or tilt; a crop gets smaller where it must. Sliding back gives it back: it starts from the last step."""
        self._own_frame()
        p = self.edit["params"]
        p.update(to)
        crop = self.history[self.at]["params"]["crop"]
        p["crop"] = crop
        if crop:
            self._set_crop(crop)

    def level(self, how):
        """Straighten by the photo's long lines. how: "level", "upright", or "none" to put it all back."""
        self._own_frame()
        said = ""
        if how == "none":
            self.edit["params"].update(angle=0.0, crop=None, aspect="Original", persp_v=0.0, persp_h=0.0)
        elif how == "level":
            angle = R.auto_straighten(self.whole)
            if angle is None:
                said = "Couldn't find a clear horizon or upright lines to level by"
            else:
                self._turn(angle=float(angle))
                said = f"Turned {angle:+.2f}°"
        else:
            found = R.auto_perspective(self.whole, "vertical", LN.focal35(self.meta))
            if not found:
                said = "Couldn't find enough straight lines to go by"
            else:
                angle, tilt, _ = found
                self.edit["params"].update(angle=float(angle), persp_v=float(tilt), persp_h=0.0, crop=None)
                said = f"Tilted {tilt:+.1f}°, turned {angle:+.2f}°"
        return self._done(said=said)

    # ---- changing
    def _state(self, **more):
        e = self.edit
        h, w = self.base.shape[:2]
        width, height = self._size()
        return json.dumps(dict(
            more, **_controls(e["params"]), id=self.id, name=self.name, raw=self.is_raw, width=width, height=height,
            whole=[w, h], framing=self.framing, crop=self._crop(), ratio=self._ratio() or 0, view=self._view(), look=e["look"],
            spots=self._spots(), masks=self._masks(),
            filter=e["filter"], white_balance=e["raw_wb"], cleaning=e["cleaning"], changed=self._changed(),
            undo=self.at > 0, redo=self.at < len(self.history) - 1))

    # ---- retouching and masks; places are in pixels of the finished photo
    def _places(self):
        """Where spots and masks are on the finished photo."""
        h, w = self.base.shape[:2]
        p = self.edit["params"]
        angle, crop, tilt = self._geometry()
        turned = None if R.is_identity(w, h, angle, crop, tilt) else R.geometry(w, h, angle, crop, tilt)[0]
        return OP.Places(w, h, p["spots_ref"], turned)

    def _spots(self):
        spots = self.edit["params"]["spots"]
        return [dict(x=x, y=y, r=r, kind=kind, **({} if sx is None else dict(sx=sx, sy=sy)))
                for x, y, r, sx, sy, kind in self._places().spots_view(spots)] if spots else []

    def _spot_size(self, places, percent):
        return round(float(percent) / 100 * places.w / places.k, 2)

    def add_spot(self, kind, x, y, percent):
        """percent: the radius, in % of the photo's width."""
        self._own_frame()
        places, spots, said = self._places(), self.edit["params"]["spots"], ""
        bx, by = places.to_base(x, y)
        r = self._spot_size(places, percent) * places.k
        if kind == "eye":
            got = ir_redeye.find_pupil(self.base, bx, by, r)
            bx, by, r = got or (bx, by, r)
            said = "" if got else "No clear edge to that pupil, so the circle's size was used"
        sx, sy = places.kept(bx, by)
        spot = {"x": sx, "y": sy, "r": round(r / places.k, 2), "kind": kind}
        if kind not in OP.NO_SOURCE:
            places.find_source(spot, self.base, spots)
        spots.append(spot)
        return self._done(at=len(spots) - 1, said=said)

    def move_spot(self, i, source, x, y):
        """Move a spot, or the place it copies from."""
        sx, sy = self._places().store(x, y)
        self.edit["params"]["spots"][i].update({"sx": sx, "sy": sy} if source else {"x": sx, "y": sy})
        return self._done(at=i)

    def size_spot(self, i, percent):
        self.edit["params"]["spots"][i]["r"] = self._spot_size(self._places(), percent)
        return self._done(at=i)

    def fill(self, points, percent):
        """Fill what was painted over. points: [[x, y], ...] as JSON."""
        self._own_frame()
        done = self._places().add_fill(self.edit["params"]["spots"], json.loads(points), percent)
        return self._done(at=done[0] if done else -1)

    def fill_again(self, i):
        """Fill the area another way."""
        spot = self.edit["params"]["spots"][i]
        spot["try"] = int(spot.get("try", 0)) + 1
        return self._done(at=i)

    def remove_spot(self, i):
        """i: which one; -1 for all."""
        spots = self.edit["params"]["spots"]
        spots[:] = [] if i < 0 else [s for k, s in enumerate(spots) if k != i]
        return self._done(at=-1)

    def find_blemishes(self):
        self._own_frame()
        if not ir_faces.available():
            return self._done(said="Finding faces doesn't work on this phone")
        got = OP.find_blemishes(self.base)
        faces = f"{len(got)} face{'' if len(got) == 1 else 's'}"
        if not got:
            return self._done(said="No face found")
        spots = self.edit["params"]["spots"]
        new = OP.new_blemishes(got, self._places(), spots)
        spots += new
        if new:
            return self._done(said=f"Healed {len(new)} spot{'' if len(new) == 1 else 's'} on {faces}")
        small = all(w < ir_faces.SPOT_FACE for w, _marks in got)
        return self._done(said=f"Found {faces}, " + ("too small to see blemishes on" if small else "but no more blemishes"))

    def _masks(self):
        """The masks, with their shapes as they are on the finished photo."""
        local = self.edit["params"]["local"]
        places = self._places() if local else None
        out = []
        for a in local:
            rng = a.get("range") or {}
            hue = rng.get("channel") == "hue"
            k = 1 / 3.6 if hue else 100.0
            values = {s[1]: float(a.get(s[1], 0)) for s in MASK_SLIDERS}
            values.update({"opacity": float(a.get("opacity", 100)), "mask_blur": float(a.get("mask_blur", 0)),
                           "range.lo": float(rng.get("lo", 0)) * k, "range.hi": float(rng.get("hi", 360 if hue else 1)) * k,
                           "range.feather": float(rng.get("feather", 36 if hue else 0.1)) * k})
            shapes = [dict(places.shape_to_view(s), at=j) for j, s in enumerate(a.get("shapes") or [])
                      if s.get("type") in ("gradient", "ellipse")]
            smart = [dict(kind=s.get("kind", ""), at=j, missing=s in ir_smart.missing(a), points=self._points_view(s))
                     for j, s in enumerate(a.get("shapes") or []) if s.get("type") == "smart"]
            brush = OP.brush_shape(a)
            out.append(dict(name=a.get("name", "Mask"), on=bool(a.get("on", True)), invert=bool(a.get("invert")),
                            channel=rng.get("channel", "none"), values=values, shapes=shapes, smart=smart, strokes=len(brush["strokes"]) if brush else 0))
        return out

    def _new_shape(self, kind):
        """A gradient or ellipse in the middle of the finished photo, to be dragged where it belongs."""
        w, h = self._size()
        if kind == "gradient":
            view = {"type": kind, "x1": w / 2, "y1": h * 0.25, "x2": w / 2, "y2": h * 0.6}
        else:
            view = {"type": kind, "x": w / 2, "y": h / 2, "rx": min(w, h) * 0.3, "ry": min(w, h) * 0.3, "feather": 0.3}
        return self._places().shape_to_store(view)

    def add_mask(self, kind):
        """A new mask that starts with this (SHAPES). It changes nothing yet, so it is shown in red."""
        self._own_frame()
        local = self.edit["params"]["local"]
        a = OP.new_adjustment(local, SHAPES[kind])
        if kind == "range":
            a["range"] = {"channel": "lum", "lo": 0.6, "hi": 1.0, "feather": 0.1}
        elif kind != "brush":
            a["shapes"].append(self._new_shape(kind))
        else:
            OP.brush_shape(a, create=True)                     # an empty one: nothing is chosen before the first stroke
        self.mask_shown = len(local) - 1
        return self._done(at=len(local) - 1)

    def add_shape(self, i, kind):
        self.edit["params"]["local"][i]["shapes"].append(self._new_shape(kind))
        return self._done(at=i)

    # ---- smart masks (unveil/smart_masks.py)
    def smart_bytes(self, kind):
        """What has to be downloaded before this kind of mask can be found, as text."""
        return str(SM.PACK.missing_bytes(SM.NEEDS[kind]))

    def smart_download(self, kind):
        """"" when it was cancelled."""
        self._reached(0)
        try:
            SM.PACK.download(lambda n, total: self._reached(n / max(total, 1)), _Stop(self._listener), SM.NEEDS[kind])
        except models.Stopped:
            return ""
        return "ready"

    def smart_size(self):
        """Bytes of the models that were downloaded, as text."""
        return str(sum(f.size for f in SM.PACK.files if f.url and models.have(f)))

    def smart_remove(self):
        SM.PACK.remove()

    def _find(self, kind, **what):
        """A smart shape for this photo, and the share of the photo it covers."""
        p = self.edit["params"]
        made_with = json.dumps([self.loaded, [p[k] for k in CAMERA]], default=str)
        if self._finder is None or self._finder[0] != made_with:
            developed = C.prepare(self.base, dict(p, spots=[], angle=0.0, crop=None, persp_v=0.0, persp_h=0.0), (),
                                  LN.prepare_extras(p, self.meta))
            self._finder = made_with, SM.Finder(developed)
        shape = dict(SM.new_shape(kind), **what)
        return shape, self._finder[1].fill(shape)

    def _place_smart(self, i, shape):
        """In mask i, or in a new one, which is shown in red."""
        self._own_frame()
        local = self.edit["params"]["local"]
        if i < 0:
            OP.new_adjustment(local, SM.NAMES[shape["kind"]])
            i = self.mask_shown = len(local) - 1
        local[i]["shapes"].append(shape)
        return self._done(at=i)

    def add_smart(self, i, kind):
        """The sky, subject or background, in mask i or a new one (-1)."""
        shape, share = self._find(kind)
        if share < LEAST:
            return self._state(said="No sky was found in this photo" if kind == "sky" else "Nothing in this photo stands out as its subject")
        return self._place_smart(i, shape)

    def _shares(self, places, points):
        """Places on the finished photo, as shares of the whole one."""
        out = []
        for x, y in points:
            x, y = places.to_base(x, y)
            out.append([round(min(max((x + 0.5) / places.w, 0.0), 1.0), 5), round(min(max((y + 0.5) / places.h, 0.0), 1.0), 5)])
        return out

    def _points_view(self, shape):
        """Where an object was tapped, on the finished photo: [[x, y, 1 part of it / 0 not]]."""
        if not shape.get("points"):
            return []
        places = self._places()
        at = places.from_base([(p[0] * places.w - 0.5, p[1] * places.h - 0.5) for p in shape["points"]])
        return [[x, y, p[2]] for (x, y), p in zip(at, shape["points"])]

    def pick_object(self, i, how, x0, y0, x1=0, y1=0):
        """An object in mask i or a new one (-1). how: "box" (around it: starts over), "add" or "leave" (tapped:
        this is part of it, or not)."""
        shapes = self.edit["params"]["local"][i]["shapes"] if i >= 0 else []
        old = next((s for s in reversed(shapes) if s.get("type") == "smart" and s.get("kind") == "object"), None)
        places = self._places()
        if how == "box":
            at = self._shares(places, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
            xs, ys = [p[0] for p in at], [p[1] for p in at]
            what = dict(box=[min(xs), min(ys), max(xs), max(ys)], points=[])
        else:
            if how == "leave" and old is None:
                return self._state(said="Pick the object first: drag a box around it, or tap it")
            what = dict(box=old.get("box") if old else None, points=list((old or {}).get("points") or []))
            what["points"].append(self._shares(places, [(x0, y0)])[0] + [int(how == "add")])
        shape, share = self._find("object", **what)
        if share < LEAST / 20:
            return self._state(said="Nothing was found there. Try a box around the object")
        if old is None:
            return self._place_smart(i, shape)
        old.update(shape)
        self._recipe = None
        return self._done(at=i)

    def remove_mask(self, i):
        del self.edit["params"]["local"][i]
        self.mask_shown = None
        return self._done(at=-1)

    def set_shape(self, i, j, view, done=True):
        """A gradient or ellipse was dragged. view: as in the state, as JSON."""
        self.edit["params"]["local"][i]["shapes"][j] = self._places().shape_to_store(json.loads(view))
        self._recipe = None
        return self._done(at=i) if done else self._state()

    def remove_shape(self, i, j):
        del self.edit["params"]["local"][i]["shapes"][j]
        return self._done(at=i)

    def paint(self, i, points, erase, percent, soft, flow):
        """A brush stroke for a mask. points: [[x, y], ...] as JSON; soft and flow in %."""
        a = self.edit["params"]["local"][i]
        OP.brush_shape(a, create=True)["strokes"].append(
            self._places().stroke(json.loads(points), erase, percent, float(soft) / 100, float(flow) / 100))
        return self._done(at=i)

    def set_mask(self, i, key, value, done=True):
        """A slider of a mask."""
        a = self.edit["params"]["local"][i]
        if key.startswith("range."):
            rng = a.setdefault("range", {"channel": "none"})
            rng[key[6:]] = float(value) * (3.6 if rng.get("channel") == "hue" else 0.01)
        else:
            a[key] = float(value)
        self._recipe = None
        return self._done(at=i) if done else self._state()

    def switch_mask(self, i, key, on):
        """key: "on" or "invert"."""
        self.edit["params"]["local"][i][key] = bool(on)
        return self._done(at=i)

    def mask_channel(self, i, channel):
        OP.set_channel(self.edit["params"]["local"][i], channel)
        return self._done(at=i)

    def show_mask(self, i):
        """Show in red where a mask works, on every picture from now on; -1 for none."""
        self.mask_shown = i if i >= 0 else None
        return self._state()

    def _with_mask(self, out, img, steps, ctx):
        """The finished picture `out` of `img`, with the mask that is shown in red over it."""
        local = self.edit["params"]["local"]
        if self.mask_shown is None or self.mask_shown >= len(local):
            return out
        # where it works can depend on the colours before it: those of the masks above it too
        at = next((k for k, s in enumerate(steps) if s.get("op") == "local"), len(steps))
        under = C.run_steps_banded(img, steps[:at], ctx)
        under = T.op_local(under, [a for a in local[:self.mask_shown] if a.get("on", True)], ctx)
        m = 0.55 * T.mask_preview(local[self.mask_shown], under, ctx)[..., None]
        return (out * (1 - m) + RED * m).astype("float32")

    def _changed(self):
        new = self._new_edit(self.edit["filter"])
        return any(self.edit[k] != new[k] for k in ("look", "steps", "cleaning", "raw_wb")) or \
            dict(C.merge_params(self.edit["params"]), spots_ref=None) != C.merge_params(new["params"])

    def _done(self, load=True, **more):
        """A change is complete: follow the swap, load the photo again if it needs it, remember and store it."""
        C.follow_swap(self.edit["params"], self.edit["steps"])
        self._recipe = None
        with _Watch() as w:
            again = load and self._load(self.path)
            self._frame()
        if self.edit != self.history[self.at]:
            self.history[self.at + 1:] = [copy.deepcopy(self.edit)]
            self.history = self.history[-UNDO_STEPS:]
            self.at = len(self.history) - 1
            self._store()
        return self._state(reloaded=again, took=w.result() if again else None, **more)

    def _store(self):
        ir_files.write_json(self._file(self.id), dict(self.edit, name=self.name, size=self.size, version=core.VERSION,
                                                      when=time.strftime("%Y-%m-%d %H:%M:%S")))

    def _file(self, photo):
        return self.edits / f"{photo}.json"

    # ---- edit files, to and from the PC (unveil/edit_file.py)
    def write_edits(self, out, everything=False):
        """Put the edit of the open photo, or those of all photos, in a file. Says for how many."""
        edits = []
        for f in sorted(self.edits.glob("*.json")) if everything else []:
            d = ir_files.read_json(f)
            e = self._usable(d)
            if e is not None and EF._ID.fullmatch(f.stem):
                new = self._new_edit(e["filter"])
                if any(e.get(k) != new.get(k) for k in {*e, *new} - {"params"}) or \
                        dict(e["params"], spots_ref=None) != C.merge_params(new["params"]):
                    edits.append(dict(photo=dict(id=f.stem, name=d.get("name") or "photo", size=d.get("size")),
                                      edit=EF.outgoing(e), when=d.get("when", "")))
        if not everything:
            edits = [dict(photo=dict(id=self.id, name=self.name, size=self.size), edit=EF.outgoing(self.edit),
                          when=time.strftime("%Y-%m-%d %H:%M:%S"))]
        if edits:
            EF.write(out, edits, "phone")
        return json.dumps(dict(count=len(edits), name=edits[0]["photo"]["name"] if edits else ""))

    def _here(self, box, edit):
        """An edit of a file as the app works with it, with its masks in place."""
        box.keep_masks(edit)
        e = self._usable(dict(edit, raw_wb=EF.own_white_balance(edit) or RAW_WB[0]))
        if e is None:
            raise ValueError("the edit can't be used")
        return e

    def take_edits(self, path, anyway=False):
        """Take the edits of a file. That of the open photo is used at once, and can be undone; the others wait
        until their photo is opened. anyway: give the open photo the file's one edit, though it was made for another."""
        box = EF.read(path)
        mine = next((e for e in box.edits if e["photo"]["id"] == self.id), box.edits[0] if anyway else None) if self.path else None
        taken, replaced, cant, fixed = [], 0, [], []
        for e in box.edits:
            photo = self.id if e is mine else e["photo"]["id"]
            raw = self.is_raw if e is mine else H.is_raw(Path(e["photo"]["name"]))
            new = self._here(box, e["edit"])
            a, b = EF.differs(e["edit"], True, box.version, raw)
            cant += a
            fixed += b
            taken.append(photo)
            if e is mine:
                self._use(new)
                continue
            old = ir_files.read_json(self._file(photo))
            had = self._usable(old)
            if had == new:
                continue
            replaced += had is not None
            ir_files.write_json(self._file(photo), dict(
                new, name=e["photo"]["name"], size=e["photo"]["size"], when=e["when"], version=core.VERSION,
                **({"before": {k: v for k, v in old.items() if k != "before"}} if had else {})))
        told = dict(count=len(taken), photos=taken, name=box.edits[0]["photo"]["name"], replaced=replaced, mine=mine is not None,
                    cant=EF.in_words(cant), fixed=EF.in_words(fixed), bad=box.bad)
        return json.dumps(dict(json.loads(self._done()), file=told)) if mine else json.dumps(dict(file=told))

    def _use(self, new):
        """Give the open photo another edit; the one it has stays if that doesn't work."""
        old, self.edit = self.edit, new
        try:
            self._recipe, self.mask_shown = None, None
            self._load(self.path)
            self._frame()
            self._find_waiting()
            self._steps()
        except Exception as e:                       # noqa: BLE001
            self.edit, self._recipe = old, None
            self._load(self.path)
            self._frame()
            raise ValueError("this edit can't be used on this photo") from e

    def slide(self, key, value, done=True):
        if key in FRAME:
            self._turn(**{key: float(value)})
        else:
            _put(self.edit["params"], key, float(value))
        self._recipe = None
        return self._done() if done else self._state()

    def curve(self, channel, points, done=True):
        """points: [[x, y], ...], 0 to 255, as JSON."""
        p = self.edit["params"]
        p["curves"] = G.curves_in_use(dict(p["curves"], **{channel: json.loads(points)}))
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
        (e.get("kept") or {}).get("top", {}).pop("action_label", None)                 # the PC's Photoshop action goes with the old look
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
        self._frame()
        img = self.small if self.framing else self.work
        h, w = img.shape[:2]
        ix, iy, r = int(min(max(x, 0), 1) * (w - 1)), int(min(max(y, 0), 1) * (h - 1)), max(3, w // 400)
        part = C.to_float(img[max(0, iy - r):iy + r + 1, max(0, ix - r):ix + r + 1])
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
        self._frame()
        if self._recipe is None:
            self._recipe = C.build_steps(self.edit["params"], self.edit["steps"], self.headroom), {}
        steps, measured = self._recipe
        if quick not in measured:
            h, w = self.base.shape[:2]
            part = json.dumps([C.measured_part(steps), self._framed], default=str)
            if self._measured.get(quick, ("", None))[0] != part:
                img = _shrunk(self.analysis, 400) if quick else self.analysis
                where = C.mask_context(self.edit["params"], w, h, LN.focal35(self.meta))
                self._measured[quick] = part, C.measure(steps, img, self._size()[0], where)
            measured[quick] = dict(self._measured[quick][1])
            if self.edit["params"]["nr_lum"] or self.edit["params"]["nr_color"]:
                if self.noise is None:
                    self.noise = LN.noise_model(self.base, self.meta)
                measured[quick]["nlf"] = self.noise
        return steps, measured[quick]

    def _coloured(self, img, steps, ctx):
        """A small copy of what is on the screen, in the photo's colours."""
        w, h = self.base.shape[1::-1] if self.framing else self._size()
        ctx = dict(ctx, scale=img.shape[1] / w, full_width=w, full_height=h, origin=(0, 0))
        if self.framing:                                       # masks: the whole photo is shown, not the crop
            ctx.update(C.mask_context(dict(self.edit["params"], crop=[0, 0, 1, 1]), w, h, LN.focal35(self.meta)))
        img = C.to_float(img)
        return self._with_mask(C.run_steps_banded(img, steps, ctx), img, steps, ctx)

    def preview(self, quick=False):
        steps, ctx = self._steps(quick)
        return _jpeg(self._coloured(self.quick if quick else self.small, steps, ctx), 85 if quick else 92)

    def original(self):
        """The photo before any colouring (only its exposure is right)."""
        self._frame()
        steps = C.build_steps(dict(C.default_params(), gamut=self.edit["params"]["gamut"]), [], self.headroom)
        return _jpeg(C.run_steps_banded(C.to_float(self.small), steps, dict(C.measure(steps, self.analysis, self._size()[0]),
                                                                            scale=self.small.shape[1] / self._size()[0], origin=(0, 0))))

    def area(self, x0, y0, x1, y1, pixels):
        """The part between x0, y0 and x1, y1 (0 to 1) sharp enough for a screen `pixels` wide:
        ([x0, y0, x1, y1] really shown, its JPEG)."""
        steps, ctx = self._steps()
        if self.framing:
            raise RuntimeError("the crop is being chosen")
        h, w = self.work.shape[:2]
        n = max(1, int((x1 - x0) * w / max(pixels, 1)))            # blocks of n x n of the photo's pixels
        while max((x1 - x0) * w, (y1 - y0) * h) / n > TILE:
            n += 1
        sw, sh = w // n, h // n
        a, b = max(0, int(x0 * sw)), max(0, int(y0 * sh))
        c, d = min(sw, max(a + 1, int(x1 * sw + 1))), min(sh, max(b + 1, int(y1 * sh + 1)))
        m = min(300, C.step_margin(steps, w, 1 / n)) + 2
        l, t, r, u = max(0, a - m), max(0, b - m), min(sw, c + m), min(sh, d + m)
        part = self.work[t * n:u * n, l * n:r * n]
        if n > 1:
            part = cv2.resize(part, (r - l, u - t), interpolation=cv2.INTER_AREA)
        part, ctx = C.to_float(part), dict(ctx, scale=1 / n, full_width=w, full_height=h, origin=(l, t))
        out = self._with_mask(C.run_steps_banded(part, steps, ctx), part, steps, ctx)
        return json.dumps([a * n / w, b * n / h, c * n / w, d * n / h]), _jpeg(out[b - t:d - t, a - l:c - l], 92)

    def look_picture(self, name):
        """A small picture of the photo in this look."""
        params, steps = look_params(ALL_LOOKS[name], self.edit["params"])
        self._frame()
        small, (w, h) = _shrunk(self.analysis, THUMB), self._size()
        steps = C.build_steps(params, steps, self.headroom)
        ctx = C.measure(steps, small, w, C.mask_context(params, *self.base.shape[1::-1], LN.focal35(self.meta)))
        return _jpeg(C.run_steps(small.copy(), steps, dict(ctx, scale=small.shape[1] / w, full_width=w, full_height=h,
                                                           origin=(0, 0))), 80)

    def thumbnail(self):
        """The finished photo as it is now, for the list of recent photos."""
        steps, ctx = self._steps()
        small, (w, h) = _shrunk(self.analysis, 480), self._size()
        return _jpeg(C.run_steps_banded(small.copy(), steps, dict(ctx, scale=small.shape[1] / w, full_width=w, full_height=h,
                                                                  origin=(0, 0))), 85)

    # ---- saving
    def save(self, out, long_edge=0, quality=95, place=True):
        """The whole photo as a JPEG, by the same work as Save on the PC. place: keep where it was taken."""
        models.unload()                                        # (loaded again when one is needed)
        if self.work is not self.base:
            self._unframe()                                    # made again after it: less memory now
        if self.healed is not self.base:
            self.healed, self._healed_as = None, ""
        with _Watch() as w:
            self._reached(0)
            done = B.render(self.base, self.edit["params"], self.edit["steps"], self.path, self.headroom,
                            progress=self._between(0.05, 0.8))
            done = B.resize_long(done, int(long_edge))
            EO.save_photo(Path(out), done, self.path, dict(EO.DEFAULTS, meta="all" if place else "camera"), int(quality))
        return json.dumps(w.result(bytes=os.path.getsize(out), width=done.shape[1], height=done.shape[0]))
