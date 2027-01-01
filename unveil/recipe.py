"""Which settings belong to a photo, to a look or to the camera, and what a photo's settings become
when a look is applied. No GUI here: Develop and the Android app both use it."""
from __future__ import annotations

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
RETOUCH, PER_PHOTO, LOOK_DETAIL, CAMERA = C.RETOUCH, C.PER_PHOTO, C.LOOK_DETAIL, C.CAMERA       # (see ir_color)
DETAIL = LOOK_DETAIL + CAMERA
look_params = C.look_params
