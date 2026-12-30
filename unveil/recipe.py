"""Which settings belong to a photo, to a look or to the camera, and what a photo's settings become
when a look is applied. No GUI here: Develop and the Android app both use it."""
from __future__ import annotations

import copy

from .core import C

SWAPS = [("Red <> Blue", C.SWAP_RB), ("Red <> Green", [[0, 100, 0], [100, 0, 0], [0, 0, 100]]),
         ("Green <> Blue", [[100, 0, 0], [0, 0, 100], [0, 100, 0]]),
         ("R>G>B>R", [[0, 100, 0], [0, 0, 100], [100, 0, 0]]),
         ("R>B>G>R", [[0, 0, 100], [100, 0, 0], [0, 100, 0]]),
         ("No swap", [[100, 0, 0], [0, 100, 0], [0, 0, 100]])]
ASPECTS = {"Original": "orig", "Free": None, "1:1": 1.0, "3:2": 1.5, "2:3": 2 / 3, "4:3": 4 / 3, "3:4": 0.75,
           "5:4": 1.25, "4:5": 0.8, "16:9": 16 / 9, "9:16": 9 / 16, "2:1": 2.0}
GRADE_ZONES = {"shadows": "Shadows", "mid": "Midtones", "high": "Highlights", "all": "Everything"}
CURVE_NAMES = {"rgb": "All", "r": "Red", "g": "Green", "b": "Blue"}
RETOUCH = ("spots", "spots_ref", "angle", "crop", "aspect", "persp_v", "persp_h", "local",
           "skin", "skin_amount", "skin_size", "skin_area")          # this photo's own
PER_PHOTO = ("wb", "wb_axes", "temp", "tint", "exposure") + RETOUCH          # kept when a look is applied
LOOK_DETAIL = ("defringe", "defringe_radius", "nr_lum", "nr_color", "sharpen", "sharpen_radius", "sharpen_mask", "clarity", "texture", "dehaze",
               "tone_curve", "tm_contrast", "tm_white_ev", "tm_preserve", "teq", "teq_smooth", "teq_detail",
               "hdr", "hdr_peak", "hdr_boost")
CAMERA = ("auto_dust", "lens_on", "lens_name", "lens_dist", "lens_tca", "lens_vig", "flat", "flat_auto", "flat_strength",
          "hot_size", "hot_bright", "hot_blue", "hot_green", "mono_raw", "gamut", "nr_method")
DETAIL = LOOK_DETAIL + CAMERA


def look_params(look, params):
    """(params, steps) of a photo with the settings `params` after this look is applied to it."""
    own = look.get("params") or {}
    keep = {k: copy.deepcopy(params[k]) for k in PER_PHOTO + CAMERA}
    keep.update({k: copy.deepcopy(params[k]) for k in LOOK_DETAIL if k not in own})
    steps = copy.deepcopy(look.get("steps") or [])
    steps = [dict(s, supported=s.get("supported", True), enabled=s.get("enabled", True)) for s in steps]
    out, steps, _lifted = C.lift_to_params(steps, look.get("params"))
    out.update(keep)
    return out, steps
