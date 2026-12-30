"""Which cleaned photos can train the maps, kept from one clean to the next until there are enough, and the
training of a lens's flat fields with them (no GUI). Nothing is changed until the user asks for it."""
from __future__ import annotations

import os
import threading
from pathlib import Path

import ir_hotspot as HS
import ir_leak as LK
from ir_files import plain_reason, read_json, write_json

from . import core
from . import hotspots as HT
from . import lenses as LN
from . import library as LB

ENOUGH_HOT = 10                   # new photos that are worth reading for the hot-pixel map
MOST = 5000                       # photos remembered of each kind; the oldest go first
LONG = 2.0                        # seconds; from here on a dark, smooth photo is looked at as a lens-cap shot
_LOCK = threading.Lock()


def file():
    return core.data_dir() / "training.json"


def _read():
    d = read_json(file(), log=core.alog)
    return {"hot": list(d.get("hot") or []), "lens": dict(d.get("lens") or {}), "cap": list(d.get("cap") or []),
            "used": list(d.get("used") or [])}


def _write(d):
    d = {"hot": d["hot"][-MOST:], "lens": dict(list(d["lens"].items())[-MOST:]), "cap": d["cap"][-MOST:], "used": d["used"][-4 * MOST:]}
    write_json(file(), d)


def _id(path):
    """The same photo in another place, or with another name, is still the same."""
    st = Path(path).stat()
    return f"{st.st_size}-{int(st.st_mtime)}"


def _used_by_flats():
    """(photo name, when it was taken) of those that made flat fields, as far as the hotspot log goes."""
    from . import hotspot_log as HL
    names, taken = set(), {}
    for e in HL.entries():
        if e["what"] == "flat":
            names.update(e.get("photos") or ())
        elif e["what"] in ("learn", "check"):
            for p in e.get("photos") or ():
                taken.setdefault(p.get("photo"), set()).add(p.get("taken"))
    return {(n, t) for n in names for t in taken.get(n, {None})}


def _best_flat(meta, tag):
    """The flat field that is used now for this lens, filter and full stop."""
    f = HT.full_stop(meta.get("fnumber"))
    got, _part, _w = LN.choose_flat(dict(meta, fnumber=f), tag)
    return got[0] if len(got) == 1 and HT.full_stop(got[0][1].get("fnumber")) == f else None


def _group(meta, tag):
    return [meta.get("camera"), LN.lens_id(meta), round(float(meta.get("focal") or 0)), tag, HT.full_stop(meta.get("fnumber"))]


def look(paths, stop=None):
    """Remember which of these RAW photos can train something."""
    import ir_maplearn as ML
    with _LOCK:
        d = _read()
    used, by_flats = set(d["used"]), _used_by_flats()
    store = ML.Store(core.data_dir() / "maplearn")
    LB.tags()                                                    # (read once, before several ask for them)

    def one(p):
        meta = LN.meta_for(p) or {}
        tag = LN.tag_of(p) or ""
        out = {"path": str(p), "hot": Path(p).suffix.lower() != ".dng" and not store.known(p), "lens": None, "cap": False}
        if _id(p) in used:
            return out
        if (meta.get("exposure") or 0) >= LONG:
            _pic, m, why = LK.look(p)
            if not why and m["level"] >= LK.CLEAR and m["detail"] <= LK.ORDINARY / 2 and LK.infrared(m):
                out["cap"] = True
                return out
        if not (tag and meta.get("camera") and LN.lens_id(meta) and (meta.get("fnumber") or meta.get("lens_by_hand")) and meta.get("focal")):
            return out
        if (Path(p).name, meta.get("taken")) in by_flats or (Path(p).name, None) in by_flats:
            return out
        now = _best_flat(meta, tag)
        if now and not now[1].get("learned"):                    # measured on a plain target: better than learning
            return out
        if not HT.look_ordinary(p)["problem"]:
            out["lens"] = _group(meta, tag)
        return out

    def safe(p):
        try:
            return one(p)
        except Exception as e:
            core.alog(f"Training: {p}: {e}", "warning", exc=True)
            return None
    found = [x for x in HT.each(safe, paths, stop) if x]
    with _LOCK:
        d = _read()
        hot, cap = dict.fromkeys(d["hot"]), dict.fromkeys(d["cap"])
        for x in found:
            if x["hot"]:
                hot[x["path"]] = None
            if x["cap"]:
                cap[x["path"]] = None
            if x["lens"]:
                d["lens"][x["path"]] = x["lens"]
        d["hot"], d["cap"] = list(hot), list(cap)
        _write(d)


def ready():
    """What there is enough of: {"hot": [paths], "lens": [([camera, lens, focal, tag, stop], [paths])], "cap": [paths]}."""
    with _LOCK:
        d = _read()
    here = lambda ps: [p for p in ps if os.path.isfile(p)]  # noqa: E731
    by = {}
    for p, g in d["lens"].items():
        by.setdefault(tuple(g), []).append(p)
    near = {}                                                    # zoom positions close to each other count together
    for camera, lens, focal, tag, _f in by:
        near.setdefault((camera, lens, tag), []).append(focal)
    near = {k: HT.zooms(v) for k, v in near.items()}
    joined = {}
    for (camera, lens, focal, tag, f), ps in by.items():
        joined.setdefault((camera, lens, near[camera, lens, tag][focal], tag, f), []).extend(ps)
    by = joined
    hot = here(d["hot"])
    lens = [(list(g), ps) for g, ps in ((g, here(ps)) for g, ps in sorted(by.items(), key=str)) if len(ps) >= HS.LEAST]
    return {"hot": hot if len(hot) >= ENOUGH_HOT else [], "lens": lens, "cap": here(d["cap"])}


def words(r=None):
    """That in one line, or ""."""
    r = r or ready()
    out, lenses = [], {}
    for (_camera, lens, focal, tag, f), ps in r["lens"]:
        lenses.setdefault(f"{lens}, {focal} mm, {LN.filter_name(tag)}", []).append((f"f/{f:g}" if f else "an aperture that wasn't recorded") + f" ({len(ps)})")
    for name, stops in lenses.items():
        out.append(f"{name}: photos at {', '.join(stops)}")
    if r["hot"]:
        out.append(f"hot-pixel map: {len(r['hot'])} new photos")
    if r["cap"]:
        n = len(r["cap"])
        out.append(f"light leaks: {n} photo{'s' if n != 1 else ''} that look{'' if n != 1 else 's'} taken with the lens cap on")
    return "; ".join(out)


def done(kind, paths):
    """These are used now, or were passed on."""
    with _LOCK:
        d = _read()
        gone = {str(p) for p in paths}
        if kind == "lens":
            d["lens"] = {p: g for p, g in d["lens"].items() if p not in gone}
        else:
            d[kind] = [p for p in d[kind] if p not in gone]
        if kind != "hot":                                        # (the hot-pixel map keeps its own list)
            for p in gone:
                try:
                    d["used"].append(_id(p))
                except OSError:
                    pass
        _write(d)


def forget():
    """Drop what is waiting, for good."""
    r = ready()
    for kind, ps in (("cap", r["cap"]), *(("lens", ps) for _g, ps in r["lens"]), ("hot", r["hot"])):
        done(kind, ps)


def renamed(new):
    """Photos have other names now; new(path) gives it, or None."""
    with _LOCK:
        d = _read()
        if not any(new(p) for p in [*d["hot"], *d["cap"], *d["lens"]]):
            return
        for k in ("hot", "cap"):
            d[k] = [str(new(p) or p) for p in d[k]]
        d["lens"] = {str(new(p) or p): g for p, g in d["lens"].items()}
        _write(d)


def train_lenses(lens, progress=None, stop=None):
    """Learn from the photos of ready()["lens"], together with what the flat fields in use already know. Makes
    new flat fields; the old ones stay. Returns ([info], [error text])."""
    import ir_lens as L
    made, failed, k, n = [], [], 0, sum(len(ps) for _g, ps in lens)
    for (_camera, _lens, focal, tag, f), paths in lens:
        shots = []
        for s in HT.each(HT.look_ordinary, paths, stop):
            shots.append(s)
            k += 1
            if progress:
                progress(k, n)
        if stop is not None and stop.is_set():
            break
        try:
            good = [s for s in shots if not s["problem"]]
            if len(good) < HS.LEAST:
                done("lens", [s["path"] for s in shots if s["problem"]])
                continue
            meta = dict(good[0]["meta"], fnumber=f or None, focal=float(focal))
            prof = HS.learn([s["slopes"] for s in good], LN.focal35(meta))["profile"]
            old, count = _best_flat(meta, tag), len(good)
            was = LN.load_flat(old[0]) if old and old[1].get("learned") else None
            if was is not None:
                had = max(1, int(old[1].get("photos") or HS.LEAST))
                prof, count = (had * HS.profile_of(was) + count * prof) / (had + count), had + count
            shape = max((s["shape"] for s in good), key=lambda x: x[1])
            g = {"camera": meta.get("camera"), "lens": meta.get("lens") or "", "focal": round(float(meta["focal"])), "tag": tag}
            name = HT.flat_name(g, f, {x for x, _i in LN.flats()}, "learned")
            made.append(LN.keep_flat(name, L.flat_of(prof, shape), meta, tag, [s["path"] for s in good], shape,
                                     learned=True, photos=count, trained=len(good)))
            done("lens", paths)
        except Exception as e:
            core.alog(f"Training a lens failed: {e}", "error", exc=True)
            failed.append(plain_reason(e, paths[0]))
    return made, failed
