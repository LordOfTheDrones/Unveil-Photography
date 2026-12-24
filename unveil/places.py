"""Where photos were taken (no GUI): the place a camera or phone saved in a photo, the
place given by hand, and the sums behind the Library's map.

A place given by hand goes into the .xmp sidecar next to the photo, the way Darktable
writes it (exif:GPSLatitude="51,30.0000N"), and counts before the camera's. The photo
itself is only ever read.
"""
from __future__ import annotations

import functools
import math
import re
from pathlib import Path

import numpy as np

import ir_meta
from . import core
from . import keywords as KW
from . import library as LB
from .core import H

TILE = 256                        # side of one map picture; the world is TILE * 2**zoom across
MAX_LAT = 85.0511                 # the map ends here, as every web map does
SPOT = 1e-5                       # degrees: about a metre
TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
TILE_ZOOM = 19                    # the closest OpenStreetMap has
SIMPLE_ZOOM = 10                  # the closest that makes sense on the built-in map
CITIES = ((2, 0), (3, 1), (4, 2), (5, 4), (6, 6), (7, 7), (99, 10))     # (up to this zoom, names up to this rank)
_NS = 'xmlns:exif="http://ns.adobe.com/exif/1.0/"'


# ================================================================ in a sidecar's text
def _field(name):
    return re.compile(rf"""\s*\bexif:{name}\s*=\s*(?:"([^"]*)"|'([^']*)')|\s*<exif:{name}>([^<]*)</exif:{name}>""")


_LAT, _LON = _field("GPSLatitude"), _field("GPSLongitude")


def _degrees(text, plus, minus):
    """51.5 from "51,30.0000N" or "51,30,0N", None if it isn't one."""
    m = re.fullmatch(rf"\s*(\d+(?:\.\d+)?)(?:,(\d+(?:\.\d+)?))?(?:,(\d+(?:\.\d+)?))?\s*([{plus}{minus}])\s*", text)
    if not m:
        return None
    d, mi, s = (float(x or 0) for x in m.groups()[:3])
    return (d + mi / 60 + s / 3600) * (-1 if m.group(4) == minus else 1)


def read(text):
    """The (latitude, longitude) in a sidecar's text, or None."""
    a, b = _LAT.search(text), _LON.search(text)
    if not (a and b):
        return None
    got = (_degrees(next(x for x in a.groups() if x is not None), "N", "S"),
           _degrees(next(x for x in b.groups() if x is not None), "E", "W"))
    return got if ir_meta.on_earth(got) else None


def _written(v, plus, minus):
    whole = round(abs(v) * 60 * 1e5)                       # in 1/100000 of a minute, so 60 never shows
    return f"{whole // 6000000},{whole % 6000000 / 1e5:.5f}{plus if v >= 0 else minus}"


def change(text, place):
    """A sidecar's text with this place in place of the one it has (None: with none)."""
    if place is None and not (_LAT.search(text) or _LON.search(text)):
        return text
    text = _LON.sub("", _LAT.sub("", text))
    if place is None:
        return text
    m = KW._DESCRIPTION.search(text)
    if not m:
        raise ValueError("its .xmp file isn't one Unveil can add to")
    attrs = (f' exif:GPSLatitude="{_written(place[0], "N", "S")}" exif:GPSLongitude="{_written(place[1], "E", "W")}"'
             + m.group(1))
    if "xmlns:exif=" not in text[:m.end()]:
        attrs = f" {_NS}" + attrs
    return f"{text[:m.start()]}<rdf:Description{attrs}{m.group(2)}>{text[m.end():]}"


# ================================================================ on photos
@functools.lru_cache(maxsize=50000)
def _camera(path, _size, _mtime):
    return ir_meta.place(path)


def camera_place(path):
    """The place saved in the photo itself, or None. Remembered for this session."""
    path = Path(path)
    if path.suffix.lower() in H.VIDEO_EXTS:
        return None
    try:
        st = path.stat()
        return _camera(str(path), st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def forget():
    """After photos were renamed: two that swapped names can have the same size and date."""
    _camera.cache_clear()


def of_photo(files):
    """(latitude, longitude, given by hand?) of a photo: a RAW and the JPEG shot with it, or None."""
    for f in files:
        p = read(LB.sidecar_text(f))
        if p:
            return (*p, True)
    for f in files:
        p = camera_place(f)
        if p:
            return (*p, False)
    return None


def put(path, place):
    """Write one file's place in its sidecar, which is made if there is none. Returns the one it had there."""
    sc = LB.sidecar(path)
    with LB.SIDECAR_LOCK:
        if not Path(path).is_file():
            raise FileNotFoundError("the photo isn't there any more")
        LB.drop_empty_sidecar(path)
        old = sc.read_bytes().decode("utf-8") if sc.exists() else ""       # (bytes: line endings stay)
        if not old and place is None:
            return None
        new = change(old or LB.new_sidecar(path), place)
        if new != old:
            tmp = sc.with_name(sc.name + ".tmp")
            tmp.write_bytes(new.encode("utf-8"))
            tmp.replace(sc)
        return read(old)


def put_many(photos, place_of):
    """Give many photos, each a list of files, the place place_of(file) (None: take it away).
    Returns ({first file: of_photo now}, {file: place it had by hand}, [(file, error)])."""
    now, before, failed = {}, {}, []
    for files in photos:
        for f in files:
            try:
                before[str(f)] = put(f, place_of(str(f)))
            except (OSError, ValueError) as e:             # the others still get theirs
                failed.append((str(f), "its .xmp file isn't plain UTF-8 text" if isinstance(e, UnicodeError)
                               else getattr(e, "strerror", None) or str(e)))
        now[str(files[0])] = of_photo(files)
    return now, before, failed


# ================================================================ the map's sums
def to_world(lat, lon):
    """Where a place is on the map, 0..1 from the left and from the top (numbers or arrays)."""
    lat = np.radians(np.clip(lat, -MAX_LAT, MAX_LAT))
    return np.asarray(lon) / 360.0 + 0.5, 0.5 - np.arcsinh(np.tan(lat)) / (2 * math.pi)


def to_place(x, y):
    """(latitude, longitude) of a point of the map; x may lie beyond its edges."""
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * min(1.0, max(0.0, y)))))), (x % 1.0) * 360 - 180


def fit(points, width, height, most):
    """(x, y, zoom) that shows all these (x, y) map points in a view of this size, across
    the date line where that is shorter. most: the closest zoom."""
    xs = np.sort(np.array([p[0] for p in points], float) % 1.0)
    ys = [p[1] for p in points]
    gaps = np.append(np.diff(xs), xs[0] + 1 - xs[-1])
    k = int(np.argmax(gaps))
    left, wide = xs[(k + 1) % len(xs)], 1 - gaps[k]
    tall = max(ys) - min(ys)
    zoom = most
    while zoom > 0 and (wide * TILE * 2 ** zoom > width or tall * TILE * 2 ** zoom > height):
        zoom -= 1
    return float((left + wide / 2) % 1.0), (max(ys) + min(ys)) / 2, zoom


def groups(points, zoom, near):
    """Photos whose pins would lie on top of each other, as lists of indices; the first is where
    the pin goes. near: that distance in pixels. The same at one zoom wherever the map is moved."""
    size = TILE * 2 ** zoom / near
    cells = max(1, int(size))                             # the map goes round: its last column touches its first
    out, at = [], {}
    for i, (x, y) in enumerate(points):
        px, py = x * size, y * size
        cx, cy = int(px) % cells, int(py)
        best = None
        for gx in {(cx - 1) % cells, cx, (cx + 1) % cells}:
            for gy in (cy - 1, cy, cy + 1):
                for g in at.get((gx, gy), ()):
                    dx = abs(px - g[1])
                    d = max(min(dx, size - dx), abs(py - g[2]))
                    if d < 1 and (best is None or d < best[0]):
                        best = (d, g[0])
        if best:
            best[1].append(i)
        else:
            g = ([i], px, py)
            out.append(g[0])
            at.setdefault((cx, cy), []).append(g)
    return out


def shown(lat, lon):
    """A place as people read it: 51.5007 N, 0.1246 W."""
    return f"{abs(lat):.4f} {'N' if lat >= 0 else 'S'}, {abs(lon):.4f} {'E' if lon >= 0 else 'W'}"


# ================================================================ the built-in map, and finding a town
class World:
    """Coasts, large lakes, borders and towns from Natural Earth (public domain), as map points."""

    def __init__(self):
        with np.load(core.HERE / "unveil" / "world.npz") as d:
            for kind in ("land", "lakes", "borders"):
                deg = d[kind].astype(float) * 180 / 32767
                xy = np.column_stack(to_world(deg[:, 1], deg[:, 0]))
                setattr(self, kind, np.split(xy, np.cumsum(d[kind + "_n"])[:-1]))
            self.city_deg = d["city"].astype(float)
            self.city_xy = np.column_stack(to_world(self.city_deg[:, 1], self.city_deg[:, 0]))
            self.city_rank = d["city_rank"]
            self.names = [tuple(n.split("\t")) for n in d["city_names"].tobytes().decode("utf-8").split("\n")]


@functools.lru_cache(maxsize=1)
def world():
    return World()


def find(text):
    """The (latitude, longitude) someone typed: "51.5, -0.12", "51.5 N, 0.12 W" or a town, or None."""
    m = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?)\s*\u00b0?\s*([NS]?)\s*[,;\s]\s*([+-]?\d+(?:\.\d+)?)\s*\u00b0?\s*([EW]?)\s*",
                     text, re.I)
    if m:
        got = (float(m.group(1)) * (-1 if m.group(2).upper() == "S" else 1),
               float(m.group(3)) * (-1 if m.group(4).upper() == "W" else 1))
        return got if abs(got[0]) <= 90 and abs(got[1]) <= 180 else None
    want = KW.plain(" ".join(text.split()))
    if not want:
        return None
    w, best = world(), None
    for i, (name, country) in enumerate(w.names):          # (the largest towns come first)
        full = KW.plain(f"{name}, {country}")
        if full == want or full.split(",")[0] == want:
            best = i
            break
        if best is None and full.startswith(want):
            best = i
    return None if best is None else (float(w.city_deg[best, 1]), float(w.city_deg[best, 0]))
