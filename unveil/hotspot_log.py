"""What the hotspot check measured and which corrections photos got, kept in the data folder
(logs/hotspots.jsonl), and the report made from it to send to someone. No GUI here.

Photos are named without their folder; when a photo was taken is kept too, so that a copy with another
name can be recognised."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from . import core

MOST = 2_000_000                  # bytes; the oldest go first
_LOCK = threading.Lock()
RGB = ("red", "green", "blue")


def file():
    return core.data_dir() / "logs" / "hotspots.jsonl"


def add(kind, **what):
    """Keep one thing that was done. Never gets in the way of the work itself."""
    try:
        line = json.dumps({"what": kind, "when": time.strftime("%Y-%m-%d %H:%M:%S"), "version": core.VERSION, **what},
                          default=_plain, ensure_ascii=False)
        with _LOCK:
            f = file()
            f.parent.mkdir(parents=True, exist_ok=True)
            if f.is_file() and f.stat().st_size > MOST:
                keep = f.read_text(encoding="utf-8", errors="replace")[-MOST // 2:].split("\n", 1)[-1]
                f.write_text(keep, encoding="utf-8", newline="\n")
            with open(f, "a", encoding="utf-8", newline="\n") as out:
                out.write(line + "\n")
    except Exception as e:
        core.alog(f"Hotspot log not written: {e}", "warning")


def _plain(v):
    return v.tolist() if hasattr(v, "tolist") else str(v)


def entries():
    out = []
    try:
        for line in file().read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict) and d.get("what") in _WORDS:
                out.append(d)
    except OSError:
        pass
    return out


# ------------------------------------------------------------------ what is kept
def about(path, meta):
    m = meta or {}
    try:
        size = Path(path).stat().st_size
    except OSError:
        size = None
    return {"photo": Path(path).name, "bytes": size, **{k: m.get(k) for k in (
        "taken", "camera", "lens", "lens_range", "focal", "fnumber", "iso", "exposure")}}


def _shape(light):
    """Light by distance from the middle, percent of that two thirds out: one list for each colour."""
    import numpy as np
    import ir_hotspot as HS
    p = HS.profile(light)[0]
    return _percent(p - np.median(p[24:30], axis=0))


def _percent(p):
    import numpy as np
    return {c: [round(float(v), 1) for v in 100 * np.exp(p[:, i])] for i, c in enumerate(RGB)}


def _result(m):
    return m and {k: m[k] for k in ("strength", "bright", "colour", "rgb", "size", "apart", "one_sided") if k in m}


def checked(shots, groups, learned=False):
    """The check for a hotspot, or what was learned from ordinary photos: every photo by itself, and what
    came of them together."""
    from . import hotspots as HT
    verdict, remarks = (HT.learn_verdict, HT.learn_remarks) if learned else (HT.verdict, HT.remarks)
    add("learn" if learned else "check", photos=[dict(about(s["path"], s["meta"]), filter=s["tag"], left_out=s["problem"],
                              overexposed=s.get("white"), uneven=s.get("rough"), alone=_result(s.get("alone")),
                              light=_shape(s["light"]) if s["light"] is not None else None) for s in shots],
        lenses=[{"title": g["title"], "filter": g["tag"], "verdict": verdict(g), "remarks": remarks(g),
                 "apertures": [{"f": r["f"], "photos": [Path(p).name for p in r["paths"]], "result": _result(r["result"]),
                                "light": _percent(r["result"]["profile"]) if r["result"] and learned else None}
                               for r in g["rows"]]} for g in groups])


def leaks(shots, cameras):
    """The check for light leaks."""
    from . import leaks as LS
    add("leak", photos=[dict(about(s["path"], s["meta"]), left_out=s["problem"], found=s["found"]) for s in shots],
        cameras=[{"camera": c["camera"], "where": c["where"], "verdict": LS.verdict(c), "remarks": LS.remarks(c)} for c in cameras])


def flat_made(info, paths, fmap):
    add("flat", info=info, photos=[Path(p).name for p in paths], light=_shape(fmap))


def found(path, meta, got):
    """Develop's Find hotspot."""
    add("find", **about(path, meta), result=got)


def corrected(path, meta, params, words, before, after):
    """A photo was developed at full size with a correction. before, after: the picture without and with it."""
    try:
        import ir_hotspot as HS
        from . import lenses as LN
        light = [_shape(HS.light_in(x)[0]) for x in (before, after)]
        add("corrected", **about(path, meta), filter=LN.tag_of(path),
            settings={k: params.get(k) for k in ("flat", "flat_auto", "flat_strength", "hot_size", "hot_bright", "hot_blue",
                                                 "hot_green", "lens_on", "lens_vig", "mono_raw")},
            automatic=words, before=light[0], after=light[1])
    except Exception as e:
        core.alog(f"Hotspot log not written: {e}", "warning")


def is_corrected(params):
    return any(params.get(k) for k in ("flat", "flat_auto", "hot_bright", "hot_blue", "hot_green"))


# ------------------------------------------------------------------ the report
def _middle(light):
    """The middle against two thirds of the way out, in words."""
    return ", ".join(f"{c} {sum(light[c][:4]) / 4 - 100:+.0f}%" for c in RGB)


def _check_words(d):
    out = []
    for g in d["lenses"]:
        out += [g["title"], f"  {g['verdict']}"] + ([f"  {g['remarks']}"] if g["remarks"] else [])
        for r in g["apertures"]:
            m = r["result"]
            out.append(f"  f/{r['f']:g}: " + (f"{len(r['photos'])} measured, {m['bright']:.0f}% brighter, colour {m['colour']:.0f}%"
                                              if m else "nothing to measure"))
    out.append("  Each photo by itself:")
    for p in d["photos"]:
        m = p["alone"]
        out.append(f"    {_photo(p)}: " + (f"left out, {p['left_out']}" if p["left_out"] else "measured")
                   + (f" ({m['bright']:.0f}% brighter, colour {m['colour']:.0f}%)" if m else ""))
    return out


def _leak_words(d):
    out = []
    for c in d["cameras"]:
        out += [c["camera"], f"  {c['verdict']}"] + ([f"  {c['remarks']}"] if c["remarks"] else [])
    out.append("  Each photo by itself:")
    for p in d["photos"]:
        m, e = p["found"], p.get("exposure")
        out.append(f"    {_photo(p)}, {p.get('focal') or 0:g} mm" + (f", {e:.3g} s: " if e else ": ")
                   + (f"left out, {p['left_out']}" if p["left_out"] else
                      f"{m['level']:.2f}% of full brightness, red {m['red']:.2f} and blue {m['blue']:.2f} of green"))
    return out


def _photo(d):
    bits = [f"f/{d['fnumber']:g}" if d.get("fnumber") else "", f"ISO {d['iso']:g}" if d.get("iso") else "", d.get("taken") or ""]
    return f"{d['photo']} ({', '.join(b for b in bits if b)})"


def _flat_words(d):
    side = d["info"].get("one_sided") or 0
    made_of = f"improved from {d['info']['improved']}" if d["info"].get("improved") else f"from {', '.join(d['photos'])}"
    return [f"{d['info'].get('name')}, {made_of}", f"  Middle against the outer part: {_middle(d['light'])}"] + (
        [f"  The light came from one side ({side:.0f}%), which was evened out"] if side > _side_limit() else [])


def _side_limit():
    import ir_hotspot as HS
    return HS.ONE_SIDED


def _found_words(d):
    g = d["result"]
    if g and g.get("flat"):
        return [_photo(d), f"  This lens's own flat field; this photo shows {g['flat']}% of its colour"]
    return [_photo(d), f"  Size {g['size']}%, colour {g['blue']}%, green {g['green']}%" if g else "  No clear hotspot found"]


def _corrected_words(d):
    s = d["settings"]
    if s["flat_auto"]:
        used = f"Automatic: {d['automatic']}"
    else:
        used = f"Flat field: {s['flat'] or 'none'}"
    out = [_photo(d), f"  {used}, strength {s['flat_strength']:g}%"]
    if s["hot_bright"] or s["hot_blue"] or s["hot_green"]:
        out.append(f"  By hand: size {s['hot_size']:g}%, brightness {s['hot_bright']:g}%, colour {s['hot_blue']:g}%, "
                   f"green {s['hot_green']:g}%")
    return out + [f"  Middle against the outer part, before: {_middle(d['before'])}", f"  After: {_middle(d['after'])}"]


_WORDS = {"check": ("Check for a hotspot", _check_words), "learn": ("Learned from ordinary photos", _check_words),
          "flat": ("Flat field made", _flat_words), "leak": ("Check for light leaks", _leak_words),
          "find": ("Find hotspot", _found_words), "corrected": ("Photo developed with a correction", _corrected_words)}


def report():
    """The report as text, the newest first, or "" when there is nothing to tell."""
    es = entries()[::-1]
    if not es:
        return ""
    out = [f"Unveil {core.VERSION} hotspot report, {time.strftime('%Y-%m-%d %H:%M')}",
           "Photo names, camera settings and measurements. No pictures, and no folder names.", ""]
    for d in es:
        title, words = _WORDS[d["what"]]
        out.append(f"{d.get('when', '')}  {title}")
        try:
            out += ["  " + w for w in words(d)]
        except (KeyError, TypeError, ValueError, AttributeError):
            out.append("  (see the measurements below)")
        out.append("")
    out += ["Measurements, for a program to read", *(json.dumps(d, ensure_ascii=False) for d in es)]
    return "\n".join(out) + "\n"
