"""Checking a lens for an infrared hotspot from photos of a plain target, and making flat fields for
all its apertures at once (no GUI; the measuring itself is engine/ir_hotspot.py)."""
from __future__ import annotations

import math
import os
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import ir_hotspot as HS
from ir_files import plain_reason

from . import core
from . import lenses as LN
from . import library as LB

WORDS = HS.WORDS
COLOURS = ("red", "green", "blue")


def look(path):
    """What there is to know about one test shot."""
    s = {"path": str(path), "meta": {}, "tag": "", "light": None, "problem": ""}
    try:
        s["meta"] = LN.meta_for(path)
        s["tag"] = LB.tags().get(path)
        light, white = HS.light_of(path)
        prof, rough = HS.profile(light)
        s["problem"] = HS.problem(light, white, rough)
        s.update(light=light, white=round(white, 4), rough=round(rough, 3), alone=HS.measure(prof, LN.focal35(s["meta"])))
    except Exception as e:
        core.alog(f"Hotspot check: {path}: {e}", "warning", exc=True)
        s["problem"] = plain_reason(e, path)
    return s


def look_ordinary(path, untagged=""):
    """What an ordinary photo says about its lens, for learning."""
    s = {"path": str(path), "meta": {}, "tag": "", "light": None, "problem": ""}
    try:
        s["meta"] = LN.meta_for(path)
        s["tag"] = LB.tags().get(path)
        img, s["shape"] = LN.small_photo(path, s["tag"] or untagged)
        light, white = HS.light_in(img)
        s["slopes"] = HS.slopes(light, zlib.crc32(Path(path).name.encode()))
        s["white"] = round(white, 4)
        if s["slopes"] is None:
            s["problem"] = "too dark or too bright to learn from"
    except Exception as e:
        core.alog(f"Learning a lens: {path}: {e}", "warning", exc=True)
        s["problem"] = plain_reason(e, path)
    return s


def full_stop(f):
    """The full stop nearest to an f-number, as it is written on lenses."""
    return min((1.0, 1.4, 2.0, 2.8, 4.0, 5.6, 8.0, 11.0, 16.0, 22.0, 32.0, 45.0), key=lambda x: abs(math.log(x / f))) if f else 0.0


ZOOM = 1.2                        # zoom positions this close (as a factor) are learned together, and one flat field fits them


def zooms(focals):
    """{focal length: the one that stands for it and those near it}. 0 is one that wasn't recorded."""
    out, run = {}, []
    for f in [*sorted({x for x in focals if x}), None]:
        if run and (f is None or f > ZOOM * run[0]):
            mid = math.sqrt(run[0] * run[-1])
            fits = max(abs(math.log(x / round(mid))) for x in (run[0], run[-1])) < 0.095         # (lenses.choose_flat: 0.1)
            out.update(dict.fromkeys(run, round(mid) if fits else round(mid, 1)))
            run = []
        run.append(f)
    return {0: 0, **out}


def _learn(good, meta):
    """The result of a row of ordinary photos; None and why not when there are too few."""
    if len(good) < HS.LEAST:
        return None, f"{HS.LEAST - len(good)} more needed"
    return HS.learn([s["slopes"] for s in good], LN.focal35(meta)), ""


def _span(at, focal):
    """The zoom positions in a group: "18-20 mm"."""
    every = {round(float(s["meta"].get("focal") or 0)) for ss in at.values() for s in ss}
    return f"{min(every)}-{max(every)} mm" if len(every) > 1 else f"{focal} mm"


def groups(shots, untagged="", learn=False):
    """The shots by camera, lens, focal length and filter, each with a row per aperture from the widest:
    [{"title", "camera", "lens", "focal", "tag", "rows": [{"f", "paths", "bad": {path: why}, "result" or None}]}].
    untagged: the filter tag to take for photos that have none. learn: the shots are ordinary photos
    (look_ordinary); they are put together by full stops, and "few" says how many more a row needs."""
    by, near = {}, {}
    focal_of = lambda m: round(float(m.get("focal") or 0))  # noqa: E731
    set_of = lambda s: (s["meta"].get("camera") or "", LN.lens_id(s["meta"]), s["tag"] or untagged)  # noqa: E731
    if learn:
        for s in shots:
            near.setdefault(set_of(s), []).append(focal_of(s["meta"]))
        near = {k: zooms(v) for k, v in near.items()}
    for s in shots:
        m = s["meta"]
        focal = focal_of(m)
        key = (m.get("camera") or "", LN.lens_id(m), near[set_of(s)][focal] if learn else focal, s["tag"] or untagged)
        by.setdefault(key, {}).setdefault(
            full_stop(m.get("fnumber")) if learn else round(float(m.get("fnumber") or 0), 1), []).append(s)
    out = []
    for (camera, _lens, focal, tag), at in sorted(by.items()):
        m = next(iter(at.values()))[0]["meta"]
        lens = m.get("lens") or ("%g-%g mm lens" % tuple(m["lens_range"][:2]) if m.get("lens_range") else "")
        g = {"camera": camera, "lens": lens, "focal": focal, "tag": tag, "rows": [], "title": ", ".join(
            x for x in (lens or "Lens not recorded", _span(at, focal) if focal else "",
                        LN.filter_name(tag) or "filter not tagged") if x)}
        rows = [(f, ss, [s for s in ss if not s["problem"]]) for f, ss in sorted(at.items())]
        if learn and not focal and LN.is_zoom(m):          # nothing could use what they teach
            g["odd"] = [s["path"] for ss in at.values() for s in ss]
            learned = [(None, "Zoom position missing")] * len(rows)
        else:
            learned = list(each(lambda r: _learn(r[2], m), rows)) if learn else []
        for k, (f, ss, good) in enumerate(rows):
            if learn:
                res, few = learned[k]
            else:
                res, few = HS.together([s["light"] for s in good], LN.focal35(m)) if good else None, ""
            g["rows"].append({"f": f, "paths": [s["path"] for s in good], "result": res,
                              "bad": {s["path"]: s["problem"] for s in ss if s["problem"]},
                              "marks": not learn and any(s["rough"] > HS.MARKS for s in good), "few": few,
                              "meta": dict(good[0]["meta"], fnumber=f, **({"focal": float(focal)} if learn and focal else {})) if good else {},
                              "shape": max((s["shape"] for s in good), key=lambda x: x[1]) if learn and good else None})
        if learn:
            rows = [r for r in g["rows"] if r["result"] and r["f"]]
            for r, res in zip(rows, HS.join([(r["f"], r["result"], len(r["paths"])) for r in rows], LN.focal35(m))):
                r["result"] = res
        found = [(r["f"], r["result"]) for r in g["rows"] if r["result"] and r["f"]]
        for f, res in HS.across(found):
            next(r for r in g["rows"] if r["f"] == f)["result"] = res
        out.append(g)
    return out


def measured(g):
    return [r for r in g["rows"] if r["result"]]


def verdict(g):
    """In a sentence or two, whether there is a hotspot and from which aperture."""
    rows = measured(g)
    if not rows:
        return "None of these photos can be measured. " + (
            "They need to show a plain, evenly lit target." if any("plain" in w for r in g["rows"] for w in r["bad"].values())
            else "Take them again with another exposure.")
    names = [f"f/{r['f']:g}" if r["f"] else "an aperture that wasn't recorded" for r in rows]
    span = names[0] if len(rows) == 1 else f"{names[0]} to {names[-1]}"
    level = [HS.level(r["result"]["strength"]) for r in rows]
    if not any(level):
        return f"No hotspot found at {span}." + ("" if rows[-1]["f"] >= 11 or not rows[-1]["f"] else
                                                " Hotspots show most at small apertures, so check f/16 too.")
    if HS.same_everywhere([(r["f"], r["result"]) for r in rows if r["f"]]):
        return ("The middle is about as much brighter at every aperture. That is more likely the light on the target "
                "than the lens: try another target, or an overcast sky.")
    first = next(i for i, v in enumerate(level) if v and all(level[i:])) if level[-1] else level.index(max(level))
    worst = max(range(len(rows)), key=lambda i: rows[i]["result"]["strength"])
    res = rows[worst]["result"]
    what = [f"is {res['bright']:.0f}% brighter"] if res["bright"] >= 1 else []
    if res["colour"] >= HS.FAINT:
        c = sorted(range(3), key=lambda i: res["rgb"][i])
        what.append(f"has {res['colour']:.0f}% more {COLOURS[c[2]]} than {COLOURS[c[0]]}")
    if len(rows) > 1 and not first and all(level):        # where it starts isn't in these photos
        out = f"{WORDS[max(level)]} hotspot at every aperture measured, {names[0]} to {names[-1]}, strongest at {names[worst]}"
    elif len(rows) > 1 and worst != first:
        out = f"Hotspot from {names[first]} ({WORDS[level[first]].lower()}), strongest at {names[worst]}"
    else:
        out = f"{WORDS[max(level)]} hotspot {'at' if len(rows) == 1 else 'from'} {names[first]}"
    out += f": the middle {' and '.join(what)}."
    if first and not any(level[:first]):
        out += f" None at {names[0]}." if first == 1 else f" None at {names[0]} to {names[first - 1]}."
    return out


def remarks(g):
    """What to know about how well this could be measured, or ''."""
    out, rows = [], measured(g)
    if any(r["result"]["apart"] > HS.CLEAR for r in rows):
        out.append("The photos of one aperture differ from each other, so the light was probably uneven.")
    if any(r["result"]["one_sided"] > HS.ONE_SIDED for r in rows):
        out.append("The light came from one side. Flat fields are made without that, but a lamp can also make the "
                   "middle brighter, so an overcast sky gives better ones.")
    if any(r["marks"] for r in rows):
        out.append("The target has marks or shadows, which makes Brighter less certain. Colour is more reliable.")
    if any(Path(p).suffix.lower() in (".jpg", ".jpeg") for r in rows for p in r["paths"]):
        out.append("RAW photos measure better: the camera has already changed a JPEG's brightness.")
    if rows and all(len(r["paths"]) < 3 for r in rows):
        out.append("Three photos of each aperture are more reliable.")
    return " ".join(out)


def odd_ones(gs):
    """The photos of zoom lenses that don't say their zoom position."""
    return [p for g in gs for p in g.get("odd") or ()]


def odd_words(gs):
    """That in words, or ""."""
    out = []
    for g in gs:
        if g.get("odd"):
            n = len(g["odd"])
            miss = "zoom position or aperture" if not any(r["f"] for r in g["rows"]) else "zoom position"
            out.append(f"{n} photo{'s' if n != 1 else ''} set to {g['lens'] or 'a zoom lens'} "
                       f"({LN.filter_name(g['tag']) or 'filter not tagged'}) {'have' if n != 1 else 'has'} no {miss} recorded")
    return "; ".join(out) + (". This is a zoom lens, so they may have been taken with another one. They are left out until "
                             "you set their lens or zoom position." if out else "")


def learn_verdict(g):
    """What was learned about a lens, in a sentence or two."""
    if g.get("odd"):
        return odd_words([g])
    rows = measured(g)
    if not rows:
        return f"Too few photos to learn from: at least {HS.LEAST} at about the same aperture are needed."
    worst = max(rows, key=lambda r: r["result"]["strength"])
    res, level = worst["result"], HS.level(worst["result"]["strength"])
    name = lambda r: f"f/{r['f']:g}" if r["f"] else "an aperture that wasn't recorded"
    if not level:
        return f"Learned {_list([name(r) for r in rows])}. No hotspot to speak of, only the lens's darker corners."
    if rows[-1]["f"] and rows[-1]["f"] < 2.8 and max(r["result"]["colour"] for r in rows) < HS.FAINT:
        return (f"Learned {_list([name(r) for r in rows])}. The middle is brighter there, but that is probably only the "
                "lens's darker corners, because the colours don't change.")
    return (f"Learned {_list([name(r) for r in rows])}. {WORDS[level]} hotspot at {name(worst)}: the middle is about "
            f"{res['bright']:.0f}% brighter, and red, green and blue differ by {res['colour']:.0f}%.")


def _list(names):
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def learn_remarks(g):
    out, rows = [], measured(g)
    few = [f"f/{r['f']:g} ({r['few']})" for r in g["rows"] if r["few"] and r["f"]]
    if few:
        out.append(f"Too few photos at {_list(few)}.")
    if rows and rows[-1]["f"] and rows[-1]["f"] < 2.8 and HS.level(rows[-1]["result"]["bright"]):
        out.append("Wide open, a lens's dark corners can look like a hotspot. Learn from photos at f/4 or smaller too, "
                   "to tell them apart.")
    if any(r["result"]["apart"] > HS.CLEAR for r in rows):
        out.append("The photos don't agree well yet: more of them, and more different ones, make this better.")
    if rows:
        out.append("Colour is more reliable than Brighter, because the middle of a photo is often where its bright subject is.")
    return " ".join(out)


def can_make(gs):
    """[(group, row)] that flat fields can be made from."""
    return [(g, r) for g in gs for r in measured(g)]


def flat_name(g, f, taken=(), how=""):
    base = " ".join(x for x in (g["lens"] or g["camera"], f"{g['focal']}mm" if g["focal"] else "",
                                LN.filter_name(g["tag"]), f"f{f:g}" if f else "", how) if x)
    name, k = base, 1
    while name in taken:                       # edits may use the one of that name: it stays as it is
        k += 1
        name = f"{base} ({k})"
    return name


def make_flats(gs, progress=None, stop=None):
    """A flat field for every aperture. Returns ([info], [error text])."""
    todo, made, failed = can_make(gs), [], []
    n, k = sum(len(r["paths"]) for _g, r in todo), 0
    for g, r in todo:
        if stop is not None and stop.is_set():
            break

        def step(i, _n, _name, k=k):
            if progress:
                progress(k + i, n)
        try:
            name = flat_name(g, r["f"], {x for x, _i in LN.flats()}, "learned" if "profile" in r["result"] else "")
            if "profile" in r["result"]:
                import ir_lens as L
                fmap = L.flat_of(r["result"]["profile"], r["shape"])
                made.append(LN.keep_flat(name, fmap, r["meta"], g["tag"], r["paths"], r["shape"], learned=True))
            else:
                made.append(LN.make_flat(name, r["paths"], step, g["tag"]))
        except Exception as e:
            core.alog(f"Flat field failed: {e}", "error", exc=True)
            failed.append(plain_reason(e, r["paths"][0]))
        k += len(r["paths"])
    return made, failed


def to_improve():
    """The flat fields that improve_flats would make better, by lens: [[(name, info)]], each from the widest
    aperture. The newest of every aperture, unless that is an improved one already."""
    by = {}
    for name, i in LN.flats():
        if i.get("fnumber") and i.get("focal") and (LN.lens_id(i) or i.get("camera")):
            key = (i.get("camera") or "", LN.lens_id(i), round(float(i["focal"])), i.get("filter") or "")
            at = by.setdefault(key, {})
            f = round(float(i["fnumber"]), 1)
            if f not in at or (i.get("stamp") or 0, str(i.get("made"))) >= (at[f][1].get("stamp") or 0, str(at[f][1].get("made"))):
                at[f] = (name, i)
    sets = [[at[f] for f in sorted(at)] for at in by.values()]
    return [s for s in sets if not all(i.get("improved") for _n, i in s)]


def improve_flats():
    """Make better versions of the flat fields there are, without their photos. Those stay as they are,
    for the edits that use them. Returns ([info], [error text])."""
    import ir_lens as L
    made, failed = [], []
    for s in to_improve():
        try:
            maps = [LN.load_flat(n) for n, _i in s]
            if any(m is None for m in maps):
                s, maps = [x for x, m in zip(s, maps) if m is not None], [m for m in maps if m is not None]
            for (name, i), p in zip(s, HS.improved([float(i["fnumber"]) for _n, i in s], maps)):
                if i.get("improved"):
                    continue
                size = i.get("size") or [3, 2]
                base, k, taken = f"{name} improved", 1, {n for n, _i in LN.flats()}
                new = base
                while new in taken:
                    k += 1
                    new = f"{base} ({k})"
                more = {x: i[x] for x in ("learned", "one_sided") if x in i}
                made.append(LN.keep_flat(new, L.flat_of(p, (size[1], size[0])), i, i.get("filter") or "", [],
                                         (size[1], size[0]), **more, improved=name, photos=i.get("photos") or 0))
        except Exception as e:
            core.alog(f"Improving flat fields failed: {e}", "error", exc=True)
            failed.append(plain_reason(e, s[0][0] if s else ""))
    return made, failed


def each(fn, items, stop=None, workers=0):
    """fn of every item, several at a time, in their order, as they are done. Ends early on stop."""
    items = list(items)
    n = workers or max(1, min(4, os.cpu_count() or 1))
    with ThreadPoolExecutor(n) as ex:
        stopped = object()
        waiting = [ex.submit(lambda x=x: stopped if stop is not None and stop.is_set() else fn(x)) for x in items]
        try:
            for w in waiting:
                got = w.result()
                if got is stopped:
                    return
                yield got
        finally:
            for w in waiting:
                w.cancel()
