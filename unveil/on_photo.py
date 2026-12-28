"""Spots, painted areas and masks on a photo: from a place on the straightened and cropped photo to how
it is stored (in pixels from the photo's middle, see ir_retouch.place) and back, and the edits made of
them. No GUI here: Develop and the Android app both use it."""
from __future__ import annotations

import math

from .core import R

SPOT_KINDS = {"Heal": "heal", "Clone": "clone", "Dust shadow": "dust", "Red eye": "eye"}
NO_SOURCE = ("dust", "eye")            # these copy nothing from elsewhere
RANGE_CHANNELS = {"No colour range": "none", "Brightness": "lum", "Red channel": "r", "Green channel": "g",
                  "Blue channel": "b", "Hue": "hue", "Saturation": "sat"}
ADJ_SLIDERS = [("Exposure", "exposure", -3, 3, "{:+.2f} EV", 0.01), ("Contrast", "contrast", -100, 100, "{:+.0f}", None),
               ("Highlights", "highlights", -100, 100, "{:+.0f}", None), ("Shadows", "shadows", -100, 100, "{:+.0f}", None),
               ("Saturation", "saturation", -100, 100, "{:+.0f}", None), ("Hue", "hue", -180, 180, "{:+.0f}°", None),
               ("Temperature", "temp", -100, 100, "{:+.0f}", None), ("Tint", "tint", -100, 100, "{:+.0f}", None),
               ("Clarity", "clarity", -100, 100, "{:+.0f}", None), ("Dehaze", "dehaze", -100, 100, "{:+.0f}", None),
               ("Sharpness", "sharpness", 0, 150, "{:.0f}", None)]


class Places:
    """Places on one photo. w, h: its size; ref: the size of the photo its spots and masks were made on;
    matrix: photo pixels -> the picture that is shown (ir_retouch.geometry), None when they are the same."""

    def __init__(self, w, h, ref=None, matrix=None):
        self.w, self.h, self.ref, self.matrix = w, h, ref or (w, h), matrix
        q = R.place(0, 0, self.ref, w, h)
        self.k = q[2] if q else 1.0                  # pixels of this photo per stored pixel

    def to_base(self, x, y):
        """A place on the picture -> on the photo."""
        if self.matrix is None:
            return float(x), float(y)
        p = R.map_points(self.matrix, [(x, y)], inverse=True)[0]
        return float(p[0]), float(p[1])

    def from_base(self, pts):
        if self.matrix is None or not len(pts):
            return [(float(x), float(y)) for x, y in pts]
        return [(float(x), float(y)) for x, y in R.map_points(self.matrix, pts)]

    def kept(self, bx, by):
        """A place on the photo -> as it is stored."""
        return round((bx - self.w / 2) / self.k, 2), round((by - self.h / 2) / self.k, 2)

    def store(self, x, y):
        """A place on the picture -> as it is stored."""
        return self.kept(*self.to_base(x, y))

    def view(self, dx, dy):
        """A stored place -> on the picture."""
        q = R.place(dx, dy, self.ref, self.w, self.h)
        return (-1e9, -1e9) if q is None else self.from_base([(q[0], q[1])])[0]

    # ---- spots
    def spots_base(self, spots):
        """[(x, y, r) on the photo, or None], one per spot."""
        out = []
        for sp in spots or []:
            q = R.place(sp.get("x", 0), sp.get("y", 0), self.ref, self.w, self.h)
            out.append(None if q is None else (q[0], q[1], float(sp.get("r", 10)) * q[2]))
        return out

    def spots_view(self, spots):
        """[(x, y, r, source x, source y, kind)] on the picture, one per spot."""
        out = []
        for sp, at in zip(spots or [], self.spots_base(spots)):
            if at is None:
                out.append((-1e9, -1e9, 0, None, None, "heal"))
                continue
            kind = sp.get("kind", "heal")
            x, y = self.from_base([at[:2]])[0]
            sx, sy = self.view(sp["sx"], sp["sy"]) if kind not in NO_SOURCE + ("fill",) and "sx" in sp else (None, None)
            out.append((x, y, at[2], sx, sy, kind))
        return out

    def find_source(self, sp, img, spots):
        """Give a healed or cloned spot a good place to copy from. img: the photo; spots: the others."""
        (bx, by, r), = self.spots_base([sp])
        sx, sy = R.find_source(img, bx, by, r, [v for v in self.spots_base(spots) if v is not None])
        sp["sx"], sp["sy"] = self.kept(sx, sy)

    def add_fill(self, spots, pts, radius):
        """Fill what this stroke on the picture covers; one that touches a filled area adds to it.
        radius: in % of the photo's width. The number of the area among the spots and what it was
        before (None: it is new), or None when the stroke is beside the photo."""
        r = float(radius) / 100.0 * self.w / max(self.k, 1e-9)
        line = []
        for i, q in enumerate(pts):
            q = self.store(*q)
            if not line or i == len(pts) - 1 or math.hypot(q[0] - line[-1][0], q[1] - line[-1][1]) >= r * 0.2:
                line.append(q)
        if all(abs(x) > self.w / 2 / self.k + r or abs(y) > self.h / 2 / self.k + r for x, y in line):
            return None
        at = next((i for i in range(len(spots) - 1, -1, -1) if spots[i].get("kind") == "fill" and any(
            math.hypot(spots[i]["x"] + a - x, spots[i]["y"] + b - y) < r + float(st["r"])
            for st in spots[i]["strokes"] for a, b in st["pts"] for x, y in line)), None)
        before = None
        if at is None:
            x, y = line[len(line) // 2]
            spots.append({"kind": "fill", "x": x, "y": y, "r": round(r, 2), "strokes": []})
            at = len(spots) - 1
        else:
            before = dict(spots[at], strokes=list(spots[at]["strokes"]))
        sp = spots[at]
        sp["strokes"].append({"pts": [[round(x - sp["x"], 1), round(y - sp["y"], 1)] for x, y in line], "r": round(r, 2)})
        return at, before

    # ---- masks
    def stroke(self, pts, erase, size, softness, strength=1.0):
        """A brush stroke on the picture as it is stored. size: radius in % of the photo's width."""
        r = float(size) / 100.0 * self.w / max(self.k, 1e-9)
        out = []
        for x, y in pts:
            q = self.store(x, y)
            if not out or math.hypot(q[0] - out[-1][0], q[1] - out[-1][1]) >= r * 0.2:
                out.append([round(q[0], 1), round(q[1], 1)])
        last = self.store(*pts[-1])
        if len(pts) > 1 and (out[-1][0], out[-1][1]) != (round(last[0], 1), round(last[1], 1)):
            out.append([round(last[0], 1), round(last[1], 1)])
        return {"pts": out, "r": round(r, 2), "feather": round(softness, 3), "strength": round(strength, 3), "erase": bool(erase)}

    def shape_to_view(self, sh):
        """A stored gradient or ellipse, on the picture."""
        if sh.get("type") == "gradient":
            x1, y1 = self.view(sh["x1"], sh["y1"])
            x2, y2 = self.view(sh["x2"], sh["y2"])
            return {"type": "gradient", "x1": x1, "y1": y1, "x2": x2, "y2": y2}
        a = math.radians(float(sh.get("angle", 0)))
        cx, cy = self.view(sh["x"], sh["y"])
        ex, ey = self.view(sh["x"] + math.cos(a) * sh["rx"], sh["y"] + math.sin(a) * sh["rx"])
        fx, fy = self.view(sh["x"] - math.sin(a) * sh["ry"], sh["y"] + math.cos(a) * sh["ry"])
        return {"type": "ellipse", "x": cx, "y": cy, "rx": math.hypot(ex - cx, ey - cy),
                "ry": math.hypot(fx - cx, fy - cy), "angle": math.degrees(math.atan2(ey - cy, ex - cx)),
                "feather": float(sh.get("feather", 0.3)), "invert": sh.get("invert", False)}

    def shape_to_store(self, v):
        if v["type"] == "gradient":
            x1, y1 = self.store(v["x1"], v["y1"])
            x2, y2 = self.store(v["x2"], v["y2"])
            return {"type": "gradient", "x1": x1, "y1": y1, "x2": x2, "y2": y2}
        a = math.radians(v.get("angle", 0))
        cx, cy = self.store(v["x"], v["y"])
        ex, ey = self.store(v["x"] + math.cos(a) * v["rx"], v["y"] + math.sin(a) * v["rx"])
        fx, fy = self.store(v["x"] - math.sin(a) * v["ry"], v["y"] + math.cos(a) * v["ry"])
        return {"type": "ellipse", "x": cx, "y": cy, "rx": round(math.hypot(ex - cx, ey - cy), 2),
                "ry": round(math.hypot(fx - cx, fy - cy), 2), "angle": round(math.degrees(math.atan2(ey - cy, ex - cx)), 2),
                "feather": round(float(v.get("feather", 0.3)), 3), "invert": bool(v.get("invert", False))}


def find_blemishes(img):
    """Small dark spots on the skin of the faces in this photo, each with a place to heal it from:
    [(width of the face, [(x, y, r, source x, source y)])]."""
    import ir_faces as FA
    faces = FA.find(img)
    got = []
    for f in faces:
        marks = FA.blemishes(img, f)
        keep_off = [m for g in faces for m in FA.avoid(g)] + marks
        got.append((float(f[2]), [(*m, *R.find_source(img, *m, [k for k in keep_off if k is not m])) for m in marks]))
    return got


def new_blemishes(got, places, spots):
    """Healing spots for what find_blemishes() found, but not where there is a spot already."""
    have = [q for q in places.spots_base(spots) if q is not None]
    out = []
    for _w, marks in got:
        for x, y, r, sx, sy in marks:
            if not any(math.hypot(x - a, y - b) < max(r, c) for a, b, c in have):
                (px, py), (qx, qy) = places.kept(x, y), places.kept(sx, sy)
                out.append({"x": px, "y": py, "r": round(r / places.k, 2), "kind": "heal", "sx": qx, "sy": qy})
    return out


def new_adjustment(adjustments, name):
    """An adjustment that changes nothing yet, added to the list."""
    a = {"name": f"{name} {len(adjustments) + 1}", "on": True, "shapes": [],
         "range": {"channel": "none", "lo": 0.0, "hi": 1.0, "feather": 0.1},
         "invert": False, "opacity": 100, "mask_blur": 0}
    adjustments.append(a)
    return a


def brush_shape(a, create=False):
    """The shape that holds an adjustment's brush strokes."""
    sh = next((s for s in a.setdefault("shapes", []) if s.get("type") == "brush"), None)
    if sh is None and create:
        sh = {"type": "brush", "strokes": []}
        a["shapes"].append(sh)
    return sh


def set_channel(a, channel):
    """Let an adjustment work on a range of this channel; hue has a scale of its own (degrees)."""
    old = (a.get("range") or {}).get("channel")
    if channel == "hue" and old != "hue":
        a["range"] = {"channel": "hue", "lo": 180.0, "hi": 260.0, "feather": 30.0}
    elif channel != "hue" and old == "hue":
        a["range"] = {"channel": channel, "lo": 0.5, "hi": 1.0, "feather": 0.1}
    else:
        a.setdefault("range", {})["channel"] = channel
