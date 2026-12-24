"""The Keyboard shortcuts window (Settings): every shortcut, and changing them."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from . import shortcuts as SC
from .widgets import COLORS, accent, button, hbox, hint, key_text, refresh_keys, wrap

Qt = QtCore.Qt
ID = Qt.UserRole


class _Catcher(QtWidgets.QLabel):
    """Says what to do, and while it listens takes every key pressed."""

    pressed = QtCore.Signal(str)
    left = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.setWordWrap(True)
        self.setTextFormat(Qt.PlainText)
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setMinimumHeight(48)
        self.listening = False

    def listen(self, on, warn=False):
        self.listening = on
        edge, text = ("gold", "fg") if on else ("warn", "fg") if warn else ("border", "muted")
        self.setFocusPolicy(Qt.StrongFocus if on else Qt.NoFocus)
        self.setStyleSheet(f"border: 1px solid {COLORS[edge]}; border-radius: 6px; "
                           f"padding: 6px 10px; color: {COLORS[text]};")
        if on:
            self.setFocus()

    def event(self, e):
        if self.listening and e.type() == QtCore.QEvent.ShortcutOverride:
            e.accept()
            return True
        if self.listening and e.type() == QtCore.QEvent.KeyPress:      # (here, as Tab never reaches keyPressEvent)
            key = "" if e.isAutoRepeat() else key_text(e)
            if key:
                self.pressed.emit(key)
            return True
        return super().event(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        if self.listening:
            self.left.emit()


class ShortcutDialog(QtWidgets.QDialog):
    """Changes work at once and are remembered."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        self.adding = False                    # the keys pressed are added to the ones there are
        self.pending = None                    # (id, keys) waiting for an answer about a clash
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(8)
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Find by name or key")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        lay.addWidget(self.search)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setObjectName("roomy")
        self.tree.setHeaderLabels(["What it does", "Keys"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAccessibleName("Shortcuts")
        self.tree.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.tree.header().setStretchLastSection(False)
        self.tree.currentItemChanged.connect(lambda *_: self._stop())
        self.tree.itemDoubleClicked.connect(lambda it, _c: it.data(0, ID) and self.change())
        lay.addWidget(self.tree, 1)
        self.catch = _Catcher()
        self.catch.pressed.connect(self._pressed)
        self.catch.left.connect(self._stop)
        self.take_btn = accent(button("Use it here instead", self._take))
        self.keep_btn = button("Cancel", self._stop)
        self.answer = hbox(self.take_btn, self.keep_btn)
        line = QtWidgets.QHBoxLayout()
        line.addWidget(self.catch, 1)
        line.addWidget(self.answer)
        lay.addLayout(line)
        self.change_btn = button("Change...", self.change, "Press new keys for this shortcut")
        self.add_btn = button("Add another...", lambda: self.change(add=True),
                              "Keep the keys there are, and press more that do the same")
        self.clear_btn = button("No keys", self.clear, "Take this shortcut's keys away")
        self.reset_btn = button("Back to default", self.reset, "Give this shortcut its original keys")
        lay.addWidget(wrap(self.change_btn, self.add_btn, self.clear_btn, self.reset_btn))
        self.all_btn = button("Reset all...", self.reset_all, "Give every shortcut its original keys")
        lay.addWidget(hint("Bold gold: changed by you. The same key can do different things in different tabs."))
        lay.addWidget(hbox(self.all_btn, None, button("Close", self.accept)))
        for b in self.findChildren(QtWidgets.QPushButton):
            b.setAutoDefault(False)            # Enter in the search box must not press one
        self.items = {}
        self._fill()
        self._stop()
        self.resize(640, 660)

    # ---- the list
    def _fill(self):
        bold = QtGui.QFont(self.tree.font())
        bold.setBold(True)

        def head(text):
            h = QtWidgets.QTreeWidgetItem(self.tree, [text])
            h.setFlags(Qt.ItemIsEnabled)
            h.setFont(0, bold)
            h.setFirstColumnSpanned(True)
            h.setExpanded(True)
            return h
        for place, name in SC.PLACES.items():
            h = head(name)
            for a in SC.ACTIONS:
                if a.place == place:
                    it = self.items[a.id] = QtWidgets.QTreeWidgetItem(h, [a.name, ""])
                    it.setData(0, ID, a.id)
        h = head("Always the same")
        for keys, name in SC.FIXED:
            it = QtWidgets.QTreeWidgetItem(h, [name, keys])
            for c in (0, 1):
                it.setForeground(c, QtGui.QColor(COLORS["faint"]))
        self._refresh()

    def _refresh(self):
        now = SC.current()
        for i, it in self.items.items():
            on = SC.changed(i, now)
            it.setText(1, SC.shown(i, now) or "None")
            it.setForeground(1, QtGui.QColor(COLORS["gold" if on else "fg"]))
            f = QtGui.QFont(self.tree.font())
            f.setBold(on)                      # (the selected row has its own colour)
            it.setFont(1, f)
            it.setToolTip(1, f"Default: {' or '.join(map(SC.show, SC.BY_ID[i].keys))}" if on else "")
        self.all_btn.setEnabled(any(SC.changed(i, now) for i in now))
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
        now = SC.current()
        self.change_btn.setEnabled(bool(i))
        self.add_btn.setEnabled(bool(i and now[i]))
        self.clear_btn.setEnabled(bool(i and now[i]))
        self.reset_btn.setEnabled(bool(i and SC.changed(i, now)))

    # ---- changing one
    def _stop(self, *_, text=""):
        """Not listening and nothing to answer."""
        held = self.catch.hasFocus() or self.take_btn.hasFocus() or self.keep_btn.hasFocus()
        self.pending = None
        self.catch.listen(False)
        self.catch.setText(text or "Pick a shortcut and click Change, or double-click it.")
        self.answer.hide()
        if held:
            self.tree.setFocus()
        self._buttons()

    def _name(self, i):
        return f"\u2018{SC.BY_ID[i].name}\u2019"

    def change(self, *_, add=False):
        i = self.picked()
        if i:
            self._stop()
            self.adding = add
            self.catch.setText(f"Press the {'extra' if add else 'new'} keys for {self._name(i)}. Esc cancels.")
            self.catch.listen(True)

    def _pressed(self, key):
        i = self.picked()
        if key == "Esc" or not i:
            self._stop()
            return
        why = SC.refused(i, key)
        if why:
            self.catch.setText(f"{SC.show(key)} can't be used here: {why}. Press other keys, or Esc to cancel.")
            return
        self._ask(i, (SC.current()[i] if self.adding else []) + [key])

    def _ask(self, i, keys):
        """Use the keys, after a warning if they already do something else."""
        hit = SC.clashes(i, keys)
        if not hit:
            self._use(i, keys)
            return
        self.catch.listen(False, warn=True)
        self.pending = (i, keys)
        self.catch.setText("; ".join(f"{SC.show(k)} is already used for {self._name(a.id)} ({SC.PLACES[a.place]})"
                                     for k, a in hit) + ".")
        self.answer.show()
        self.take_btn.setFocus()

    def _take(self, *_):
        if self.pending:
            self._use(*self.pending)

    def _use(self, i, keys):
        lost = list(dict.fromkeys(a.id for _k, a in SC.clashes(i, keys)))
        SC.set_keys(i, keys)
        refresh_keys()
        self._refresh()
        now = SC.current()
        text = f"{self._name(i)}: {SC.shown(i, now) or 'no keys'}."
        none = [self._name(x) for x in lost if not now[x]]
        if none:
            text += f" {' and '.join(none)} {'has' if len(none) == 1 else 'have'} no keys now."
        self._stop(text=text)

    def clear(self, *_):
        if self.picked():
            self._use(self.picked(), [])

    def reset(self, *_):
        i = self.picked()
        if i:
            self._stop()
            self._ask(i, list(SC.BY_ID[i].keys))

    def reset_all(self, *_):
        if QtWidgets.QMessageBox.question(self, "Keyboard shortcuts", "Give every shortcut its original keys?") \
                != QtWidgets.QMessageBox.Yes:
            return
        SC.reset_all()
        refresh_keys()
        self._refresh()
        self._stop(text="Every shortcut has its original keys.")

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self.pending:
            self._stop()                       # (without a question open, Esc closes the window)
            return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.tree.hasFocus():
            self.change()
            return
        super().keyPressEvent(e)
