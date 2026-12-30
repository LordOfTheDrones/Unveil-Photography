"""Light leak maps: where the light of a camera's leak falls, made from photos taken with the lens cap on, for
taking it out of the photos that show it (no GUI; the measuring is engine/ir_leak.py)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time

import numpy as np

import ir_leak as LK

from . import core
from . import lenses as LN

NEAR = 1.2                        # a map fits zoom positions this far from its own
MOST = 8                          # the strongest photos of a leak that a map is made from


def folder():
    return core.data_dir() / "leakmaps"


def _file(info):
    name = " ".join(x for x in (info["camera"], info["lens"] or LN.lens_id(info), f"{info['focal']:g}mm" if info["focal"] else "") if x)
    plain = re.sub(r"[^A-Za-z0-9 _.-]+", "_", name).strip() or "leak"
    return folder() / f"{plain}-{hashlib.md5(name.encode('utf-8')).hexdigest()[:6]}.npz"


def maps(camera=None):
    """[info] of the maps there are, of one camera or all."""
    out = []
    for f in sorted(folder().glob("*.npz")) if folder().is_dir() else ():
        try:
            with np.load(f, allow_pickle=False) as z:
                i = json.loads(str(z["info"]))
        except Exception:
            continue
        if camera is None or i.get("camera") == camera:
            out.append(dict(i, file=str(f)))
    return out


def load(info):
    try:
        with np.load(info["file"], allow_pickle=False) as z:
            return np.array(z["map"], np.float32)
    except Exception:
        return None


def delete(infos):
    for i in infos:
        try:
            os.unlink(i["file"])
        except OSError:
            pass


def _sources(c):
    """What maps can be made of a camera's photos (leaks.cameras): [(photo's camera data, focal, photos)]. A leak into the
    body is the same with every lens; one past the lens or its cap is another at each zoom position."""
    bad = [s for s in c["shots"] if s["found"]["level"] >= LK.CLEAR]
    if not bad:
        return []
    if c["where"] == "body":
        return [({}, 0, bad)]
    places = [(LN.lens_id(s["meta"]), s["meta"].get("focal") or 0) for s in bad]
    at = {}
    for s, k in zip(bad, LK._groups(places)):
        at.setdefault(k, []).append(s)
    return [(max(ss, key=lambda s: s["found"]["level"])["meta"], float(np.median([s["meta"].get("focal") or 0 for s in ss])), ss) for ss in at.values()]


def can_make(cameras):
    return any(_sources(c) for c in cameras)


def make(cameras):
    """Make the maps from checked photos (leaks.cameras). One there already for the same camera, lens and zoom
    position is made better if it shows the same leak, or else replaced. Returns [info]."""
    out = []
    for c in cameras:
        for meta, focal, shots in _sources(c):
            shots = sorted(shots, key=lambda s: -s["found"]["level"])
            best = shots[0]
            # (what looks different is another leak, or a weak one with other light in it)
            use = [s for s in shots if s is best or (LK.alike(s["picture"], best["picture"]) >= LK.SAME
                                                     and s["found"]["level"] >= 0.1 * best["found"]["level"])][:MOST]
            shape = LK.pattern([s["picture"] for s in use])
            rate = max([s["found"]["level"] / (s["meta"]["exposure"] * s["meta"]["iso"] / 100) for s in shots
                        if s["meta"].get("exposure") and s["meta"].get("iso")] or [0.0])
            info = {"camera": c["camera"], "lens": meta.get("lens") or "", "lens_range": meta.get("lens_range"), "focal": focal, "where": c["where"], "photos": len(use),
                    "rate": rate, "level": round(best["found"]["level"], 2), "made": time.strftime("%Y-%m-%d %H:%M"),
                    "names": [os.path.basename(s["path"]) for s in use]}
            f = _file(info)
            old = next((i for i in maps(c["camera"]) if i["file"] == str(f)), None)
            was = load(old) if old else None
            if was is not None and LK.alike(was, shape) >= LK.SAME and set(old["names"]) != set(info["names"]):
                new = [n for n in info["names"] if n not in old["names"]]
                a, b = old["photos"], len(new)
                import cv2
                was = cv2.resize(was, shape.shape[1::-1]) if was.shape != shape.shape else was
                shape = (a * was + b * shape) / (a + b)
                info.update(photos=a + b, names=old["names"] + new, rate=max(rate, old["rate"]), level=max(info["level"], old["level"]))
            folder().mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp.npz")
            np.savez_compressed(tmp, map=shape.astype(np.float32), info=json.dumps(info))
            os.replace(tmp, f)
            core.alog(f"Light leak map: {f.name} from {info['photos']} photos")
            out.append(dict(info, file=str(f)))
    return out


def fitting(meta, every=None):
    """The maps that may fit a photo: those of its camera's body, and of its lens at about its zoom position."""
    m = meta or {}
    lens, focal, out = LN.lens_id(m), m.get("focal") or 0, []
    for i in maps() if every is None else every:
        if not m.get("camera") or i.get("camera") != m["camera"]:
            continue
        if i["where"] == "body" or (LN.lens_id(i) == lens and (
                not i["focal"] and not focal or i["focal"] and focal and max(i["focal"], focal) / min(i["focal"], focal) <= NEAR)):
            out.append(i)
    return out


def words(infos):
    """The maps of one camera in a few words."""
    if any(i["where"] == "body" for i in infos):
        return "for every lens"
    at = {}
    for i in infos:
        at.setdefault(i["lens"] or LN.lens_id(i) or "no lens recorded", []).append(i["focal"])
    return "; ".join(f"{lens}" + (f" at {', '.join(f'{f:g}' for f in sorted(fs))} mm" if any(fs) else "") for lens, fs in sorted(at.items()))
