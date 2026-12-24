"""The Library's Keywords section: type keywords for the selected photos, see the ones
they have, and take one away or search for it."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from . import core
from . import keywords as KW
from .widgets import WrapBar, button, hbox, hint, set_tip

Qt = QtCore.Qt
MOST_SHOWN = 40                   # keywords shown for a selection
MOST_KEPT = 300                   # keywords remembered for typing


class _Completer(QtWidgets.QCompleter):
    """Completes the keyword being typed, after the last comma."""

    def __init__(self, edit):
        super().__init__(edit)
        self.words = QtCore.QStringListModel(self)
        self.setModel(self.words)
        self.setCaseSensitivity(Qt.CaseInsensitive)
        self.setFilterMode(Qt.MatchContains)

    def splitPath(self, path):
        return [path.rsplit(",", 1)[-1].strip()]

    def pathFromIndex(self, index):
        typed = self.widget().text()
        before = typed.rsplit(",", 1)[0] + ", " if "," in typed else ""
        return before + super().pathFromIndex(index)


class KeywordPanel(QtWidgets.QWidget):
    add = QtCore.Signal(list)
    remove = QtCore.Signal(str)
    find = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(7)
        self.edit = QtWidgets.QLineEdit()
        self.edit.setPlaceholderText("forest, winter, ...")
        self.edit.setAccessibleName("Keywords to add")
        set_tip(self.edit, "Keywords for all selected photos, separated by commas; Enter adds them ({library.keywords})")
        self.edit.returnPressed.connect(self._add)
        self.known = list(core.load_state().get("library_keywords") or [])
        self.completer = _Completer(self.edit)
        self.completer.words.setStringList(sorted(self.known, key=KW.same))
        self.edit.setCompleter(self.completer)
        self.add_btn = button("Add", self._add, "Give these keywords to all selected photos")
        lay.addWidget(hbox(self.edit, self.add_btn))
        self.chips = WrapBar((0, 0, 0, 0))
        self.buttons, self._shown = [], None
        lay.addWidget(self.chips)
        self.note = hint("")
        lay.addWidget(self.note)
        self.show_for([])

    def _add(self):
        words = KW.split(self.edit.text())
        if words and self.add_btn.isEnabled():
            self.add.emit(words)
            # (a chosen suggestion is put in the field after Enter was handled)
            QtCore.QTimer.singleShot(0, self.edit.clear)

    def learn(self, words):
        """Offer these keywords while typing, from now on."""
        known = {KW.same(w) for w in self.known}
        new = [w for w in words if KW.same(w) not in known]
        if new:
            self.known = (new + self.known)[:MOST_KEPT]
            core.save_state({"library_keywords": self.known})
            self.completer.words.setStringList(sorted(self.known, key=KW.same))

    def say(self, text):
        """A problem to show under the keywords, until other photos are selected."""
        if text:
            self.note.setText(text)
            self.note.show()

    def show_for(self, entries):
        """The keywords of the selected photos, with how many have each if not all do."""
        n, words = len(entries), KW.count(entries)
        self.edit.setEnabled(n > 0)
        self.add_btn.setEnabled(n > 0)
        state = (n, words)
        if state == self._shown:
            return
        self._shown = state
        for b in self.buttons:
            self.chips._items.remove(b)
            b.hide()
            b.deleteLater()
        self.buttons = []
        for word, k in words[:MOST_SHOWN]:
            b = QtWidgets.QPushButton()
            text = b.fontMetrics().elidedText(word, Qt.ElideRight, 180).replace("&", "&&")
            b.setText(text if k == n else f"{text}  {k} of {n}")
            b.setToolTip(f"{word}: on {'this photo' if n == 1 else f'{k} of {n} selected photos'}. Click to remove it or "
                         "find photos with it.")
            b.setAccessibleName(f"Keyword {word}")
            b.clicked.connect(lambda _=False, b=b, word=word, k=k: self._menu_for(b, word, k, n))
            self.chips.addWidget(b)
            b.show()
            self.buttons.append(b)
        self.chips.setVisible(bool(words))
        more = len(words) - MOST_SHOWN
        self.note.setText("Select photos to see or add keywords." if not n else "No keywords yet." if not words else
                          f"and {more} more" if more > 0 else "")
        self.note.setVisible(bool(self.note.text()))

    def _menu_for(self, b, word, k, n):
        menu = QtWidgets.QMenu(self)
        name = word.replace("&", "&&")
        if k < n:
            menu.addAction(f"Add '{name}' to all {n} photos", lambda: self.add.emit([word]))
        menu.addAction(f"Remove '{name}'" + (f" from {k} photo{'s' if k != 1 else ''}" if n > 1 else ""),
                       lambda: self.remove.emit(word))
        menu.addAction(f"Find photos with '{name}'", lambda: self.find.emit(word))
        self.menu = menu                                       # kept for the self-test
        menu.popup(b.mapToGlobal(QtCore.QPoint(0, b.height())))
