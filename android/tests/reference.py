"""Makes the Android test's files: a made-up 24 MP RAW photo with hot pixels, and what the engine makes
of it on this computer with the real rawpy (previews and saved JPEGs, for OnPhoneTest.kt to compare).

    python android/tests/reference.py android/app/src/androidTest/assets
"""
import json
import os
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
os.environ["HOME"] = os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()      # not this computer's own settings
sys.path.insert(0, str(ROOT))

import cv2                                  # noqa: E402
import numpy as np                          # noqa: E402
import rawpy                                # noqa: E402  (the real one: the app's isn't on the path yet)

sys.path.insert(1, str(HERE.parent / "app/src/main/python"))
import unveil_phone as P                    # noqa: E402
import ir_hotpixel_fix as H                 # noqa: E402

CASES = [                                    # what to call on the engine after the photo is open
    [["clean", "Off"]],
    [["use_look", "Aerochrome by white balance, crimson - 550nm / 590nm (Kolari, Rob Shea)"], ["slide", "exposure", 0.3],
     ["slide", "foliage_hue", 15.0]],
    [["use_filter", "590"], ["pick_neutral", 0.5, 0.8], ["swap", "Red <> Blue"], ["switch", "auto_levels", True]],
    [["clean", "High quality"], ["use_look", "Film - Kodak Portra 400"], ["slide", "ranges.Reds.sat", -40.0]],
    [["use_look", "Swap + infrared film glow (LifePixel film glow)"], ["aspect", "3:2"], ["crop", 0.1, 0.15, 0.85, 0.9],
     ["slide", "angle", 4.0], ["slide", "persp_v", 5.0], ["curve", "rgb", "[[0, 12], [110, 140], [255, 248]]"]],
    [["slide", "vignette", -40.0], ["slide", "halation", 40.0], ["slide", "grain", 40.0], ["slide", "clarity", 30.0],
     ["slide", "dehaze", 25.0], ["slide", "sharpen", 60.0], ["slide", "nr_lum", 40.0], ["slide", "nr_color", 40.0],
     ["slide", "defringe", 30.0], ["slide", "grade.shadows.0", 220.0], ["slide", "grade.shadows.1", 50.0]],
    [["add_spot", "heal", 2400.0, 2000.0, 1.0], ["add_spot", "clone", 3600.0, 2900.0, 1.5], ["add_spot", "dust", 4000.0, 700.0, 1.0],
     ["fill", "[[1200, 2800], [1500, 2880], [1800, 2800]]", 1.0]],
    [["add_mask", "gradient"], ["set_mask", 0, "exposure", 0.8, True], ["add_mask", "ellipse"], ["set_mask", 1, "clarity", 40.0, True],
     ["switch_mask", 1, "invert", True], ["add_mask", "brush"], ["paint", 2, "[[1800, 2800], [4200, 2400]]", False, 5.0, 50.0, 80.0],
     ["set_mask", 2, "hue", 40.0, True], ["show_mask", -1]],
    # the real models; those for the subject and objects are downloaded here and on the phone
    [["add_smart", -1, "sky"], ["set_mask", 0, "exposure", 1.0, True], ["show_mask", -1]],
    [["smart_download", "object"], ["pick_object", -1, "box", 2300, 2300, 3300, 3400], ["set_mask", 0, "exposure", 1.0, True],
     ["smart_download", "subject"], ["add_smart", -1, "background"], ["show_mask", -1]],
]


def scene(w=6000, h=4000):
    """Sky, hills and trees, brighter in red as infrared is: float RGB, 0 to 1."""
    rng = np.random.default_rng(4)
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    img = np.array([0.42, 0.30, 0.36], np.float32) * (0.5 + 0.9 * y) * np.ones((h, w, 1), np.float32)
    x = np.arange(w)
    for i, tone in enumerate(([0.52, 0.34, 0.33], [0.66, 0.42, 0.38], [0.80, 0.52, 0.45])):
        top = (0.45 + 0.13 * i) * h + 0.05 * h * np.sin(x / w * (5 + 3 * i) + i)
        cv2.fillPoly(img, [np.int32(np.vstack([np.c_[x, top], [[w, h], [0, h]]]))], tone)
    for _ in range(130):
        cx, cy, r = int(rng.integers(0, w)), int(rng.uniform(0.62, 0.98) * h), int(rng.integers(40, 190))
        cv2.rectangle(img, (cx - r // 9, cy), (cx + r // 9, cy + 2 * r), (0.30, 0.22, 0.24), -1)
        tone = np.array([0.95, 0.62, 0.55]) * rng.uniform(0.7, 1.0)
        for _ in range(9):
            at = (cx + int(rng.normal(0, r / 2)), cy + int(rng.normal(0, r / 2)))
            cv2.circle(img, at, r // 2, (tone * rng.uniform(0.85, 1.05)).tolist(), -1, cv2.LINE_AA)
    return np.clip(cv2.GaussianBlur(img, (0, 0), 2), 0, 1)


def raw_file(path):
    rng = np.random.default_rng(5)
    img = scene() ** 2.2
    h, w = img.shape[:2]
    wb = [1.9, 1.0, 1.5, 1.0]
    cols = np.tile(np.array([[0, 1], [3, 2]], np.uint8), (h // 2, w // 2))
    m = np.empty((h, w), np.float32)
    for (i, j), c in {(0, 0): 0, (0, 1): 1, (1, 0): 1, (1, 1): 2}.items():
        m[i::2, j::2] = img[i::2, j::2, c] / wb[c] * 11000
    m += rng.standard_normal(m.shape, np.float32) * (12 + np.sqrt(m))
    m = np.clip(m + 512, 0, 16383).astype(np.uint16)
    m[rng.integers(0, h, 900), rng.integers(0, w, 900)] = 16383
    raw = types.SimpleNamespace(
        raw_image_visible=m, raw_colors_visible=cols, color_desc=b"RGBG", black_level_per_channel=[512] * 4,
        white_level=16383, camera_whitebalance=wb, daylight_whitebalance=wb, sizes=types.SimpleNamespace(flip=0),
        rgb_xyz_matrix=np.array([[0.8, -0.3, -0.1], [-0.4, 1.2, 0.2], [-0.1, 0.2, 0.7], [0, 0, 0]]))
    H.write_dng(path, types.SimpleNamespace(raw=raw), path)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    raw_file(out / "scene.dng")
    for i, calls in enumerate(CASES):
        phone = P.Phone(tempfile.mkdtemp(), ROOT / "hotpixels_D90.npz")
        phone.open(out / "scene.dng")
        for method, *args in calls:
            getattr(phone, method)(*args)
        (out / f"preview{i}.jpg").write_bytes(phone.preview())
        print(calls, phone.save(str(out / f"saved{i}.jpg")))
    (out / "cases.json").write_text(json.dumps(CASES))
    print("rawpy", rawpy.__version__, "OpenCV", cv2.__version__)
