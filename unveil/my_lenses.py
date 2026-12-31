"""Your own lenses: those a camera can't recognise, such as manual ones on an adapter. What they are, which photos
were taken with them, and a correction profile from the lensfun database if it knows the lens (no GUI).

A photo's lens is kept by the photo's folder and name, like its filter tag. lenses.meta_for puts it into the photo's
camera data, so cleaning, hotspots, light leaks and training need to know nothing about it."""
from __future__ import annotations

import io
import os
import re
import threading
import uuid
import zipfile
from pathlib import Path

from ir_files import read_json, write_json

from . import core, models
from . import library as LB
from .core import H

STOPS = (1.0, 1.2, 1.4, 1.8, 2.0, 2.4, 2.8, 3.5, 4.0, 4.5, 5.6, 6.3, 8.0, 11.0, 16.0, 22.0, 32.0)
_STORE = None


def file():
    return core.data_dir() / "my_lenses.json"


# ------------------------------------------------------------------ names and numbers
def parse(name):
    """What a lens's name says: (shortest focal length, longest, widest aperture, that at the longest), None for
    what it doesn't. "Soligor 35mm f/2.8", "28-80mm 1:3.5-4.5", "MC Soligor 1:2.8 f=24mm", "Helios 58/2"."""
    s = (name or "").lower().replace("ƒ", "f").replace(",", ".")
    num = r"(\d+(?:\.\d+)?)"
    span = num + r"(?:\s*[-–]\s*" + num + ")?"
    f = re.search(r"(?:\b1\s*[:/]\s*|\bf\s*/\s*|\b[ft](?=\d))" + span, s)
    mm = re.search(span + r"\s*mm\b", s) or re.search(r"f\s*=\s*" + span, s)
    both = re.search(r"\b" + span + r"\s*/\s*" + span + r"(?!\s*mm)", s)
    if both and not mm:
        mm, f = re.search(span, both.group(0).split("/")[0]), f or re.search(span, both.group(0).split("/")[1])
    get = lambda m: (float(m.group(1)), float(m.group(2) or m.group(1))) if m else (None, None)  # noqa: E731
    return (*get(mm), *get(f))


def words(lens):
    """A lens's numbers: "35 mm, f/2.8"."""
    a, b = lens["focal"]
    f, g = lens["widest"]
    return f"{a:g}{f'-{b:g}' if b != a else ''} mm" + (f", f/{f:g}{f'-{g:g}' if g != f else ''}" if f else "")


def _widest(focal, widest):
    """The widest aperture at both ends of the zoom. Without a zoom there is only one (1.4 to 22 was typed as the
    whole range of the aperture ring)."""
    f, g = [float(v or 0) for v in widest][:2]
    return [f, f if f and focal[0] == focal[1] else g]


# ------------------------------------------------------------------ what is kept
class Store:
    def __init__(self, path=None):
        self.path, self.lock = Path(path or file()), threading.RLock()
        d = read_json(self.path, log=core.alog)
        self.lenses, self.photos = [], {}
        for x in d.get("lenses") if isinstance(d.get("lenses"), list) else ():
            try:
                focal = [float(v) for v in x["focal"]][:2]
                self.lenses.append({"id": str(x["id"]), "name": str(x["name"]), "focal": focal,
                                    "widest": _widest(focal, x["widest"]),
                                    "profile": x["profile"] if isinstance(x.get("profile"), dict) else None,
                                    "was": [str(n) for n in x.get("was") or ()],
                                    "recorded": [str(n) for n in x.get("recorded") or ()]})
            except (KeyError, TypeError, ValueError):
                continue
        ph = d.get("photos")
        for k, v in ph.items() if isinstance(ph, dict) else ():
            if isinstance(v, dict) and isinstance(v.get("lens"), str):
                self.photos[k] = v

    def _save(self):
        write_json(self.path, {"lenses": self.lenses, "photos": self.photos}, indent=0)

    def get(self, id_):
        return next((x for x in self.lenses if x["id"] == id_), None)

    def named(self, name):
        n = " ".join((name or "").split()).lower()
        return next((x for x in self.lenses if x["name"].lower() == n), None)

    def put(self, name, focal, widest=(0, 0), profile=None, id_=None):
        """Add a lens, or change the one with this id. Returns it. Raises ValueError with what is wrong."""
        name, focal = " ".join((name or "").split()), [float(v or 0) for v in focal]
        if not name:
            raise ValueError("Give the lens a name.")
        if min(focal) <= 0:
            raise ValueError("Fill in the focal length, in mm.")
        same = self.named(name)
        if same and same["id"] != id_:
            raise ValueError(f"There is a lens called {same['name']} already.")
        with self.lock:
            lens = self.get(id_)
            if lens is None:
                lens = {"id": uuid.uuid4().hex[:10], "was": [], "recorded": []}
                self.lenses.append(lens)
            elif lens["name"].lower() != name.lower():       # what it learned is kept under the name it had
                lens["was"] = [*(n for n in lens["was"] if n != name.lower()), lens["name"].lower()]
            lens.update(name=name, focal=sorted(focal), widest=_widest(sorted(focal), widest), profile=profile)
            self.lenses.sort(key=lambda x: x["name"].lower())
            self._save()
        return lens

    def also_called(self, lens, name):
        """A photo set to this lens has this lens name from the camera."""
        with self.lock:
            if name not in lens["recorded"]:
                lens["recorded"] = [*lens["recorded"], name]
                try:
                    self._save()
                except OSError as e:                         # (it is found again in the next photo)
                    core.alog(f"The camera's name for {lens['name']} wasn't saved: {e}", "warning")

    def delete(self, id_):
        with self.lock:
            self.lenses = [x for x in self.lenses if x["id"] != id_]
            self.photos = {k: v for k, v in self.photos.items() if v["lens"] != id_}
            self._save()

    def set(self, paths, id_, focal=None, fnumber=None):
        """These photos were taken with this lens (None: forget what was set). focal and fnumber: if they are known.
        Reads a little of every photo, so that its cleaned copies are recognised."""
        self.put_photos([(p, id_ and {"lens": id_, "focal": focal, "fnumber": fnumber}) for p in paths])

    def put_photos(self, photos):
        """The same for photos that differ: [(path, {"lens", "focal", "fnumber"} or None)]. Of a RAW and its JPEG,
        the first one counts."""
        new = {}
        for p, d in photos:
            new.setdefault(LB._key(p), d and {"lens": d["lens"], "file": str(p), "fp": LB.fingerprint(p) or "", **{
                k: float(d[k]) for k in ("focal", "fnumber") if d.get(k)}})
        with self.lock:
            now = {k: v for k, v in self.photos.items() if k not in new}
            now.update({k: v for k, v in new.items() if v})
            self.photos = now
            self._save()

    def of(self, path):
        """What was set for a photo, or for the one that this is a cleaned copy of: {"lens", "focal", "fnumber"},
        or None."""
        photos = self.photos
        if not photos:
            return None
        got = photos.get(LB._key(path))
        if got is None:
            fp = _made_from(path)
            got = next((v for v in photos.values() if v.get("fp") == fp), None) if fp else None
        return got

    def taken_with(self, id_):
        """The photos of a lens that are still there."""
        return sorted(v["file"] for v in list(self.photos.values())
                      if v["lens"] == id_ and v.get("file") and Path(v["file"]).is_file())

    def renamed(self, moved, stay=()):
        """Photos have other names now, {old path: new path}. (As library.TagStore.)"""
        with self.lock:
            now = {LB._key(b): self.photos.get(LB._key(a)) for a, b in moved.items()}
            stay = {LB._key(p) for p in stay}
            photos = {k: v for k, v in self.photos.items() if k not in now}
            for a in moved:
                if LB._key(a) not in stay and LB._key(a) not in now:
                    photos.pop(LB._key(a), None)
            photos.update({k: v for k, v in now.items() if v})
            photos = {k: dict(v, file=str(moved.get(v.get("file"), v.get("file") or ""))) for k, v in photos.items()}
            if photos != self.photos:
                self.photos = photos
                self._save()


def store():
    global _STORE
    if _STORE is None or _STORE.path != file():
        _STORE = Store()
    return _STORE


_MADE = {}                        # output folder -> (its history file's time and size, {cleaned copy: photo's fingerprint})


def _made_from(path):
    """The fingerprint of the photo that a cleaned copy was made from, from the output folder's history."""
    path = Path(os.path.abspath(path))
    if H.is_raw(path) and path.suffix.lower() != ".dng":
        return ""
    for d in list(path.parents)[:4]:
        try:
            st = (d / H.HISTORY_NAME).stat()
        except OSError:
            continue
        if d not in _MADE or _MADE[d][0] != (st.st_mtime_ns, st.st_size):
            _MADE[d] = (st.st_mtime_ns, st.st_size), H.History(d).owner
        return _MADE[d][1].get(path.relative_to(d).as_posix(), "")
    return ""


def now_called():
    """{another name of a lens: its name now}, all in small letters: the names it had before, and what the camera
    calls it. What was learned under those is still its own."""
    lenses = store().lenses
    names, out = {x["name"].lower() for x in lenses}, {}
    for x in lenses:
        for n in x["recorded"]:
            out[n] = "" if n in out else x["name"].lower()       # (two lenses of the user's: it can't be told which)
    out = {n: name for n, name in out.items() if name}
    out.update({n: x["name"].lower() for x in lenses for n in x["was"]})
    return {n: name for n, name in out.items() if n not in names}


def _same_numbers(recorded, lens):
    """Can the lens the camera recorded be this one, by the numbers in its name? (A camera may also write another
    lens's name for a manual lens or an adapter.)"""
    a, b, f, _g = parse(recorded)
    return bool(a) and [a, b] == lens["focal"] and (not (f and lens["widest"][0]) or f == lens["widest"][0])


def by_numbers(lens_range):
    """The name of the one lens of the user's with these numbers, in small letters, or "". (A Nikon D90 only writes
    "18-200 mm f/3.5-5.6" for its lenses, so they are the same whether they were set by hand or not.)"""
    r = [round(float(v or 0), 1) for v in lens_range]
    fit = [x["name"].lower() for x in store().lenses if [round(v, 1) for v in x["focal"]] == r[:2]
           and (not x["widest"][0] or [round(v, 1) for v in x["widest"]] == r[2:4])]
    return fit[0] if len(fit) == 1 else ""


# ------------------------------------------------------------------ a photo's lens
def apply(meta, path):
    """A photo's camera data with the lens that was set for it."""
    s = store()
    got = s.of(path)
    lens = s.get(got["lens"]) if got else None
    if lens is None:
        return meta
    a, b = lens["focal"]
    name = " ".join(str(meta.get("lens") or "").split()).lower()
    if name and name != lens["name"].lower() and name not in lens["recorded"] and _same_numbers(name, lens):
        s.also_called(lens, name)
    recorded = meta.get("focal")
    fits = recorded and a * 0.98 <= recorded <= b * 1.02
    return dict(meta, lens=lens["name"], lens_range=(a, b, *lens["widest"]), lens_by_hand=lens["id"],
                focal=got.get("focal") or (a if a == b else recorded if fits else None),
                fnumber=got.get("fnumber") or meta.get("fnumber"))


def says_lens(name):
    """Is this (lenses.lens_id) a lens, and not what a camera writes when it doesn't know?"""
    return bool(name and re.search(r"[a-z]{3}|[1-9]", name) and not re.match(r"(unknown|manual|no) ?lens|unknown$", name))


def unknown(path):
    """Does a photo not say which lens it was taken with, and wasn't it set? A JPEG of a phone or compact camera
    tells its focal length at least, and isn't counted."""
    from . import lenses as LN
    if Path(path).suffix.lower() in H.VIDEO_EXTS or store().of(path) is not None:
        return False
    m = LN.meta_for(path) or {}
    if not m.get("camera") or says_lens(LN.lens_id(m)):
        return False
    return H.is_raw(Path(path)) or not m.get("focal")


def profile_of(meta):
    """The correction profile of the lens that was set for a photo, or None."""
    lens = store().get((meta or {}).get("lens_by_hand") or "")
    return lens["profile"] if lens else None


def camera(meta):
    """The photo's camera in the downloaded database, for its crop factor, or None."""
    d = online()
    return d.find_camera((meta or {}).get("make"), (meta or {}).get("model")) if d else None


def learned(lens):
    """([flat field info], [leak map info]) that Unveil has for a lens."""
    from . import leakmaps as LM
    from . import lenses as LN
    me = LN.lens_id({"lens": lens["name"]})
    return [i for _n, i in LN.flats() if LN.lens_id(i) == me], [i for i in LM.maps() if LN.lens_id(i) == me]


# ------------------------------------------------------------------ the lens database
class _Database(models.Pack):
    """Downloaded like a model, but not one of them: it isn't in the list of AI models."""

    def __post_init__(self):
        pass

    def about(self):
        return ("The database has measured distortion, vignetting and colour fringing of more than a thousand lenses. The "
                "search is done on this computer: the name of your lens isn't sent anywhere.\n" + super().about())


# The database comes in the Python package lensfunpy, which has a fixed address and checksum. Only its XML files are read.
DATABASE = _Database(
    "lensfun-database", "Lens database",
    (models.File("lensfun-database.zip", "https://files.pythonhosted.org/packages/7f/79/abd18d45a0f78342f664e78f62d74d1619e"
                 "099833a3fd7232be54b0212d6/lensfunpy-1.18.0-cp310-cp310-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
                 "3c5f0abd2e18f61fa83468bedb2980c74eada2359febbac44471100e34378395", 1534446),),
    licence="CC BY-SA 3.0 (the database)", credit="Lensfun, by its contributors, from the package lensfunpy by Maik Riechert",
    link="https://lensfun.github.io", runtime=False)
_ONLINE = {}


def online():
    """The downloaded database, or None. It is only searched: the profiles Develop chooses by itself don't come
    from it, or edits made before could change."""
    import ir_lens as L
    f = models.path_of(DATABASE.files[0])
    if not models.have(DATABASE.files[0]):
        return None
    key = f.stat().st_mtime_ns
    if key not in _ONLINE:
        d = L.LensDB()
        with zipfile.ZipFile(f) as z:
            for n in sorted(z.namelist()):
                if n.startswith("lensfunpy/db_files/") and n.endswith(".xml"):
                    try:
                        d._load(io.BytesIO(z.read(n)))
                    except L.ET.ParseError:
                        continue
        _ONLINE.clear()
        _ONLINE[key] = d
    return _ONLINE[key]


GENERIC = {"mm", "lens", "auto", "mc", "wide", "macro", "af", "mf", "zoom", "tele", "usm", "if", "di", "ed", "md", "sp", "pro"}


def _plain(s):
    """The words of a lens's name without its numbers."""
    return {t for t in re.findall(r"[a-zäöüß]{2,}", (s or "").lower()) if t not in GENERIC}


def search(name, focal, widest):
    """Profiles for a lens in the databases there are: [(how well it fits, entry)], the best first. 2: it seems to
    be this lens; 1: the same maker, focal length and aperture; 0: another maker's with the same focal length and
    aperture, whose distortion can be quite different."""
    from . import lenses as LN
    a, b = sorted(float(v or 0) for v in focal)
    f = float((widest or (0,))[0] or 0)
    mine, seen = _plain(name), {}
    for d in (LN.db(), online()):
        for ln in d.lenses if d else ():
            if not (ln["dist"] or ln["vig"] or ln["tca"]):
                continue
            for n in ln["names"]:
                x, y, g, _h = parse(n)
                if not x or abs(x - a) > 0.02 * a or abs(y - b) > 0.02 * b or (f and (abs(g - f) > 0.06 if g else True)):
                    continue
                theirs, maker = _plain(n), _plain(ln["maker"])
                same = bool(mine & (maker | theirs))
                extra = mine - maker
                fit = 2 if same and f and extra <= theirs and (extra or not theirs - maker) else 1 if same else 0
                k = (ln["maker"].lower(), ln["model"].lower())
                if k not in seen or fit > seen[k][0]:
                    seen[k] = fit, ln
    return sorted(seen.values(), key=lambda x: (-x[0], x[1]["maker"].lower(), x[1]["model"].lower()))


def widest_of(profile):
    """[the widest aperture of a profile's lens, that at the longest focal length], from its names or else the widest
    it was measured at. [0, 0]: not known."""
    got = next((x for x in map(parse, (profile or {}).get("names") or ()) if x[2]), None)
    if got:
        return [got[2], got[3]]
    at = [float(v["aperture"]) for v in (profile or {}).get("vig") or () if isinstance(v.get("aperture"), (int, float)) and v["aperture"] > 0]
    return [min(at)] * 2 if at else [0, 0]


def web_address(name):
    """A search for a lens, for the web browser."""
    from urllib.parse import quote_plus
    return "https://duckduckgo.com/?q=" + quote_plus(f"{name} lens specifications")

