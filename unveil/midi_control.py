"""Puts a MIDI controller to work in the window: knobs move Develop's sliders, buttons do what
keyboard shortcuts do. What each one does is in midi_map.py; reading the controller in midi.py."""
from __future__ import annotations

import collections
import threading
import time

from PySide6 import QtCore, QtGui, QtWidgets

from . import core
from . import midi
from . import midi_map as MM
from . import shortcuts as SC
from .develop_common import TITLES
from .widgets import Bridge, PhotoCanvas, Section

Slider = collections.namedtuple("Slider", "id group name row")

# sliders whose own name doesn't say enough outside their panel
_NAMES = {**{f"mixer.{o}.{s}": f"{out} output from {src}" for o, out in enumerate(("Red", "Green", "Blue"))
             for s, src in enumerate(("red", "green", "blue"))},
          **{f"gray.{s}": f"Grey from {src}" for s, src in enumerate(("red", "green", "blue"))}}
# shortcuts that work in each tab
_PLACES = {"library": {"library"}, "review": {"review", "photo"}, "develop": {"develop", "paint", "photo"},
           "combine": {"photo"}}

_WINDOWS = ("viewer", "slideshow", "hdr")        # places that are a window of their own (its keys_place)


def slider_list(dv):
    """Every slider of Develop that a knob can move."""
    page_of = {lay.parentWidget(): name for name, lay in dv.pages.items()}

    def make(prefix, key, row):
        w, page, sec = row.box.parentWidget(), "", ""
        while w is not None and not page:
            if isinstance(w, Section):
                sec = w.title
            page = TITLES.get(page_of.get(w), "")
            w = w.parentWidget()
        name = _NAMES.get(key, row.label.text().strip()) if prefix == "slider" else row.label.text().strip()
        return Slider(f"{prefix}.{key}", f"{page}: {sec}", name, row)
    out = [make("slider", k, r) for k, r in dv.sliders.items()]
    out += [make("point", k, r) for k, r in dv.point_rows.items()]
    out += [make("mask", k, r) for k, r in dv.adj_rows.items()]
    out += [make("brush", k, r) for k, r in (("spot", dv.size_row), ("fill", dv.fill_size_row), ("size", dv.brush_size_row),
                                             ("soft", dv.brush_soft_row), ("flow", dv.brush_flow_row),
                                             ("skin", dv.skin_brush_row))]
    order = list(TITLES.values())
    return sorted(out, key=lambda s: order.index(s.group.split(":")[0]))     # (as the panels are, top to bottom)


def action_list():
    """The shortcuts a button can do. The same one in a window of its own (Compare, the slideshow...)
    needn't be listed twice."""
    out, have = [], set()
    for a in sorted(SC.ACTIONS, key=lambda a: a.place in _WINDOWS):
        name = a.id.partition(".")[2]
        if a.place not in _WINDOWS or name not in have:
            out.append(a)
        have.add(name)
    return out


class MidiControl(QtCore.QObject):
    used = QtCore.Signal(str, int, int)          # control, value, top: every message, for the setup window
    devicesChanged = QtCore.Signal()

    def __init__(self, main, make=midi.backend):
        super().__init__(main)
        self.main, self.make = main, make
        self.service = None
        self.devices, self.trouble, self.problem = [], {}, ""
        self.sliders = {s.id: s for s in slider_list(main.develop)}
        self.map, self.mode = {}, "wait"
        self.knobs = {}                          # control -> midi_map.Knob
        self.held = {}                           # sliders being turned: id -> when last
        self.pressed = {}                        # buttons held down: control -> what to do when let go
        self.unsent = set()                      # sliders whose value the controller doesn't know yet
        self.lock = threading.Lock()
        self.waiting = []                        # messages for the window's thread
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        self.rest = QtCore.QTimer(self)          # a knob left alone this long is let go, like the mouse
        self.rest.setInterval(100)
        self.rest.timeout.connect(self._let_go_rested)
        self.send_timer = QtCore.QTimer(self)
        self.send_timer.setSingleShot(True)
        self.send_timer.setInterval(40)
        self.send_timer.timeout.connect(self._send)
        for s in self.sliders.values():
            s.row.slider.valueChanged.connect(lambda _v, i=s.id: self._value_changed(i))
        self.reload()
        if MM.is_on():
            self.start()

    # ---- on and off
    def start(self):
        if self.service is None:
            self.problem = ""
            box = []                             # which service speaks: one switched off is not listened to

            def message(name, data):
                got = midi.parse(data)
                if got:
                    with self.lock:
                        self.waiting.append((f"{name}|{got[0]}", got[1], got[2]))
                        first = len(self.waiting) == 1
                    if first:
                        self.bridge.message.emit("midi", None)
            self.service = midi.Service(message, lambda *a: self.bridge.message.emit("devices", (box, a)), self.make)
            box.append(self.service)

    def stop(self):
        service, self.service = self.service, None
        if service is not None:
            service.stop()
        self._let_go()
        self._release_buttons()
        with self.lock:
            self.waiting = []
        self.devices, self.trouble, self.problem = [], {}, ""

    def set_on(self, on):
        MM.set_on(on)
        self.start() if on else self.stop()
        self.devicesChanged.emit()

    def reload(self):
        """After a change of what the controls do."""
        self._let_go()
        self.map, self.mode = MM.current(), MM.mode()
        self.knobs = {c: k for c, k in self.knobs.items() if c in self.map}
        self._send_all()

    def status(self):
        """What is connected, in a sentence."""
        if self.service is None:
            return "Off."
        if self.problem:
            return f"MIDI can't be used: {self.problem}."
        parts = [f"Connected: {', '.join(self.devices)}."] if self.devices else []
        parts += [f"{n}: {why}." for n, why in self.trouble.items()]
        return " ".join(parts) or "No controller found. Plug one in and it appears here."

    def _on_message(self, kind, payload):
        if kind == "devices":
            box, (names, trouble, problem) = payload
            if self.service is None or (box and box[0] is not self.service):
                return
            for n in set(names) - set(self.devices):
                core.alog(f"MIDI: {n} connected")
            for n, why in trouble.items():
                core.alog(f"MIDI: {n}: {why}", "warning")
            if problem:
                core.alog(f"MIDI: {problem}", "warning")
            gone = set(self.devices) - set(names)
            self._release_buttons(gone)
            self.knobs = {c: k for c, k in self.knobs.items() if c.rpartition("|")[0] not in gone}
            self.devices, self.trouble, self.problem = names, trouble, problem
            self._send_all()
            self.devicesChanged.emit()
        else:
            with self.lock:
                got, self.waiting = self.waiting, []
            for i, (control, value, top) in enumerate(got):
                self.used.emit(control, value, top)
                k = self.map.get(control, ("", ""))[1]
                if k == "knob" and 0 < i < len(got) - 1 and got[i - 1][0] == control == got[i + 1][0]:
                    continue                     # a fast turn: only where it began and is now matter
                self.receive(control, value, top)

    # ---- what a control does
    @staticmethod
    def _window():
        """The window in use. (The HDR view isn't a widget, so Qt gives it another way.)"""
        return QtWidgets.QApplication.activeWindow() or QtGui.QGuiApplication.focusWindow()

    def place(self):
        """Which shortcuts work now, or None while another window or a question is open."""
        app = QtWidgets.QApplication
        win = self._window()
        if app.activeModalWidget() is not None or app.activePopupWidget() is not None or win is None:
            return None
        if win is not self.main:
            return {win.keys_place} if hasattr(win, "keys_place") else None
        cur = self.main.tabs.currentWidget()
        return next((p for name, p in _PLACES.items() if cur is getattr(self.main, name)), set())

    def receive(self, control, value, top):
        target, kind = self.map.get(control, (None, None))
        if target is None:
            return
        if kind == "button" and value * 2 < top and control in self.pressed:
            self.pressed.pop(control)()          # let go, wherever that happens
            return
        # a button is down at its top value; keys that feel how hard they are hit send any but 0
        down = value > 0 if "|note/" in control else value * 2 >= top
        places = self.place()
        if places is None or (kind == "button" and not down):
            return
        if target in self.sliders:
            if "develop" in places:
                self._slide(control, self.sliders[target], kind, value, top)
            else:
                self._say("Knobs work in the Develop tab.")
        elif kind == "button":
            self._let_go()                       # the slider being turned belongs to the photo on screen
            self._act(control, target, places)

    def _slide(self, control, s, kind, value, top):
        sl = s.row.slider
        if not sl.isEnabled() or (sl.isSliderDown() and s.id not in self.held):      # (or the mouse has it)
            return
        if kind == "button":
            self._let_go()
            s.row.reset()
            self._say(f"{s.name}: {s.row.value_lbl.text()}")
            return
        knob = self.knobs.setdefault(control, MM.Knob())
        pos = knob.turn(value, top, kind, sl.value(), sl.minimum(), sl.maximum(), self.mode)
        if pos is None:
            self._say(f"{s.name} is at {s.row.value_lbl.text()}: turn the knob there to take hold of it.")
            if self.mode == "send":
                self._value_changed(s.id)        # tell the controller again
            return
        if s.id not in self.held:
            sl.setSliderDown(True)               # a turn counts as one drag: quick preview, one undo step
        self.held[s.id] = time.monotonic()
        self.rest.start()
        sl.setValue(pos)
        self._say(f"{s.name}: {s.row.value_lbl.text()}")

    def _let_go(self, ids=None):
        for i in list(self.held) if ids is None else ids:
            self.held.pop(i, None)
            self.sliders[i].row.slider.setSliderDown(False)
        if not self.held:
            self.rest.stop()
        if self.unsent:
            self.send_timer.start()

    def _let_go_rested(self):
        now = time.monotonic()
        self._let_go([i for i, t in self.held.items() if now - t > 0.3])

    def _act(self, control, target, places):
        a = SC.BY_ID.get(target)
        if a is None:                            # (from a newer version)
            return
        if a.place not in places:                # Next photo in Develop is also Next photo in Compare
            same = a.id.partition(".")[2]
            other = next((b for b in SC.ACTIONS if b.place in places and b.id.partition(".")[2] == same), None)
            if other is None:
                self._say(f"\u2018{a.name}\u2019 doesn't work here.")
                return
            a = other
        dv = self.main.develop
        if a.id == "develop.original":           # for as long as the button is held
            dv.orig_chk.setChecked(True)
            self.pressed[control] = lambda: dv.orig_chk.setChecked(False)
        elif a.place in _WINDOWS:
            self._window().run_action(a.id)
        elif a.place == "paint":
            tool = dv.canvas.tool
            if tool is None or not hasattr(tool, "run_action") or not tool.run_action(a.id):
                self._say(f"\u2018{a.name}\u2019 works while painting or removing spots.")
            dv.canvas.update()
        elif self.main.tabs.currentWidget() is dv:
            dv.run_action(a.id)
        elif a.place == "photo":
            c = next((c for c in self.main.tabs.currentWidget().findChildren(PhotoCanvas) if c.isVisible()), None)
            if c is not None:
                c.zoom_key(a.id)
        else:
            sc = next((sc for sc in self.main.tabs.currentWidget().findChildren(QtGui.QShortcut)
                       if sc.property("action") == a.id), None)
            if sc is not None:
                sc.activated.emit()

    def _release_buttons(self, devices=None):
        for c in [c for c in self.pressed if devices is None or c.rpartition("|")[0] in devices]:
            self.pressed.pop(c)()

    def _say(self, text):
        self.main.show_status(text)

    # ---- telling the controller (lights around its knobs, faders with a motor)
    def _value_changed(self, i):
        if self.mode == "send" and self.service is not None:
            self.unsent.add(i)
            if not self.send_timer.isActive():
                self.send_timer.start()

    def _send_all(self):
        for i in {t for t, k in self.map.values() if k == "knob" and t in self.sliders}:
            self._value_changed(i)

    def _send(self):
        """Not while a knob is turned: a motor would work against the hand."""
        if self.service is None:
            self.unsent.clear()
            return
        ids = self.unsent - set(self.held)
        self.unsent -= ids
        for control, (target, kind) in self.map.items():
            if target in ids and kind == "knob":
                sl = self.sliders[target].row.slider
                device, _, c = control.rpartition("|")
                part = MM.part(sl.value(), sl.minimum(), sl.maximum(), 16383 if c.startswith("bend") else 127)
                data = midi.message(c, part)
                if data and device in self.devices:
                    self.service.send(device, data)
