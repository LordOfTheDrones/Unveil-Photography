"""The MIDI controller window (Settings): what each knob and button does, and changing it."""
from __future__ import annotations

import time

from PySide6 import QtCore, QtGui, QtWidgets

from . import midi_map as MM
from . import shortcuts as SC
from .midi_control import action_list
from .widgets import COLORS, accent, button, hbox, hint, wrap

Qt = QtCore.Qt
ID = Qt.UserRole


class MidiDialog(QtWidgets.QDialog):
    """Changes work at once and are remembered."""

    def __init__(self, midi, parent=None):
        super().__init__(parent)
        self.setWindowTitle("MIDI controller")
        self.midi = midi
        self.learner = None                    # midi_map.Learner while waiting for a control
        self.pending = None                    # (control, target, kind) waiting for an answer
        self.names = {**{s.id: s.name for s in midi.sliders.values()}, **{a.id: a.name for a in SC.ACTIONS}}
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(8)
        self.on_chk = QtWidgets.QCheckBox("Use a MIDI controller")
        self.on_chk.setToolTip("On Windows, while this is on, other programs may not be able to use the controller")
        self.on_chk.setChecked(MM.is_on())
        self.on_chk.toggled.connect(self._switch)
        self.state_lbl = hint("")
        self.layout_btn = accent(button("", self.use_layout))
        lay.addWidget(self.on_chk)
        lay.addWidget(self.state_lbl)
        lay.addWidget(hbox(self.layout_btn, None))
        self.mode_box = QtWidgets.QComboBox()
        for key, text in MM.MODES.items():
            self.mode_box.addItem(text, key)
        self.mode_box.setCurrentIndex(self.mode_box.findData(MM.mode()))
        self.mode_box.setAccessibleName("When a knob and its slider differ")
        self.mode_box.setToolTip("After opening another photo, or moving a slider with the mouse, a knob no longer "
                                 "stands where its slider is.\nWait: the photo doesn't jump.\nSend: for controllers "
                                 "with lights around the knobs or faders with a motor.")
        self.mode_box.activated.connect(self._mode_changed)
        lay.addWidget(hbox(QtWidgets.QLabel("When a knob and its slider differ"), self.mode_box, None))
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Find by name, or move a control to see what it does")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        lay.addWidget(self.search)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setObjectName("roomy")
        self.tree.setHeaderLabels(["What it does", "Knob or button"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAccessibleName("Sliders and commands")
        self.tree.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.tree.header().setStretchLastSection(False)
        self.tree.currentItemChanged.connect(lambda *_: self._stop())
        self.tree.itemDoubleClicked.connect(lambda it, _c: it.data(0, ID) and self.assign())
        lay.addWidget(self.tree, 1)
        self.say = QtWidgets.QLabel()
        self.say.setWordWrap(True)
        self.say.setTextFormat(Qt.PlainText)
        self.say.setMinimumHeight(48)
        self.take_btn = accent(button("Use it here instead", self._take))
        self.keep_btn = button("Cancel", lambda: self._stop())
        line = QtWidgets.QHBoxLayout()
        line.addWidget(self.say, 1)
        line.addWidget(self.take_btn)
        line.addWidget(self.keep_btn)
        lay.addLayout(line)
        self.assign_btn = button("Assign...", self.assign, "Then turn the knob or press the button that should do this")
        self.clear_btn = button("Remove", self.clear, "Take this one's knob and button away")
        self.kind_box = QtWidgets.QComboBox()
        for key, text in MM.KINDS.items():
            self.kind_box.addItem(text, key)
        self.kind_box.setAccessibleName("Kind of control")
        self.kind_box.setToolTip("Unveil works this out by itself. Change it if the slider jumps about or moves the wrong way")
        self.kind_box.activated.connect(self._kind_changed)
        lay.addWidget(wrap(self.assign_btn, self.clear_btn, self.kind_box))
        self.all_btn = button("Remove all...", self.remove_all, "Take every knob and button away")
        lay.addWidget(hint("A slider can have a knob that moves it and a button that resets it. Knobs work in Develop."))
        lay.addWidget(hbox(self.all_btn, None, button("Close", self.accept)))
        for b in self.findChildren(QtWidgets.QPushButton):
            b.setAutoDefault(False)            # Enter in the search box must not press one
        self.clock = QtCore.QTimer(self)
        self.clock.setInterval(100)
        self.clock.timeout.connect(self._listen)
        self.items = {}
        self._fill()
        self._stop()
        midi.used.connect(self._used)
        midi.devicesChanged.connect(self._state)
        self._state()
        self.resize(680, 740)

    # ---- the list
    def _fill(self):
        bold = QtGui.QFont(self.tree.font())
        bold.setBold(True)
        heads = {}

        def add(group, id_, name):
            h = heads.get(group)
            if h is None:
                h = heads[group] = QtWidgets.QTreeWidgetItem(self.tree, [group])
                h.setFlags(Qt.ItemIsEnabled)
                h.setFont(0, bold)
                h.setFirstColumnSpanned(True)
                h.setExpanded(True)
            it = self.items[id_] = QtWidgets.QTreeWidgetItem(h, [name, ""])
            it.setData(0, ID, id_)
        for s in self.midi.sliders.values():
            add(s.group, s.id, s.name)
        for a in action_list():
            add(f"Buttons: {SC.PLACES[a.place]}", a.id, a.name)
        self._refresh()

    def _refresh(self):
        now = MM.current()
        for i, it in self.items.items():
            cs = MM.controls(i, now)
            it.setText(1, MM.show_all(cs, now))
            it.setToolTip(1, "\n".join(MM.details(c) for c in cs))
        self.all_btn.setEnabled(bool(now))
        self._filter()

    def _filter(self, *_):
        words = self.search.text().lower().split()
        for n in range(self.tree.topLevelItemCount()):
            h = self.tree.topLevelItem(n)
            seen = False
            for c in range(h.childCount()):
                it = h.child(c)
                text = f"{h.text(0)} {it.text(0)} {it.text(1)}".lower()
                it.setHidden(not all(w in text for w in words))
                seen = seen or not it.isHidden()
            h.setHidden(not seen)
        self._buttons()

    def picked(self):
        it = self.tree.currentItem()
        return it.data(0, ID) if it is not None and not it.isHidden() else None

    def _buttons(self):
        i = self.picked()
        now = MM.current()
        cs = MM.controls(i, now) if i else []
        self.assign_btn.setEnabled(bool(i))
        self.clear_btn.setEnabled(bool(cs))
        # a note is always a button, and only a button can do a command
        self.kind_box.setVisible(bool(cs) and i in self.midi.sliders and "|cc/" in cs[0])
        if cs:
            self.kind_box.setCurrentIndex(self.kind_box.findData(now[cs[0]][1]))

    def _state(self):
        self.state_lbl.setText(self.midi.status())
        self.ready = next(filter(None, map(MM.layout_for, self.midi.devices)), None)
        now = MM.current()
        self.layout_btn.setVisible(bool(self.ready) and any(now.get(c) != v for c, v in self.ready[1].items()))
        if self.ready:
            self.layout_btn.setText(f"Use the ready-made {self.ready[0]} layout")

    def _switch(self, on):
        self.midi.set_on(on)
        self._stop()

    def _mode_changed(self, *_):
        MM.set_mode(self.mode_box.currentData())
        self.midi.reload()

    def use_layout(self, *_):
        name, many = self.ready
        if any(c in many and many[c] != v for c, v in MM.current().items()) and QtWidgets.QMessageBox.question(
                self, "MIDI controller", f"Give the knobs and buttons of the {name} their ready-made uses, instead of "
                                         "the ones you gave them?") != QtWidgets.QMessageBox.Yes:
            return
        MM.assign_all(many)
        MM.set_mode("send")                    # (its knobs have lights)
        self.mode_box.setCurrentIndex(self.mode_box.findData("send"))
        self._changed(f"The {name} is ready. Move a control to see what it does.")

    # ---- changing one
    def _box(self, text, edge="border", colour="muted"):
        self.say.setText(text)
        self.say.setStyleSheet(f"border: 1px solid {COLORS[edge]}; border-radius: 6px; padding: 6px 10px; "
                               f"color: {COLORS[colour]};")

    def _stop(self, *_, text=""):
        """Not listening and nothing to answer."""
        self.learner = self.pending = None
        self.clock.stop()
        self._box(text or "Pick a slider or command and click Assign, or double-click it.")
        self.take_btn.hide()
        self.keep_btn.hide()
        self._buttons()

    def _changed(self, text):
        self.midi.reload()
        self._refresh()
        self._state()
        self._stop(text=text)

    def _name(self, i):
        return f"\u2018{self.names.get(i, i)}\u2019"

    def assign(self, *_):
        i = self.picked()
        if not i:
            return
        if not self.on_chk.isChecked():
            self.on_chk.setChecked(True)
        self._stop()
        self.learner = MM.Learner()
        self.clock.start()
        self._box((f"Turn a knob to the right to move {self._name(i)}, or press a button to reset it."
                   if i in self.midi.sliders else f"Press the button for {self._name(i)}.") + " Esc cancels.", "gold", "fg")
        self.keep_btn.show()

    def _used(self, control, value, _top):
        if self.learner is not None:
            self.learner.feed(control, value, time.monotonic())
        elif self.pending is None and value:
            i = MM.current().get(control, ("",))[0]
            if i in self.items and i != self.picked():
                self.search.clear()
                self.tree.setCurrentItem(self.items[i])
                self.tree.scrollToItem(self.items[i], QtWidgets.QAbstractItemView.PositionAtCenter)

    def _listen(self):
        got = self.learner.result(time.monotonic()) if self.learner is not None else None
        i = self.picked()
        if not got or not i:
            return
        control, kind = got
        if i not in self.midi.sliders and kind != "button":
            self.learner = MM.Learner()
            self._box(f"That is a knob or fader. {self._name(i)} needs a button: press one, or Esc to cancel.",
                      "gold", "fg")
            return
        self.learner = None
        self.clock.stop()
        old = MM.current().get(control, (i,))[0]
        if old != i and old in self.names:
            self.pending = (control, i, kind)
            self._box(f"{MM.show(control, kind)} is already used for {self._name(old)}.", "warn", "fg")
            self.take_btn.show()
            self.keep_btn.show()
            self.take_btn.setFocus()
        else:
            self._use(control, i, kind)

    def _take(self, *_):
        if self.pending:
            self._use(*self.pending)

    def _use(self, control, i, kind):
        MM.assign(control, i, kind)
        resets = " resets it" if kind == "button" and i in self.midi.sliders else ""
        self._changed(f"{self._name(i)}: {MM.show(control, kind)}{resets}.")

    def clear(self, *_):
        i = self.picked()
        if i:
            MM.remove(i)
            self._changed(f"{self._name(i)} has no knob or button now.")

    def _kind_changed(self, *_):
        i = self.picked()
        cs = MM.controls(i) if i else []
        if cs:
            self._use(cs[0], i, self.kind_box.currentData())

    def remove_all(self, *_):
        if QtWidgets.QMessageBox.question(self, "MIDI controller", "Take every knob and button away?") \
                == QtWidgets.QMessageBox.Yes:
            MM.remove_all()
            self._changed("No knob or button does anything now.")

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and (self.pending or self.learner is not None):
            self._stop()                       # (otherwise Esc closes the window)
            return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.tree.hasFocus():
            self.assign()
            return
        super().keyPressEvent(e)

    def done(self, r):
        self._stop()
        self.midi.used.disconnect(self._used)
        self.midi.devicesChanged.disconnect(self._state)
        super().done(r)
