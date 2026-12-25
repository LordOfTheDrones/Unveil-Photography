"""What each knob and button of a MIDI controller does (no GUI): the user's choices, telling knobs
from buttons, and turning a knob's messages into slider positions.

A control is written "X-TOUCH MINI|cc/11/1": the controller, then the control as midi.parse names
it. What it does is "slider.exposure" (a slider of Develop, see midi_control.py; a button there
resets the slider) or one of the actions in shortcuts.py, such as "develop.next"."""
from __future__ import annotations

from collections import Counter

from . import core

KINDS = {"knob": "Knob or fader", "endless": "Endless knob", "endless64": "Endless knob, counting from 64",
         "button": "Button"}
MODES = {"wait": "Wait until the knob reaches the slider", "jump": "Move the slider to the knob at once",
         "send": "Send the slider's value to the controller"}
NEAR = 0.03                      # a knob this close to its slider takes hold (part of the slider's length)
NEAR_SENT = 0.12                 # the same when the controller was told where the slider is


# ------------------------------------------------------------------ the user's choices
def _state():
    d = core.load_state().get("midi")
    return d if isinstance(d, dict) else {}


def _save(**kw):
    core.save_state({"midi": {**_state(), **kw}})


def is_on():
    return _state().get("on") is True


def set_on(on):
    _save(on=bool(on))


def mode():
    m = _state().get("mode")
    return m if isinstance(m, str) and m in MODES else "wait"


def set_mode(m):
    _save(mode=m)


def current():
    """{control: (what it does, kind)}, without anything a damaged file could hold."""
    d = _state().get("map")
    if not isinstance(d, dict):
        return {}
    return {c: (v["to"], v["kind"]) for c, v in d.items()
            if isinstance(v, dict) and isinstance(v.get("to"), str) and isinstance(v.get("kind"), str)
            and v["kind"] in KINDS and _fine(c)}


def _fine(control):
    kind, _, rest = control.rpartition("|")[2].partition("/")
    return "|" in control and kind in ("cc", "note", "bend", "prog") and \
        rest.count("/") == 1 and all(x.isdigit() and x.isascii() for x in rest.split("/"))


def _write(now):
    _save(map={c: {"to": t, "kind": k} for c, (t, k) in now.items()})


def assign(control, target, kind):
    """Give a control something to do, instead of what it did. It takes the place of the target's
    control of the same sort: a slider can have one knob to move it and one button to reset it."""
    now = {c: (t, k) for c, (t, k) in current().items()
           if c != control and not (t == target and (k == "button") == (kind == "button"))}
    now[control] = (target, kind)
    _write(now)


def assign_all(many):
    """{control: (target, kind)}: a ready-made layout. These controls lose what they did before."""
    _write({**current(), **many})


def remove(target):
    _write({c: v for c, v in current().items() if v[0] != target})


def remove_all():
    _write({})


def controls(target, now=None):
    """The controls of a target, its knob before its button."""
    return sorted((c for c, (t, _k) in (current() if now is None else now).items() if t == target),
                  key=lambda c: (now or current())[c][1] == "button")


def show(control, kind):
    """A control as people know it: "X-TOUCH MINI knob 1"."""
    device, _, c = control.rpartition("|")
    what, _ch, n = c.split("/")
    if what == "bend":
        return f"{device} fader {_ch}"
    return f"{device} {'button' if kind == 'button' else 'knob'} {n}"


def show_all(controls_, now):
    """Several, naming a controller once: "X-TOUCH MINI knob 1, button 0"."""
    out, last = [], None
    for c in controls_:
        device, text = c.rpartition("|")[0], show(c, now[c][1])
        out.append(text[len(device) + 1:] if device == last else text)
        last = device
    return ", ".join(out)


def details(control):
    """The same for someone who sets up the controller itself."""
    what, ch, n = control.rpartition("|")[2].split("/")
    name = {"cc": f"control change {n}", "note": f"note {n}", "bend": "pitch bend", "prog": f"program change {n}"}
    return f"MIDI channel {ch}, {name[what]}"


# ------------------------------------------------------------------ knob or button?
class Learner:
    """Works out which control is being moved, and what sort it is, from its messages."""

    QUIET, ENOUGH, LONGEST = 0.5, 12, 3.0        # seconds without a message, messages, seconds in all

    def __init__(self):
        self.seen, self.first, self.last = {}, 0.0, 0.0

    def feed(self, control, value, now):
        if not self.seen:
            self.first = now
        self.seen.setdefault(control, []).append(value)
        self.last = now

    def result(self, now):
        """(control, kind) once it is clear, else None."""
        if not self.seen:
            return None
        most = max(map(len, self.seen.values()))
        if now - self.last < self.QUIET and most < self.ENOUGH and now - self.first < self.LONGEST:
            return None
        # a fader that feels the finger also sends a note; a fine fader sends two controls together
        def rank(c):
            return kind_of(c, self.seen[c]) != "button", len(self.seen[c])
        best = max(self.seen, key=rank)          # (of equals, the one that came first)
        kind = kind_of(best, self.seen[best])
        if kind is None:                         # one click of a knob says too little: wait for more
            if now - self.last < 3 * self.QUIET:
                return None
            kind = "knob"
        return best, kind


def kind_of(control, values):
    """"button", "knob" and so on; None if it can't be told yet. Endless knobs send how far they
    were turned (1, 1, 2, 1...), so the same small number comes again and again."""
    what = control.rpartition("|")[2].split("/")[0]
    if what in ("note", "prog"):
        return "button"
    if what == "bend":
        return "knob"
    if set(values) <= {0, 127}:
        return "button"
    again = any(a == b for a, b in zip(values, values[1:]))
    if again and all(1 <= v <= 20 or 108 <= v <= 127 for v in values):
        return "endless"
    if again and all(44 <= v <= 84 and v != 64 for v in values):
        # 65, 65, 65: up when counting from 64; down when the number's top bit is the direction.
        # The window asks to turn right, so it is up
        return "endless64"
    return "knob" if len(values) > 2 else None


def clicks(value, kind):
    """How far an endless knob was turned, right positive."""
    if kind == "endless64":
        return value - 64
    if value < 64:
        return value
    return value - 128 if value >= 96 else 64 - value       # the two ways of writing "left"


# ------------------------------------------------------------------ knob to slider
def place(value, top, lo, hi):
    """Where a knob at value (of top) puts a slider from lo to hi: its middle is the slider's."""
    mid, half = (lo + hi) / 2, (top + 1) // 2
    v = lo + (mid - lo) * value / half if value <= half else mid + (hi - mid) * (value - half) / (top - half)
    return int(round(v))


def part(pos, lo, hi, top=127):
    """The opposite, 0-1: where a knob should stand for a slider at pos."""
    t = (pos - lo) / max(1, hi - lo)
    half = (top + 1) // 2 / top
    return t * 2 * half if t <= 0.5 else half + (t - 0.5) * 2 * (1 - half)


class Knob:
    """One knob and its slider. A knob can stand anywhere when its slider was moved with the
    mouse or by opening another photo; it then waits until it passes the slider's value, so the
    photo doesn't jump."""

    def __init__(self):
        self.at = None                           # where the knob last was, in slider positions
        self.put = None                          # what it last set the slider to

    def turn(self, value, top, kind, pos, lo, hi, how):
        """The slider's new position, or None while the knob is waiting to reach it."""
        if kind.startswith("endless"):
            return min(hi, max(lo, pos + clicks(value, kind) * max(1, (hi - lo) // 200)))
        want, before = place(value, top, lo, hi), self.at
        self.at = want
        near = (NEAR_SENT if how == "send" else NEAR) * (hi - lo)
        if how == "jump" or self.put == pos or abs(want - pos) <= near or \
                (before is not None and min(before, want) <= pos <= max(before, want)):
            self.put = want
            return want
        self.put = None
        return None


# ------------------------------------------------------------------ ready-made layouts
def _xtouch_mini():
    """Behringer X-Touch Mini as it comes from the factory (standard mode): knobs are CC 1-8 on
    layer A and 11-18 on B, pressing them notes 0-7 and 24-31, the buttons notes 8-23 and 32-47,
    the fader CC 9 and 10, all on channel 11."""
    knobs = {1: "temp", 2: "tint", 3: "exposure", 4: "contrast", 5: "black", 6: "white", 7: "saturation", 8: "vibrance",
             11: "foliage_hue", 12: "foliage_sat", 13: "foliage_light", 14: "hue", 15: "clarity", 16: "dehaze",
             17: "glow", 18: "grain"}
    out = {}
    for n, key in knobs.items():
        out[f"cc/11/{n}"] = (f"slider.{key}", "knob")
        out[f"note/11/{n - 1 if n < 9 else n + 13}"] = (f"slider.{key}", "button")
    for n in (9, 10):
        out[f"cc/11/{n}"] = ("slider.swap_amount", "knob")
    buttons = ("develop.look", "develop.adjust", "develop.crop", "develop.retouch", "develop.masks", "develop.pick",
               "develop.split", "develop.original",
               "develop.previous", "develop.next", "develop.undo", "develop.redo", "develop.copy", "develop.paste",
               "photo.fit", "photo.full")
    for first in (8, 32):                        # the same on both layers
        for i, a in enumerate(buttons):
            out[f"note/11/{first + i}"] = (a, "button")
    return out


LAYOUTS = {"X-TOUCH MINI": ("X-Touch Mini", _xtouch_mini)}


def layout_for(device):
    """(name, {control: (target, kind)}) of the ready-made layout for a controller, or None."""
    for key, (name, make) in LAYOUTS.items():
        if key in device.upper():
            return name, {f"{device}|{c}": v for c, v in make().items()}
    return None
