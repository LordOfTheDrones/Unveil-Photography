"""What the Clean tab says about each photo, in plain words, from the lines the cleaning itself writes. No GUI."""
from __future__ import annotations

import re

DOING = {"reading": "Reading the photo", "hot pixels": "Looking for hot pixels", "colours": "Making the colours",
         "noise": "Reducing noise", "saving": "Saving", "frames": "Cleaning the frames"}
NOTES = ("Hotspot:", "Light leak:", "No hot-pixel map", "Skipping ", "Skipped this set", "Nothing to clean", "No photos or videos",
         "Can train the maps:", "Blur check", "Error:", "Queue error:", "Hotspots and light leaks couldn't")
_REPAIRED = re.compile(r"repaired (\d+) (?:hot )?pixels( in (\d+) frames)?(.*?) -> (.*)$")


def doing(what):
    """What is being done to a photo right now."""
    return DOING.get(what, "Working")


def result(text, ok):
    """What was done to a photo, or why it couldn't be: one short line. text: what cleaning wrote about it."""
    lines = [x.strip() for x in str(text or "").replace("\r", "\n").splitlines() if x.strip()]
    if not ok:
        for line in reversed(lines):
            m = re.search(r"(?:skipped|failed) \((.*)\)$", line)
            if m:
                return _sentence(m[1])
        return "It couldn't be cleaned: see the full log"
    out = []
    for line in lines:
        if "no hot pixels found" in line:
            out.append("No hot pixels, copied as it is")
        m = _REPAIRED.search(line)
        if m:
            n = int(m[1])
            out.append((f"{n} hot pixel{'s' if n != 1 else ''} repaired" if n else "No hot pixels")
                       + (f" in {m[3]} frames" if m[3] else ""))
            out += [x.strip() for x in m[4].split(", ") if x.strip()]
            if "no audio" in m[5]:
                out.append("without sound")
        if "without sound" in line:
            out.append("without sound")
    if any("using per-image detection" in x for x in lines):
        out.append("no hot-pixel map for this camera")
    return _sentence(", ".join(dict.fromkeys(out))) or "Cleaned"


def _sentence(text):
    return text[:1].upper() + text[1:]


def is_note(line):
    """Is this line of the log worth showing above the photos?"""
    return str(line).strip().startswith(NOTES)


def took(seconds):
    s = float(seconds or 0)
    return f"{s:.1f} s" if s < 10 else f"{s:.0f} s" if s < 90 else f"{s / 60:.0f} min"
