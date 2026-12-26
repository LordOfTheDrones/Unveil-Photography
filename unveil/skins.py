"""The colours of Unveil's window: the skins to choose from, and what is behind the photo.

A skin gives a colour to each name the program uses (widgets.COLORS holds the ones in use).
The greys are neutral (red = green = blue), so that they don't change how a photo's colours
look. The names that need explaining:

  bg, panel, strip, field   lists, side panels, thin bars, buttons and text boxes
  fg, soft, muted, faint    text, from strong to switched off
  accent, gold              filled marks and lines, and coloured text
  photo, photo_text         around the photo, and messages written there
  dark...                   curves, histogram and labels on a photo: dark in every skin
  mark                      what is drawn on the photo itself: the same in every skin

Nothing here needs a window."""
from __future__ import annotations

import functools
import re

from . import core

UNVEIL = {
    "bg": "#17181a", "panel": "#25262a", "strip": "#1e1f22", "field": "#323339", "border": "#383a40",
    "fg": "#e8e8ea", "soft": "#c3c5ca", "muted": "#b4b6bc", "faint": "#85878e", "line": "#6d6f77",
    "accent": "#d4ac35", "accent_hover": "#e0bb45", "gold": "#e0bb45", "on_accent": "#17181a",
    "hover": "#3f4148", "pressed": "#4a4c52", "track": "#4a4c52", "tab": "#ffffff", "off": "#5c5e65",
    "ok": "#57ab5a", "warn": "#e0923a", "bad": "#e5534b",
    "photo": "#17181a", "sea": "#1c2126", "land": "#33363b", "frontier": "#565a62",
    "dark": "#17181a", "dark_fg": "#e8e8ea", "dark_muted": "#b4b6bc", "dark_line": "#6d6f77",
    "dark_border": "#383a40", "mark": "#d4ac35",
}
_DARK = {"dark": "#1c1c1c", "dark_fg": "#e8e8e8", "dark_muted": "#b6b6b6", "dark_line": "#707070",
         "dark_border": "#3a3a3a"}
_LIGHT = {"accent": "#6b4f00", "accent_hover": "#7d5d00", "gold": "#5a4200", "on_accent": "#ffffff",
          "ok": "#1c5a20", "warn": "#7a3d00", "bad": "#93160f", "sea": "#9fb0bd", "land": "#d2d2d2", "frontier": "#8a8a8a"}

SKINS = {
    "unveil": ("Unveil", "Dark with a hint of blue, as it always was", UNVEIL),
    "black": ("Black", "For working in a dark room", {
        **UNVEIL, **_DARK,
        "bg": "#000000", "panel": "#141414", "strip": "#0b0b0b", "field": "#252525", "border": "#2c2c2c",
        "fg": "#dcdcdc", "soft": "#bebebe", "muted": "#a8a8a8", "faint": "#7c7c7c", "line": "#666666",
        "hover": "#323232", "pressed": "#404040", "track": "#424242", "off": "#505050", "photo": "#000000",
        "dark": "#000000", "sea": "#101214", "land": "#2a2a2a", "frontier": "#525252"}),
    "charcoal": ("Charcoal", "Neutral dark grey", {
        **UNVEIL, **_DARK,
        "bg": "#262626", "panel": "#323232", "strip": "#2b2b2b", "field": "#424242", "border": "#484848",
        "fg": "#ececec", "soft": "#cfcfcf", "muted": "#c0c0c0", "faint": "#969696", "line": "#828282",
        "gold": "#edcb5e", "hover": "#4e4e4e", "pressed": "#585858", "track": "#5e5e5e", "off": "#6c6c6c", "bad": "#f0776f",
        "ok": "#6cc070", "photo": "#262626", "sea": "#23282d", "land": "#3e3e3e", "frontier": "#646464"}),
    "grey": ("Grey", "Lighter panels, for a room with normal light", {
        **UNVEIL, **_DARK,
        "bg": "#444444", "panel": "#535353", "strip": "#4b4b4b", "field": "#646464", "border": "#686868",
        "fg": "#f6f6f6", "soft": "#eeeeee", "muted": "#d6d6d6", "faint": "#ababab", "line": "#a2a2a2",
        "accent": "#e6c04e", "accent_hover": "#f0cd62", "gold": "#f7d873",
        "hover": "#6c6c6c", "pressed": "#383838", "track": "#7c7c7c", "off": "#868686",
        "ok": "#8fdc92", "warn": "#ffb873", "bad": "#ffa8a2", "photo": "#444444",
        "sea": "#3b4349", "land": "#5a5a5a", "frontier": "#848484"}),
    "middle": ("Middle grey", "Judges brightness and colour best: the photo is on middle grey", {
        **UNVEIL, **_DARK,
        "bg": "#5a5a5a", "panel": "#666666", "strip": "#606060", "field": "#4e4e4e", "border": "#7a7a7a",
        "fg": "#ffffff", "soft": "#f0f0f0", "muted": "#e8e8e8", "faint": "#b2b2b2", "line": "#b6b6b6",
        "accent": "#f0cc5a", "accent_hover": "#f7d873", "gold": "#ffe698",
        "hover": "#454545", "pressed": "#3a3a3a", "track": "#464646", "off": "#989898",
        "ok": "#aeeeb0", "warn": "#ffcf9f", "bad": "#ffc4c0", "photo": "#777777",
        "sea": "#4b555c", "land": "#6a6a6a", "frontier": "#959595"}),
    "light": ("Light grey", "Dark text on light grey", {
        **UNVEIL, **_DARK, **_LIGHT,
        "bg": "#a8a8a8", "panel": "#b8b8b8", "strip": "#b0b0b0", "field": "#cacaca", "border": "#9a9a9a",
        "fg": "#101010", "soft": "#262626", "muted": "#303030", "faint": "#686868", "line": "#6e6e6e",
        "accent": "#5e4500", "gold": "#4c3700", "ok": "#123f15", "warn": "#5c2d00", "bad": "#74100a",
        "hover": "#d6d6d6", "pressed": "#e2e2e2", "track": "#8a8a8a", "off": "#868686", "tab": "#000000",
        "photo": "#a8a8a8", "sea": "#8b9ba7", "land": "#bcbcbc", "frontier": "#7a7a7a"}),
    "white": ("White", "Dark text on nearly white, for a bright room", {
        **UNVEIL, **_DARK, **_LIGHT,
        "bg": "#fafafa", "panel": "#f0f0f0", "strip": "#e6e6e6", "field": "#dcdcdc", "border": "#cecece",
        "fg": "#1a1a1a", "soft": "#383838", "muted": "#4a4a4a", "faint": "#858585", "line": "#8a8a8a",
        "hover": "#d0d0d0", "pressed": "#c4c4c4", "track": "#b0b0b0", "off": "#a4a4a4", "tab": "#000000",
        "photo": "#c6c6c6"}),
}
BEHIND = {                                     # what is around the photo, apart from the skin
    "": ("As the skin", None), "black": ("Black", "#000000"), "charcoal": ("Dark grey", "#262626"),
    "grey": ("Grey", "#444444"), "middle": ("Middle grey", "#777777"), "light": ("Light grey", "#b8b8b8"),
    "white": ("White", "#ffffff"),
}
DEFAULT = "unveil"


def light_of(colour):
    """How bright a colour is on a screen, 0 to 1 (relative luminance)."""
    v = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    """How well a shows on b: 1 not at all, 21 black on white. Text needs about 4.5."""
    x, y = sorted((light_of(a), light_of(b)))
    return (y + 0.05) / (x + 0.05)


@functools.lru_cache(maxsize=None)
def readable(colour, back, least=3.0):
    """The colour, made darker or lighter as far as it takes to be read on back."""
    to = 0 if light_of(back) > 0.18 else 255
    v = [int(colour[i:i + 2], 16) for i in (1, 3, 5)]
    for k in range(0, 21):
        c = "#" + "".join(f"{round(x + (to - x) * k / 20):02x}" for x in v)
        if contrast(c, back) >= least:
            break
    return colour if k == 0 else c


def chosen():
    """(skin, behind) as saved; the usual ones if that isn't known (any more)."""
    st = core.load_state()
    skin, behind = st.get("skin"), st.get("behind_photo")
    return (skin if isinstance(skin, str) and skin in SKINS else DEFAULT,
            behind if isinstance(behind, str) and behind in BEHIND else "")


def choose(skin=None, behind=None):
    """Remember another skin, another colour behind the photo, or both."""
    now = chosen()
    core.save_state({"skin": now[0] if skin is None else skin,
                     "behind_photo": now[1] if behind is None else behind})


def colours(skin, behind=""):
    """Every colour of the window by its name."""
    c = dict(SKINS[skin][2])
    c["photo"] = BEHIND[behind][1] or c["photo"]
    c["photo_text"] = readable(c["muted"], c["photo"], 4.5)
    return c


def fill(style, c):
    """A style sheet in which {gold} stands for that colour."""
    return re.sub(r"\{(\w+)\}", lambda m: c[m[1]], style)
