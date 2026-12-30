"""Camera profiles for Develop (no GUI): where the lens database and noise profiles
are, which lens a photo was taken with, its flat field, and its noise model.

  * lensfun database: Unveil's own folder (<data>/lensfun, for added or updated XML
    files), darktable's copy (found from Settings > darktable-cli, e.g.
    C:/Program Files/darktable/share/lensfun/version_1), $LENSFUN_DB, and the usual
    Linux places. Covers 600+ lenses and 240+ cameras, e.g. Nikon D90 + 18-200 VR,
    Canon EOS R6 Mark II + RF lenses.
  * noise profiles: darktable's noiseprofiles.json (400+ cameras, every ISO).
  * flat fields: <data>/flatfields/<name>.npz, made from your own photos.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

import numpy as np

from . import core, programs
from .core import C, H
from ir_files import cant_open

_DB = None
_DB_KEY = None
_META = {}
_INFO = {}                        # (flat field file, time, size) -> its info


def darktable_share():
    """darktable's 'share' folder (next to its bin folder), or None."""
    try:
        from .settings_tab import find_tool
        cli = find_tool("darktable_cli")
    except Exception:
        cli = ""
    cands = []
    if cli:
        cands.append(Path(cli).resolve().parent.parent / "share")
    cands += [d / "share" for d in programs.folders("darktable")]
    cands += [Path("/usr/share"), Path("/usr/local/share"), Path("/app/share"),
              Path("/opt/darktable/share")]
    for c in cands:
        if (c / "darktable" / "noiseprofiles.json").is_file() or (c / "lensfun").is_dir():
            return c
    return None


def lensfun_dirs():
    out = [core.data_dir() / "lensfun"]
    sh = darktable_share()
    if sh:
        out += [sh / "lensfun" / "version_1", sh / "lensfun" / "version_2"]
    env = os.environ.get("LENSFUN_DB")
    if env:
        out.append(Path(env))
    out += [Path("/usr/share/lensfun/version_1"), Path("/usr/local/share/lensfun/version_1"),
            Path.home() / ".local" / "share" / "lensfun" / "updates" / "version_1"]
    seen, res = set(), []
    for d in out:
        k = str(d).lower()
        if k not in seen and d.is_dir():
            seen.add(k)
            res.append(d)
    # Unveil's own folder last, so files put there override darktable's
    res.sort(key=lambda d: str(d).lower() == str(core.data_dir() / "lensfun").lower())
    return res


def db():
    """The lens database (cached; reloaded when the folders change)."""
    global _DB, _DB_KEY
    import ir_lens as L
    dirs = lensfun_dirs()
    key = tuple(str(d) for d in dirs)
    if _DB is None or key != _DB_KEY:
        _DB = L.LensDB(dirs)
        _DB_KEY = key
    return _DB


def noise_profiles():
    import ir_noise as N
    sh = darktable_share()
    for f in ([core.data_dir() / "noiseprofiles.json"] + ([sh / "darktable" / "noiseprofiles.json"] if sh else [])):
        if f.is_file():
            p = N.load_profiles(f)
            if p:
                return p
    return {}


def status():
    """One line for Settings / Develop: what's available on this computer."""
    d = db()
    np_ = noise_profiles()
    bits = [f"lens database: {len(d.lenses)} lenses, {len(d.cameras)} cameras" if d else "no lens database found"]
    bits.append(f"noise profiles: {len(np_)} cameras" if np_ else "no darktable noise profiles found")
    return "; ".join(bits)


# ================================================================ photo metadata
def meta_for(path):
    """Camera, ISO, lens... of a photo (cached). A cleaned copy without EXIF (TIFF from
    the Clean tab) borrows it from its cleaned DNG twin. With the lens that was set by hand, if there is one."""
    from . import my_lenses as ML
    return ML.apply(_recorded(path), path)


def _recorded(path):
    import ir_meta as M
    path = Path(path)
    try:
        key = (str(path), path.stat().st_mtime)
    except OSError:
        key = (str(path), 0)
    if key in _META:
        return _META[key]
    m = M.read(path)
    if not m.get("camera"):
        for sib in (path.with_suffix(".dng"), path.with_suffix(".DNG")):
            if sib.is_file() and sib != path:
                m2 = M.read(sib)
                if m2.get("camera"):
                    m = m2
                    break
    _META[key] = m
    return m


# ================================================================ lens
def lens_choices(meta):
    """(camera entry or None, [lens entries that fit, best guess first])."""
    from . import my_lenses as ML
    d, mine = db(), ML.profile_of(meta)
    if not d:
        return None, [mine] if mine else []
    cam = d.find_camera(meta.get("make"), meta.get("model"))
    if mine or meta.get("lens_by_hand"):                 # (its name says nothing to the database)
        return cam, [mine] if mine else []
    return cam, d.find_lenses(meta, cam)


def correction(params, meta, flat_on=False):
    """The ir_lens.Correction for a photo with these settings, or None (with a reason)."""
    import ir_lens as L
    p = params or {}
    if not p.get("lens_on"):
        return None, ""
    from . import my_lenses as ML
    d, mine = db(), ML.profile_of(meta)
    if not d and not mine:
        return None, "no lens database (install darktable, or put lensfun XML files in the data folder's lensfun folder)"
    cam, cands = lens_choices(meta)
    name = p.get("lens_name") or ""
    if mine and name == mine["model"]:
        lens = mine
    else:
        lens = d.lens(name) if name and d else (cands[0] if cands else None)
    if lens is None:
        if not name and meta.get("lens_by_hand"):
            return None, f"no profile for {meta['lens']} (Library > Lens > My lenses)"
        return None, f"lens not found ({meta.get('lens') or 'not recorded'}) - pick it from the list"
    cam = cam or (ML.camera(meta) if mine else None)
    crop = cam["crop"] if cam else None
    if not crop and meta.get("focal") and meta.get("focal35"):
        crop = float(meta["focal35"]) / float(meta["focal"])
    corr = L.Correction(lens, crop, meta.get("focal"), meta.get("fnumber"), meta.get("focus_distance"),
                        distortion=bool(p.get("lens_dist", True)), tca=bool(p.get("lens_tca", False)),
                        vignetting=bool(p.get("lens_vig", True)) and not flat_on)
    return corr, f"{lens['model']} at {meta.get('focal') or '?'} mm f/{meta.get('fnumber') or '?'}: {corr.describe()}"


# ================================================================ flat fields
def flat_dir():
    d = core.data_dir() / "flatfields"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _flat_file(name):
    """The file of a flat field. Names with other letters than A-Z get a code after them, so that
    two of them never share a file; one saved without the code (before 1.18.1) is still found."""
    plain = re.sub(r"[^A-Za-z0-9 _.-]+", "_", name).strip() or "flat"
    if plain == name.strip():
        return flat_dir() / f"{plain}.npz"
    old = flat_dir() / f"{plain}.npz"
    if (_flat_info(old) or {}).get("name") == name:
        return old
    return flat_dir() / f"{plain}-{hashlib.md5(name.encode('utf-8')).hexdigest()[:8]}.npz"


def _flat_info(f):
    try:
        st = f.stat()
        k = (str(f), st.st_mtime_ns, st.st_size)
    except OSError:
        return None
    if k not in _INFO:
        _INFO[k] = _read_info(f)
    return _INFO[k]


def _read_info(f):
    try:
        with np.load(f, allow_pickle=False) as z:
            return json.loads(str(z["info"]))
    except Exception:
        return None


def flats():
    """[(name, info)] of the saved flat fields."""
    out = []
    for f in sorted(flat_dir().glob("*.npz")):
        info = _flat_info(f)
        if info is not None:
            out.append((info.get("name", f.stem), info))
    return out


def load_flat(name):
    if not name:
        return None
    f = _flat_file(name)
    try:
        with np.load(f, allow_pickle=False) as z:
            return np.array(z["map"], np.float32)
    except Exception:
        return None


def lens_id(meta):
    """What tells a photo's lens from others: its name, or its range as Nikon writes it. "": not recorded."""
    m = meta or {}
    if m.get("lens"):
        from . import my_lenses as ML
        name = " ".join(str(m["lens"]).split()).lower()
        return ML.now_called().get(name, name)
    r = m.get("lens_range")
    if r and any(r):                                       # one of the user's own lenses, for a camera that only writes numbers
        from . import my_lenses as ML
        name = ML.by_numbers(r)
        if name:
            return name
    return "-".join(f"{float(x):g}" for x in r) if r and any(r) else ""      # (all 0: a lens without contacts)


def is_zoom(meta):
    """Is this photo's lens a zoom lens, by its numbers or its name?"""
    from . import my_lenses as ML
    r = (meta or {}).get("lens_range") or ()
    a, b = r[:2] if len(r) >= 2 and r[0] else ML.parse((meta or {}).get("lens"))[:2]
    return bool(a and b and abs(b - a) > 0.5)


def filter_name(tag):
    """A filter tag in a few letters, for names and short lines."""
    return f"{tag}nm" if (tag or "").isdigit() else {
        "none": "no filter", "vis": "visible light", "full": "full spectrum", "uv": "UV", "irchrome": "IR Chrome",
        "candy": "Candy Chrome", "blueir": "blue + IR", "redir": "red + IR", "ha": "H-alpha",
        "dual": "H-alpha + OIII"}.get(tag or "", tag or "")


STOPS_OFF = 0.5            # a flat field from this far off (in stops) still fits
STOPS_BETWEEN = 2.2        # a photo between two flat fields no further apart gets a mix of them


def choose_flat(meta, tag):
    """The flat fields that fit a photo with this camera data and filter tag:
    ([(name, info)], how much of the second, words). One, two to mix, or none and why."""
    m, tag = meta or {}, tag or ""
    every = flats()
    if not every:
        return [], 0, "no flat fields have been made yet"
    lens, f, focal = lens_id(m), m.get("fnumber"), m.get("focal")
    if not (lens and focal and m.get("camera")):
        return [], 0, "the photo doesn't say which lens it was taken with" + ("" if lens else ": set it in the Library")
    if not (f or m.get("lens_by_hand")):
        return [], 0, "the photo doesn't say which aperture it was taken with"
    fit = [(n, i) for n, i in every if i.get("camera") == m["camera"] and lens_id(i) == lens
           and bool(i.get("fnumber")) == bool(f) and i.get("focal")]
    if not fit and any(i.get("camera") == m["camera"] and lens_id(i) == lens for _n, i in every):
        return [], 0, ("the aperture wasn't recorded, and those for this lens are for a certain one: set it in the Library" if not f
                       else "those for this lens were made from photos without a known aperture")
    if not fit:
        return [], 0, "none was made with this camera and lens"
    fit = [(n, i) for n, i in fit if (i.get("filter") or "") == tag]
    if not fit:
        return [], 0, f"none for this lens was made with {filter_name(tag)}" if tag else \
            "none for this lens was made without a filter tag, and this photo has none"

    def off(i):
        return abs(np.log(i["focal"] / focal))
    near = min(off(i) for _n, i in fit)
    if near > 0.1:
        return [], 0, f"none for this lens and filter was made near {focal:g} mm"
    if not f:                                               # the newest: there is no aperture to go by
        n, i = max((x for x in fit if off(x[1]) <= near + 0.02), key=lambda x: (x[1].get("stamp") or 0, str(x[1].get("made"))))
        return [(n, i)], 0, n
    at = {}
    for n, i in sorted((x for x in fit if off(x[1]) <= near + 0.02), key=lambda x: (x[1].get("stamp") or 0, str(x[1].get("made")))):
        at[round(float(i["fnumber"]), 1)] = (n, i)                # the newest of the same aperture
    stops = {k: 2 * np.log2(k / f) for k in at}
    best = min(at, key=lambda k: abs(stops[k]))
    below = max((k for k in at if stops[k] < 0), default=None)
    above = min((k for k in at if stops[k] > 0), default=None)
    if abs(stops[best]) > 0.2 and below and above and stops[above] - stops[below] <= STOPS_BETWEEN:
        return [at[below], at[above]], float(-stops[below] / (stops[above] - stops[below])), \
            f"a mix of f/{below:g} and f/{above:g}"
    if abs(stops[best]) <= STOPS_OFF:
        return [at[best]], 0, at[best][0]
    return [], 0, f"none for this lens and filter was made near f/{f:g}"


NEAR_STOPS, NEAR_ZOOM = 2.2, 0.4   # a hotspot from a setting this far off (stops; logarithm of the focal length) may show too


def nearest_flats(meta, tag):
    """Flat fields of the same camera, lens and filter from other settings, the nearest first: [(name, info)]. Whether
    their hotspot is in the photo has to be measured in it (ir_hotspot.amount)."""
    m, out = meta or {}, []
    lens, f, focal = lens_id(m), m.get("fnumber"), m.get("focal")
    if not (lens and focal and m.get("camera")):
        return []
    for n, i in flats():
        if i.get("camera") == m["camera"] and lens_id(i) == lens and (i.get("filter") or "") == (tag or "") and i.get("focal"):
            zoom = abs(np.log(i["focal"] / focal))
            stops = abs(2 * np.log2(i["fnumber"] / f)) if f and i.get("fnumber") else 1.0
            if zoom <= NEAR_ZOOM and stops <= NEAR_STOPS:
                out.append((zoom / 0.2 + stops, -(i.get("stamp") or 0), n, i))
    return [(n, i) for _far, _new, n, i in sorted(out, key=lambda x: x[:3])]


def tag_of(path):
    from . import library as LB
    return LB.tags().get(path) if path else ""


def flat_for(meta, path):
    """(the flat field that fits this photo or None, words about it)."""
    import ir_lens as L
    got, part, words = choose_flat(meta, tag_of(path))
    maps = [load_flat(n) for n, _i in got]
    if not maps or any(x is None for x in maps):
        return None, words if not maps else "it couldn't be read"
    return (maps[0] if len(maps) == 1 else L.between(maps[0], maps[1], part)), words


def without_spot(flat, meta, path):
    """A flat field for a cleaned copy whose hotspot was taken off already: only the dark corners are left in it."""
    import ir_lens as L
    if flat is None or not path or not H.hotspot_is_off(path):
        return flat, ""
    from . import fixes
    spot = fixes.spot_of(flat, meta or {})
    if spot is None:
        return flat, ""
    rest = flat / spot
    h, w = rest.shape[:2]
    return (rest / rest[h // 2 - h // 10:h // 2 + h // 10 + 1, w // 2 - w // 10:w // 2 + w // 10 + 1].reshape(-1, 3).mean(0)
            ).astype(np.float32), "only the dark corners, because cleaning took the hotspot off"


def flat_now(params, meta, path):
    """What the automatic choice comes to at the moment, as text: whatever is kept of a photo that was
    drawn with it is out of date once this changes. "" with the choice made by hand of a photo as it was taken."""
    p = params or {}
    off = bool((p.get("flat_auto") or p.get("flat")) and path and H.hotspot_is_off(path))
    if not p.get("flat_auto"):
        return "hotspot off" if off else ""
    got, part, _words = choose_flat(meta, tag_of(path))
    return json.dumps([[n, i.get("made"), i.get("stamp")] for n, i in got] + [round(part, 4)] + ["hotspot off"] * off)


def small_photo(path, tag):
    """(a small picture of a photo without any edit, developed as the photos a flat field is for; its own size)."""
    import ir_hotspot as HS
    from . import library as LB
    return HS.small_photo(path, core.RAW_WB_CHOICES.get(LB.wb_for(path, tag)) or "as-shot", LB.gamut_for(tag) == "soft")


def make_flat(name, paths, progress=None, tag=None):
    """Make a flat field from photos of an evenly lit target (same lens, filter, focal
    length and aperture as the photos it's for). tag: the filter. Returns its info."""
    import ir_lens as L
    from .hotspots import each
    imgs, metas, shape = [], [], None

    def one(p):
        try:
            return small_photo(p, tag)
        except Exception as e:
            raise cant_open(e, p) from e
    for i, (p, (img, size)) in enumerate(zip(paths, each(one, paths))):
        if progress:
            progress(i, len(paths), Path(p).name)
        imgs.append(img)
        metas.append(meta_for(p))
        shape = shape or size
    fmap = L.flat_from(imgs)
    if fmap is None:
        raise ValueError("no photos could be read")
    fmap, one_sided = L.evened(fmap)
    return keep_flat(name, fmap, metas[0], tag, paths, shape, one_sided=one_sided)


def keep_flat(name, fmap, meta, tag, paths, shape, **more):
    """Save a flat field map. shape: that of the photos. Returns its info."""
    m = meta or {}
    corner = float(np.mean([fmap[0, 0].mean(), fmap[0, -1].mean(), fmap[-1, 0].mean(), fmap[-1, -1].mean()]))
    info = {"name": name, "camera": m.get("camera"), "lens": m.get("lens") or "",
            "lens_range": m.get("lens_range"), "filter": tag or "", "focal": m.get("focal"),
            "fnumber": m.get("fnumber"), "photos": len(paths), "made": time.strftime("%Y-%m-%d %H:%M"), "stamp": time.time(),
            "corner": round(corner, 3), "size": [int(shape[1]), int(shape[0])], **more}
    f = _flat_file(name)
    tmp = f.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, map=fmap, info=json.dumps(info))
    os.replace(tmp, f)
    from . import hotspot_log as HL
    HL.flat_made(info, paths, fmap)
    core.alog(f"Flat field '{name}' from {len(paths)} photos: corners at {corner:.2f} of the centre")
    return info


def delete_flat(name):
    try:
        _flat_file(name).unlink()
    except OSError:
        pass


# ================================================================ noise
def noise_model(work, meta):
    """The noise model for a prepared photo: measured on it, shaped by the camera's
    darktable profile at its ISO when there is one."""
    import ir_noise as N
    prior = None
    if meta and meta.get("iso"):
        prior = N.profile_for(noise_profiles(), meta.get("make"), meta.get("model"), meta.get("iso"))
    try:
        meas = N.measure(work)
    except Exception:
        meas = None
    return N.fit(meas, prior)


def prepare_extras(params, meta, path=None):
    """What C.prepare needs beyond the settings: lens correction, flat field, focal length.
    path: the photo, for the filter tag the automatic flat field goes by."""
    words = ""
    if params.get("flat_auto"):
        flat, words = flat_for(meta, path)
        if flat is not None and params.get("mono_raw"):           # black and white stays without colour
            flat = np.repeat(flat.mean(2, keepdims=True), 3, 2)
    else:
        flat = load_flat(params.get("flat")) if params.get("flat") else None
    flat, more = without_spot(flat, meta, path)
    words = "; ".join(x for x in (words, more) if x)
    corr, note = correction(params, meta, flat_on=flat is not None)
    return {"lens": corr, "flat": flat, "focal35": focal35(meta), "lens_note": note, "flat_note": words}


def focal35(meta):
    """35 mm equivalent focal length: from the EXIF, or focal length x the camera's crop factor."""
    meta = meta or {}
    if meta.get("focal35"):
        return float(meta["focal35"])
    if meta.get("focal"):
        d = db()
        cam = d.find_camera(meta.get("make"), meta.get("model")) if d else None
        if not cam and meta.get("lens_by_hand"):
            from . import my_lenses as ML
            cam = ML.camera(meta)
        if cam and cam.get("crop"):
            return float(meta["focal"]) * float(cam["crop"])
    return None
