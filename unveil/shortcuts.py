"""Keyboard shortcuts (no GUI): what every key does, the user's own choices, and clashes.

A key is written the way Qt writes it in a file ("Ctrl+Shift+Z", "Del"); widgets.key_text
turns a key press into this form. Only the choices that differ from the defaults are kept
in the window state, so new defaults in a later version reach everyone who didn't change them.
"""
from __future__ import annotations

import re
from collections import namedtuple

from . import core

Action = namedtuple("Action", "id place name keys")

PLACES = {
    "library": "Library",
    "review": "Review",
    "develop": "Develop",
    "paint": "Develop, while painting or removing spots",
    "photo": "Zoom (Develop, Review and Combine)",
    "viewer": "Compare and full screen",
    "slideshow": "Slideshow",
    "hdr": "HDR view",
}
# places whose keys work at the same moment, so one key can't mean two things there
TOGETHER = {
    "library": {"library"}, "viewer": {"viewer"}, "slideshow": {"slideshow"}, "hdr": {"hdr"},
    "review": {"review", "photo"},
    "develop": {"develop", "paint", "photo"}, "paint": {"develop", "paint", "photo"},
    "photo": {"photo", "review", "develop", "paint"},
}


def _stars(place):
    return [Action(f"{place}.rate{n}", place, "No stars" if not n else f"{n} star{'s' if n > 1 else ''}", (str(n),))
            for n in range(6)] + [Action(f"{place}.reject", place, "Reject", ("R",))]


ACTIONS = [
    Action("library.compare", "library", "Compare the selected photos", ("C",)),
    Action("library.full_screen", "library", "Full screen", ("F11",)),
    Action("library.slideshow", "library", "Slideshow", ("Ctrl+L",)),
    Action("library.copy", "library", "Copy edit", ("Ctrl+Shift+C",)),
    Action("library.paste", "library", "Paste edit", ("Ctrl+Shift+V",)),
    Action("library.search", "library", "Search", ("Ctrl+F",)),
    Action("library.lens_filter", "library", "Lens and filter buttons", ("Ctrl+Shift+F",)),
    Action("library.filters_off", "library", "Show all photos for now, or what is chosen", ("Ctrl+Shift+L",)),
    Action("library.grid", "library", "Thumbnails", ("G",)),
    Action("library.one", "library", "One large photo", ("E",)),
    Action("library.few", "library", "Culling: a few photos side by side", ("X",)),
    Action("library.zoom", "library", "Large photos: switch between fit and 100%", ("Z",)),
    Action("library.larger", "library", "Larger photos, or zoom in", ("+", "=", "Ctrl++", "Ctrl+=")),
    Action("library.smaller", "library", "Smaller photos, or zoom out", ("-", "Ctrl+-")),
    Action("library.left", "library", "Show or hide the folders", ("F7",)),
    Action("library.right", "library", "Show or hide the panel on the right", ("F8",)),
    Action("library.keywords", "library", "Add keywords", ("Ctrl+K",)),
    Action("library.album", "library", "Add to album", ("Ctrl+B",)),
    Action("library.unalbum", "library", "Remove from the open album", ("Del",)),
    Action("library.stack", "library", "Stack the selected photos", ("Ctrl+G",)),
    Action("library.unstack", "library", "Take the selected photos' stacks apart", ("Ctrl+Shift+G",)),
    Action("library.open_stack", "library", "Open or close the stack", ("S",)),
    Action("library.open_stacks", "library", "Open or close all stacks", ("Shift+S",)),
    Action("library.stack_top", "library", "Put the photo on top of its stack", ("Ctrl+Shift+T",)),
    Action("library.rename", "library", "Rename photos", ("Ctrl+Shift+R",)),
    Action("library.map", "library", "Map or thumbnails", ("M",)),
    Action("library.people", "library", "People", ("P",)),
    Action("library.print", "library", "Print", ("Ctrl+P",)),
    Action("library.refresh", "library", "Refresh", ("Ctrl+R",)),
    *_stars("library"),
    *(Action(f"library.{c}", "library", f"{c.capitalize()} label", (f"F{i}",))
      for i, c in enumerate(("red", "yellow", "green", "blue", "purple"), 1)),

    Action("review.keep", "review", "Keep", ("K",)),
    Action("review.delete", "review", "Mark for deletion", ("D",)),
    Action("review.undecided", "review", "Undecided", ("U",)),

    Action("develop.look", "develop", "Look", ("L",)),
    Action("develop.adjust", "develop", "Adjust", ("E",)),
    Action("develop.crop", "develop", "Crop", ("C",)),
    Action("develop.retouch", "develop", "Retouch", ("S",)),
    Action("develop.masks", "develop", "Masks", ("M",)),
    Action("develop.history", "develop", "History", ("H",)),
    Action("develop.export", "develop", "Export", ("Ctrl+E",)),
    Action("develop.print", "develop", "Print", ("Ctrl+P",)),
    Action("develop.undo", "develop", "Undo", ("Ctrl+Z",)),
    Action("develop.redo", "develop", "Redo", ("Ctrl+Shift+Z", "Ctrl+Y")),
    Action("develop.copy", "develop", "Copy settings", ("Ctrl+Shift+C",)),
    Action("develop.paste", "develop", "Paste settings", ("Ctrl+Shift+V",)),
    Action("develop.pick", "develop", "Pick neutral", ("W",)),
    Action("develop.original", "develop", "Show the original while held down", ("\\",)),
    Action("develop.split", "develop", "Before / after", ("Y",)),
    Action("develop.split_left", "develop", "Move the before / after divider left", ("Shift+Left",)),
    Action("develop.split_right", "develop", "Move the before / after divider right", ("Shift+Right",)),
    Action("develop.clipping", "develop", "Clipping", ("J",)),
    Action("develop.previous", "develop", "Previous photo", ("Left",)),
    Action("develop.next", "develop", "Next photo", ("Right",)),
    Action("develop.filmstrip", "develop", "Show or hide the filmstrip", ("F6",)),
    Action("develop.full_screen", "develop", "Full screen", ("F11",)),

    Action("paint.smaller", "paint", "Smaller brush or spot", ("[",)),
    Action("paint.larger", "paint", "Larger brush or spot", ("]",)),
    Action("paint.erase", "paint", "Switch between painting and erasing", ("X",)),
    Action("paint.remove", "paint", "Remove the selected spot", ("Del", "Backspace")),

    Action("photo.fit", "photo", "Fit the whole photo", ("F", "Ctrl+F")),
    Action("photo.full", "photo", "100%", ("1", "Ctrl+1")),
    Action("photo.zoom_in", "photo", "Zoom in", ("+", "=", "Ctrl++", "Ctrl+=")),
    Action("photo.zoom_out", "photo", "Zoom out", ("-", "Ctrl+-")),

    Action("viewer.develop", "viewer", "Open in Develop", ("Return",)),
    Action("viewer.fit", "viewer", "Fit the whole photo", ("F",)),
    Action("viewer.toggle_zoom", "viewer", "Switch between fit and 100%", ("Z",)),
    Action("viewer.zoom_in", "viewer", "Zoom in", ("+", "=")),
    Action("viewer.zoom_out", "viewer", "Zoom out", ("-",)),
    Action("viewer.link", "viewer", "Link zoom", ("L",)),
    Action("viewer.previous", "viewer", "Previous photo", ("Left",)),
    Action("viewer.next", "viewer", "Next photo", ("Right",)),
    Action("viewer.drop", "viewer", "Take the photo out of the comparison", ("Del",)),
    Action("viewer.full_screen", "viewer", "Full screen on or off", ("F11",)),
    *_stars("viewer"),

    Action("slideshow.play", "slideshow", "Pause or go on", ("Space",)),
    Action("slideshow.previous", "slideshow", "Previous photo", ("Left",)),
    Action("slideshow.next", "slideshow", "Next photo", ("Right",)),
    Action("slideshow.names", "slideshow", "Show file names", ("N",)),
    Action("slideshow.full_screen", "slideshow", "Full screen on or off", ("F11",)),

    Action("hdr.on_off", "hdr", "With or without HDR", ("Space",)),
    Action("hdr.close", "hdr", "Close the HDR view", ("F11",)),
]
BY_ID = {a.id: a for a in ACTIONS}

# keys that belong to Windows or to the control in use; shown in the list, but not changeable
FIXED = [
    ("Esc", "End the tool in use, or close a window"),
    ("Tab, Shift+Tab", "Next or previous control"),
    ("Enter, Space", "Press the button in use"),
    ("Arrow keys", "Move between photos in the Library and Review, or change the control in use"),
    ("Ctrl+A", "Select every photo shown in the Library or Review"),
    ("Delete", "Remove the selected point of a curve"),
]
_NEVER = {"Esc": "it ends a tool or closes a window", "Tab": "it moves to the next control",
          "Backtab": "it moves to the previous control", "Shift+Backtab": "it moves to the previous control",
          "Alt+F4": "it closes the program"}
_GRID = {"Left", "Right", "Up", "Down", "Home", "End", "PgUp", "PgDown", "A"}
_SHOWN = {"Return": "Enter", "Del": "Delete", "Ins": "Insert", "PgUp": "Page Up", "PgDown": "Page Down"}


def _saved():
    """The user's own choices, {id: [keys]}, without anything a damaged file could hold."""
    d = core.load_state().get("shortcuts")
    if not isinstance(d, dict):
        return {}
    return {i: [k for k in ks if isinstance(k, str) and k] for i, ks in d.items()
            if isinstance(i, str) and isinstance(ks, list)}


def current():
    """{id: keys in use now}. The user's own keys come first: a default gives way to them."""
    saved, out = _saved(), {}
    used = {p: set() for p in PLACES}              # keys already spoken for, seen from each place

    def give(a, keys):
        out[a.id] = got = [k for k in dict.fromkeys(keys) if k not in used[a.place]]
        for p in TOGETHER[a.place]:
            used[p].update(got)
    for a in ACTIONS:
        if a.id in saved:
            give(a, saved[a.id])
    for a in ACTIONS:
        if a.id not in saved:
            give(a, a.keys)
    return {a.id: out[a.id] for a in ACTIONS}


def find(key, *places):
    """The id of what a key does in one of these places, or None."""
    if not key:
        return None
    return next((i for i, ks in current().items() if key in ks and BY_ID[i].place in places), None)


def changed(id_, now=None):
    return list(BY_ID[id_].keys) != (now or current())[id_]


def clashes(id_, keys):
    """[(key, action)] these keys would take away from other actions."""
    now, near = current(), TOGETHER[BY_ID[id_].place]
    return [(k, a) for k in keys for a in ACTIONS if a.id != id_ and a.place in near and k in now[a.id]]


def refused(id_, key):
    """Why a key can't be used for an action, or "" when it can."""
    if key in _NEVER:
        return _NEVER[key]
    place, last = BY_ID[id_].place, key.split("+")[-1]
    if last in ("Return", "Space") and place not in ("viewer", "slideshow", "hdr"):
        return "it presses the button in use"
    if place in ("library", "review") and last in _GRID and (last != "A" or key == "Ctrl+A"):
        return "it selects photos in the grid"
    return ""


def set_keys(id_, keys):
    """Give an action these keys (none: []), taking them from whatever used them."""
    d = dict(_saved())
    keys, near = list(dict.fromkeys(keys)), TOGETHER[BY_ID[id_].place]
    for i, ks in d.items():                        # (a default gives way by itself, see current)
        if i in BY_ID and i != id_ and BY_ID[i].place in near:
            d[i] = [k for k in ks if k not in keys]
    d.pop(id_, None)
    if keys != list(BY_ID[id_].keys):
        d[id_] = keys
    core.save_state({"shortcuts": d})


def reset_all():
    core.save_state({"shortcuts": {}})


def show(key):
    """A key as people read it on the keyboard."""
    head, last = (key[:-1], "+") if key.endswith("+") else key.rpartition("+")[::2]
    if head and not head.endswith("+"):
        head += "+"
    return head + _SHOWN.get(last, last)


def shown(id_, now=None):
    return " or ".join(show(k) for k in (now or current())[id_])


_MARK = re.compile(r"\{([a-z]+\.[a-z_0-9]+)\}")


def has_marks(text):
    return bool(_MARK.search(text))


def fill(text):
    """Text with {library.compare} replaced by that action's first key. A bracket that only
    holds a key goes when the action has none."""
    now = current()

    def first(m):
        ks = now.get(m.group(1))
        return show(ks[0]) if ks else ""
    text = re.sub(r"\s*\(" + _MARK.pattern + r"\)", lambda m: m.group(0) if now.get(m.group(1)) else "", text)
    return _MARK.sub(lambda m: first(m) or "no key", text)
