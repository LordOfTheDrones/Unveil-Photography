"""What the parts of the Develop tab share: names and ranges of its controls, and small helpers."""
from __future__ import annotations

import json

import cv2

from . import batch as BT
from . import core
from .core import C, F, R
from .batch import DT_BASE_EV, RAW_ENGINES  # noqa: F401  (used by the parts)
from .widgets import set_tip

SWAPS = [("Red <> Blue", C.SWAP_RB), ("Red <> Green", [[0, 100, 0], [100, 0, 0], [0, 0, 100]]),
         ("Green <> Blue", [[100, 0, 0], [0, 0, 100], [0, 100, 0]]),
         ("R>G>B>R", [[0, 100, 0], [0, 0, 100], [100, 0, 0]]),
         ("R>B>G>R", [[0, 0, 100], [100, 0, 0], [0, 100, 0]]),
         ("No swap", [[100, 0, 0], [0, 100, 0], [0, 0, 100]])]
PANEL_MIN = 300                  # the settings on the right are at least this wide
SAVE_FORMATS = {**BT.SAVE_FORMATS, "Layers for GIMP / Krita (.ora)": ".ora"}
RETOUCH = ("spots", "spots_ref", "angle", "crop", "aspect", "persp_v", "persp_h", "local",
           "skin", "skin_amount", "skin_size", "skin_area")          # this photo's own
PER_PHOTO = ("wb", "wb_axes", "temp", "tint", "exposure") + RETOUCH          # kept when a look is applied
LOOK_DETAIL = ("defringe", "defringe_radius", "nr_lum", "nr_color", "sharpen", "sharpen_radius", "sharpen_mask", "clarity", "texture", "dehaze",
               "tone_curve", "tm_contrast", "tm_white_ev", "tm_preserve", "teq", "teq_smooth", "teq_detail",
               "hdr", "hdr_peak", "hdr_boost")
CAMERA = ("auto_dust", "lens_on", "lens_name", "lens_dist", "lens_tca", "lens_vig", "flat", "flat_strength",
          "hot_size", "hot_bright", "hot_blue", "hot_green", "mono_raw", "gamut", "nr_method")
DETAIL = LOOK_DETAIL + CAMERA


def lens_key(params, dust):
    """What the lens-corrected stage (dust, flat field, lens) depends on besides the photo."""
    p = params or {}
    return json.dumps([[p.get(k) for k in CAMERA],
                       [[float(v) for v in d] for d in dust] if p.get("auto_dust") else []], default=str)
# applying a look keeps the photo's own settings and its camera / lens settings; detail and tone
# settings are kept only when the look doesn't have its own (built-in looks don't)
KEEP_ON_LOOK = PER_PHOTO + DETAIL
ASPECTS = {"Original": "orig", "Free": None, "1:1": 1.0, "3:2": 1.5, "2:3": 2 / 3, "4:3": 4 / 3, "3:4": 0.75,
           "5:4": 1.25, "4:5": 0.8, "16:9": 16 / 9, "9:16": 9 / 16, "2:1": 2.0}
SPOT_KINDS = {"Heal": "heal", "Clone": "clone", "Dust shadow": "dust", "Red eye": "eye"}
NO_SOURCE = ("dust", "eye")            # these copy nothing from elsewhere
TONE_CURVES = {"Clip (as before)": "clip", "Sigmoid (darktable-style)": "sigmoid", "Soft highlights": "soft"}
RANGE_CHANNELS = {"No colour range": "none", "Brightness": "lum", "Red channel": "r", "Green channel": "g",
                  "Blue channel": "b", "Hue": "hue", "Saturation": "sat"}
ADJ_SLIDERS = [("Exposure", "exposure", -3, 3, "{:+.2f} EV", 0.01), ("Contrast", "contrast", -100, 100, "{:+.0f}", None),
               ("Highlights", "highlights", -100, 100, "{:+.0f}", None), ("Shadows", "shadows", -100, 100, "{:+.0f}", None),
               ("Saturation", "saturation", -100, 100, "{:+.0f}", None), ("Hue", "hue", -180, 180, "{:+.0f}°", None),
               ("Temperature", "temp", -100, 100, "{:+.0f}", None), ("Tint", "tint", -100, 100, "{:+.0f}", None),
               ("Clarity", "clarity", -100, 100, "{:+.0f}", None), ("Dehaze", "dehaze", -100, 100, "{:+.0f}", None),
               ("Sharpness", "sharpness", 0, 150, "{:.0f}", None)]
ANALYSIS_SIZE = 900
TOOLS = [("look", "Look", "Infrared looks and Photoshop actions"),
         ("adjust", "Adjust", "White balance, channel swap, tone, colour, effects and detail"),
         ("crop", "Crop", "Crop, straighten and lens correction"),
         ("retouch", "Retouch", "Remove spots, sensor dust and infrared hotspots"),
         ("masks", "Masks", "Adjust only part of the photo"),
         ("history", "History", "Saved versions of this photo's edit, and every step you took"),
         ("export", "Export", "Save the photo, or give its edit to others")]
TITLES = {"look": "Look", "adjust": "Adjust", "crop": "Crop", "retouch": "Retouch", "masks": "Masks",
          "history": "History", "export": "Export"}
TRACKS = {"temp": ("#3f78d8", "#6a6c72", "#dcb838"), "tint": ("#3fa050", "#6a6c72", "#c04cb8"),
          "shadow_tone": ("#3f78d8", "#6a6c72", "#dcb838"), "highlight_tone": ("#3f78d8", "#6a6c72", "#dcb838")}
UNDO_STEPS = 100
REPEATS = {f"develop.{x}" for x in ("previous", "next", "split_left", "split_right", "undo", "redo", "original")} \
    | {"photo.zoom_in", "photo.zoom_out"}        # shortcuts that go on while the key is held down
LOOK_THUMB = 260                                 # long side of the look thumbnails, pixels
PREPARED = ("spots", "spots_ref", "angle", "crop", "persp_v", "persp_h") + CAMERA[:-3]   # settings _reprep applies


SKIN_BRUSH_SOFT = 0.5


class FillBrush:
    """The brush of Fill an area, for develop_tools.FillTool."""

    def __init__(self, tab):
        self.tab = tab
        self.undo, self.redo = tab.undo, tab.redo

    def brush_radius_view(self):
        return self.tab.brush_radius_view(self.tab.fill_size_row)

    def brush_softness(self):
        return 0.0

    def brush_erase(self):
        return False

    def brush_size_change(self, f):
        row = self.tab.fill_size_row
        row.set_value(min(20.0, max(0.1, float(row.value()) * f)))
        core.save_state({"fill_size": float(row.value())})
        self.tab.canvas.update()

    def brush_stroke_done(self, pts, _erase):
        self.tab.add_fill(pts)


class SkinBrush:
    """The brush of Paint area (where picked skin is protected), for develop_tools.BrushTool."""

    def __init__(self, tab):
        self.tab = tab

    def brush_radius_view(self):
        return self.tab.brush_radius_view(self.tab.skin_brush_row)

    def brush_softness(self):
        return SKIN_BRUSH_SOFT

    def brush_erase(self):
        return self.tab.skin_erase_chk.isChecked()

    def brush_toggle_erase(self):
        self.tab.skin_erase_chk.toggle()

    def brush_size_change(self, f):
        row = self.tab.skin_brush_row
        row.set_value(min(25.0, max(0.2, float(row.value()) * f)))
        core.save_state({"skin_brush": float(row.value())})
        self.tab.canvas.update()

    def brush_stroke_done(self, pts, erase):
        self.tab.add_skin_stroke(pts, erase)


def analysis_of(img):
    """The small copy automatic steps (Auto Levels, dehaze...) measure on."""
    h, w = img.shape[:2]
    s = min(1.0, ANALYSIS_SIZE / max(w, h))
    return C.to_float(cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA))


def _tip(row, text):
    for wdg in row.widgets()[:2]:
        set_tip(wdg, text + "\n\nDouble-click to reset.")
    return row
GRADE_ZONES = {"shadows": "Shadows", "mid": "Midtones", "high": "Highlights", "all": "Everything"}
CURVE_NAMES = {"rgb": "All", "r": "Red", "g": "Green", "b": "Blue"}
POINT_SLIDERS = (("Range", "range", 1, 100, "{:.0f}"), ("Hue", "hue", -180, 180, "{:+.0f}°"),
                 ("Saturation", "sat", -100, 100, "{:+.0f}"), ("Lightness", "light", -100, 100, "{:+.0f}"))
MOST_POINTS = 8


def _tiff_orientation(path):
    """EXIF Orientation (1-8) of a raw file, or 1."""
    return F.raw_orientation(path)


def _get(params, key):
    v = params
    for part in key.split("."):
        v = v[int(part)] if isinstance(v, list) else v[part]
    return v


def _set(params, key, x):
    parts = key.split(".")
    v = params
    for part in parts[:-1]:
        v = v[int(part)] if isinstance(v, list) else v[part]
    last = parts[-1]
    if isinstance(v, list):
        v[int(last)] = x
    else:
        v[last] = x


def spots_in_result(p, W, H_, dust=(), focal35=None):
    """Where spots were removed, on the saved (straightened, cropped) photo: [(x, y, r)]."""
    ref = p.get("spots_ref") or (W, H_)
    same = R.place(0, 0, ref, W, H_) is not None
    pts = []
    for sp in (p.get("spots") or []) if same else []:
        q = R.place(sp.get("x", 0), sp.get("y", 0), ref, W, H_)
        if q is not None:
            pts.append((q[0], q[1], float(sp.get("r", 10)) * q[2]))
    pts += [(d[0], d[1], d[2]) for d in dust or []]
    if not pts:
        return []
    persp = C.persp_of(p, focal35)
    if same and not R.is_identity(W, H_, p.get("angle", 0), p.get("crop"), persp):
        M, ow, oh = R.geometry(W, H_, float(p.get("angle", 0) or 0), p.get("crop"), persp)
        xy = R.map_points(M, [(x, y) for x, y, _ in pts])
        pts = [(float(a), float(b), r) for (a, b), (_, _, r) in zip(xy, pts) if -r <= a <= ow + r and -r <= b <= oh + r]
    return pts
