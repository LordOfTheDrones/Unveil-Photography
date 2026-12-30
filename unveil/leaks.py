"""Checking a camera for infrared light leaks from RAW photos taken with the lens cap on (no GUI; the
measuring itself is engine/ir_leak.py)."""
from __future__ import annotations

from pathlib import Path

import ir_leak as LK
from ir_files import plain_reason

from . import core
from . import lenses as LN

WORDS = ("None", "Faint", "Clear", "Strong")
ISO = 400                         # what the warning about long exposures is said for


def look(path):
    """What there is to know about one photo taken with the cap on."""
    s = {"path": str(path), "meta": {}, "picture": None, "found": None, "problem": ""}
    try:
        s["meta"] = LN.meta_for(path) or {}
        s["picture"], s["found"], s["problem"] = LK.look(path)
        seconds = s["meta"].get("exposure")
        if not s["problem"] and seconds and seconds < LK.SHORT:
            s["problem"] = f"{shutter(seconds)} is too short to show a leak, or this is an ordinary photo"
        elif not s["problem"] and s["found"]["level"] > 2 and s["found"]["detail"] > LK.ORDINARY:
            s["problem"] = "looks like an ordinary photo, not one with the lens cap on"
    except Exception as e:
        core.alog(f"Light leak check: {path}: {e}", "warning", exc=True)
        s["problem"] = plain_reason(e, path)
    return s


def cameras(shots):
    """[{camera, shots, where}]: the photos that could be measured, by camera and then by lens and zoom."""
    by = {}
    for s in shots:
        if not s["problem"]:
            by.setdefault(s["meta"].get("camera") or "Unknown camera", []).append(s)
    out = []
    for camera, mine in sorted(by.items()):
        mine.sort(key=lambda s: (s["meta"].get("lens") or "", s["meta"].get("focal") or 0, s["meta"].get("taken") or "", s["path"]))
        out.append({"camera": camera, "shots": mine, "where": LK.comes_in(
            [(s["picture"], s["found"]["level"], s["meta"].get("lens") or "", s["meta"].get("focal") or 0) for s in mine])})
    return out


def worst(c):
    return max(c["shots"], key=lambda s: s["found"]["level"])


def percent(v):
    return "below 0.1%" if v < 0.1 else f"{v:.1f}%" if v < 10 else f"{v:.0f}%"


_WHERE = {
    "lens": "It moves when the zoom or the lens changes, so it probably comes in through the front of the lens, past or "
            "through the lens cap. Is the cap seated properly? Such a leak can spoil dark frames, but not photos taken without the cap.",
    "body": "It stays in the same place, so it probably gets into the camera itself: at the lens mount, the viewfinder, "
            "the screen or a cover. Cover these one by one to find it.",
    "one": "To find out where it gets in, add photos taken at another zoom position or with another lens.",
    "unclear": "The photos differ too much to tell where it gets in. Take them again with the light and the camera in the "
               "same place, and change only the zoom or the lens."}


def verdict(c):
    """What was found for a camera, in a sentence or two."""
    s = worst(c)
    k = LK.level(s["found"]["level"])
    if not k:
        return "No light leak found: these photos are as black as they should be."
    return (f"{WORDS[k]} light leak: up to {percent(s['found']['level'])} of full brightness, in {Path(s['path']).name}. "
            + _WHERE[c["where"]])


def seconds(c):
    """How long an exposure takes to show the strongest leak clearly at ISO 400, in the same light. 0: not known."""
    best = 0.0
    for s in c["shots"]:
        m = s["meta"]
        if LK.level(s["found"]["level"]) and m.get("exposure") and m.get("iso"):
            best = max(best, s["found"]["level"] / (m["exposure"] * m["iso"] / ISO))
    return LK.CLEAR / best if best else 0.0


def remarks(c):
    s, out = worst(c), []
    if not LK.level(s["found"]["level"]):
        longest = max((s["meta"].get("exposure") or 0) for s in c["shots"])
        return ("" if longest >= 8 else "These exposures are short. Try 30 seconds at ISO 1600 or more, close to a bright light, "
                "to be sure.")
    if LK.infrared(s["found"]):
        out.append("The light is probably infrared: the sensor's red, green and blue see nearly the same amount of it.")
    t = seconds(c)
    if t:
        out.append(f"In the same light, a photo at ISO {ISO} shows it clearly after about "
                   + (f"{t:.0f} seconds." if t >= 1.5 else "a second." if t >= 0.7 else f"{t:.2g} seconds."))
    clean = sum(not LK.level(x["found"]["level"]) for x in c["shots"])
    if clean:
        out.append(f"{clean} photo{'s show' if clean != 1 else ' shows'} no leak.")
    return " ".join(out)


def shutter(e):
    return f"{e:g} s" if e >= 0.4 else f"1/{1 / e:.0f} s"


def camera_words(m):
    """The zoom position and aperture, and the exposure, of a photo."""
    lens = " ".join(x for x in (f"{m['focal']:g} mm" if m.get("focal") else "", f"f/{m['fnumber']:g}" if m.get("fnumber") else "") if x)
    e = m.get("exposure")
    shot = ", ".join(x for x in (shutter(e) if e else "",
                                 f"ISO {m['iso']:g}" if m.get("iso") else "") if x)
    return lens or "No lens", shot or "Not recorded"
