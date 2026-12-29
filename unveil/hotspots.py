"""Checking a lens for an infrared hotspot from photos of a plain target, and making flat fields for
all its apertures at once (no GUI; the measuring itself is engine/ir_hotspot.py)."""
from __future__ import annotations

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


def groups(shots, untagged=""):
    """The shots by camera, lens, focal length and filter, each with a row per aperture from the widest:
    [{"title", "camera", "lens", "focal", "tag", "rows": [{"f", "paths", "bad": {path: why}, "result" or None}]}].
    untagged: the filter tag to take for photos that have none."""
    by = {}
    for s in shots:
        m = s["meta"]
        key = (m.get("camera") or "", LN.lens_id(m), round(float(m.get("focal") or 0)), s["tag"] or untagged)
        by.setdefault(key, {}).setdefault(round(float(m.get("fnumber") or 0), 1), []).append(s)
    out = []
    for (camera, _lens, focal, tag), at in sorted(by.items()):
        m = next(iter(at.values()))[0]["meta"]
        lens = m.get("lens") or ("%g-%g mm lens" % tuple(m["lens_range"][:2]) if m.get("lens_range") else "")
        g = {"camera": camera, "lens": lens, "focal": focal, "tag": tag, "rows": [], "title": ", ".join(
            x for x in (lens or "Lens not recorded", f"{focal} mm" if focal else "",
                        LN.filter_name(tag) or "filter not tagged") if x)}
        for f, ss in sorted(at.items()):
            good = [s for s in ss if not s["problem"]]
            res = HS.together([s["light"] for s in good], LN.focal35(m)) if good else None
            g["rows"].append({"f": f, "paths": [s["path"] for s in good], "result": res,
                              "bad": {s["path"]: s["problem"] for s in ss if s["problem"]},
                              "marks": any(s["rough"] > HS.MARKS for s in good)})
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
    if any(r["marks"] for r in rows):
        out.append("The target has marks or shadows, which makes Brighter less certain. Colour is more reliable.")
    if any(Path(p).suffix.lower() in (".jpg", ".jpeg") for r in rows for p in r["paths"]):
        out.append("RAW photos measure better: the camera has already changed a JPEG's brightness.")
    if rows and all(len(r["paths"]) < 3 for r in rows):
        out.append("Three photos of each aperture are more reliable.")
    return " ".join(out)


def can_make(gs):
    """[(group, row)] that flat fields can be made from."""
    return [(g, r) for g in gs for r in measured(g)]


def flat_name(g, f, taken=()):
    base = " ".join(x for x in (g["lens"] or g["camera"], f"{g['focal']}mm" if g["focal"] else "",
                                LN.filter_name(g["tag"]), f"f{f:g}" if f else "") if x)
    name, k = base, 1
    while name in taken:                       # edits may use the one of that name: it stays as it is
        k += 1
        name = f"{base} ({k})"
    return name


def make_flats(gs, hotpixel_map=None, progress=None, stop=None):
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
            name = flat_name(g, r["f"], {x for x, _i in LN.flats()})
            made.append(LN.make_flat(name, r["paths"], hotpixel_map, step, g["tag"]))
        except Exception as e:
            core.alog(f"Flat field failed: {e}", "error", exc=True)
            failed.append(plain_reason(e, r["paths"][0]))
        k += len(r["paths"])
    return made, failed
