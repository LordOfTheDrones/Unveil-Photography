"""The Library's Rename window: a name put together from parts, with every new name shown
before anything is renamed."""
from __future__ import annotations

import threading

from PySide6 import QtCore, QtWidgets

from . import core
from . import rename as RN
from .widgets import Bridge, accent, button, guard_all, hbox, hint, wrap
from ir_files import plain_reason

Qt = QtCore.Qt
MOST_SHOWN = 2000                 # names in the list
TIPS = {"name": "The name the photo has now", "number": "Counts up, one for each photo", "date": "For example 2026-12-24",
        "time": "For example 183005", "camera": "For example NIKON D90", "filter": "The filter tag, for example 720nm"}


class RenameDialog(QtWidgets.QDialog):
    """Asks for the new names of Library entries. plan: what was chosen, for rename.run()."""

    def __init__(self, parent, entries):
        super().__init__(parent)
        self.setWindowTitle("Rename")
        self.entries, self.photos = entries, RN.photos_of(entries)
        self.about, self.books, self.plan, self.error = {}, None, None, ""
        self._reading, self._stop = False, threading.Event()
        st = core.load_state().get("rename")
        st = st if isinstance(st, dict) else {}
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(8)
        n = len(self.photos)
        lay.addWidget(QtWidgets.QLabel(f"<b>New name for {n} photo{'s' if n != 1 else ''}</b>"))
        self.edit = QtWidgets.QLineEdit(str(st.get("pattern") or RN.FIRST))
        self.edit.setAccessibleName("New name")
        self.edit.setToolTip("Type any text, and add parts that differ for each photo with the buttons below")
        lay.addWidget(self.edit)
        lay.addWidget(wrap(*(button(label, lambda _=False, p=part: self._add(p), TIPS[part]) for part, label in RN.PARTS)))
        self.start = QtWidgets.QSpinBox()
        self.start.setRange(0, 999999)
        self.start.setAccessibleName("First number")
        self.digits = QtWidgets.QSpinBox()
        self.digits.setRange(1, 8)
        self.digits.setToolTip("4 gives 0001, 0002 and so on")
        self.digits.setAccessibleName("Digits")
        for box, key, usual in ((self.start, "start", 1), (self.digits, "digits", 4)):
            try:
                box.setValue(int(st.get(key, usual)))
            except (TypeError, ValueError):
                box.setValue(usual)
        self.order = QtWidgets.QComboBox()
        self.order.addItem("Order in the Library", RN.SHOWN)
        self.order.addItem("Time taken", RN.TAKEN)
        self.order.setCurrentIndex(max(0, self.order.findData(st.get("order"))))
        self.order.setAccessibleName("Number the photos by")
        self.numbers = hbox(hint("Number from", wrap=False), self.start,
                            hint("Digits", wrap=False), self.digits, hint("Follow", wrap=False), self.order, spacing=8)
        lay.addWidget(self.numbers)
        self.list = QtWidgets.QTreeWidget()
        self.list.setHeaderLabels(["Name now", "New name"])
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.list.setAccessibleName("Names now and new names")
        self.list.header().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        lay.addWidget(self.list, 1)
        self.note = hint("")
        lay.addWidget(self.note)
        lay.addWidget(hint("Edits, ratings, keywords and filter tags stay with the photos, and a RAW and its JPEG keep the "
                           "same name. Exported copies keep the names they have. You can undo this."))
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.ok = accent(button("Rename"))
        bb.addButton(self.ok, QtWidgets.QDialogButtonBox.AcceptRole)
        self.ok.setDefault(True)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.timer = QtCore.QTimer(self)                 # not at every letter
        self.timer.setSingleShot(True)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self._show)
        self.edit.textChanged.connect(self._changed)
        self.start.valueChanged.connect(self._changed)
        self.digits.valueChanged.connect(self._changed)
        self.order.currentIndexChanged.connect(self._changed)
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        self.finished.connect(lambda _=0: self._stop.set())
        guard_all(self)
        self.resize(660, 620)
        self.edit.setFocus()
        self._changed()

    def _add(self, part):
        self.edit.insert("{" + part + "}")
        self.edit.setFocus()

    def _changed(self, *_):
        self.plan = None                                # what is shown is out of date
        self.ok.setEnabled(False)
        self.timer.start()

    def _choices(self):
        return {"pattern": self.edit.text(), "start": self.start.value(), "digits": self.digits.value(),
                "order": self.order.currentData()}

    def _show(self):
        o = self._choices()
        self.numbers.setEnabled("{number}" in o["pattern"])
        if "{number}" not in o["pattern"]:
            o["order"] = RN.SHOWN
        wrong = self.error or RN.problem(o["pattern"])
        if wrong:
            self.note.setText(wrong)
            return
        if self.books is None or (RN.needs_reading(o["pattern"], o["order"]) and not self.about):
            self._read(RN.needs_reading(o["pattern"], o["order"]))
            return
        plan = RN.plan(self.entries, o["pattern"], o["start"], o["digits"], o["order"], self.about, self.books)
        if plan["problem"]:
            self.note.setText(plan["problem"])
            return
        self.plan = plan
        items = []
        for r in plan["rows"][:MOST_SHOWN]:
            same = tuple(f.name for f in r.files) == r.names
            it = QtWidgets.QTreeWidgetItem([" + ".join(f.name for f in r.files), "no change" if same else " + ".join(r.names)])
            it.setToolTip(0, str(r.files[0]))
            it.setToolTip(1, "\n".join(r.names))
            it.setDisabled(same)
            items.append(it)
        self.list.clear()
        self.list.addTopLevelItems(items)
        n, bits = plan["changed"], []
        if not n:
            bits.append("The photos have these names already.")
        if len(plan["rows"]) > MOST_SHOWN:
            bits.append(f"The first {MOST_SHOWN} of {len(plan['rows'])} are shown.")
        if plan["taken"]:
            k = plan["taken"]
            bits.append(f"{k} name{'s were' if k != 1 else ' was'} in use, so a number was put behind {'them' if k != 1 else 'it'}.")
        if plan["unsure"]:
            k = plan["unsure"]
            bits.append(f"{k} photo{'s do' if k != 1 else ' does'}n't say when {'they were' if k != 1 else 'it was'} taken: "
                        "the file's own date is used.")
        self.note.setText(" ".join(bits))
        self.ok.setText(f"Rename {n} photo{'s' if n != 1 else ''}" if n else "Rename")
        self.ok.setEnabled(n > 0)

    def _read(self, photos_too):
        """Read the folders, and the photos if their date or camera is needed, in the background."""
        if self._reading:
            return
        self._reading = True
        self.note.setText("Reading the photos...")
        photos, stop, bridge = self.photos, self._stop, self.bridge
        done = self.about

        def work():
            about, books, err = dict(done), None, ""
            try:
                books = RN.books_of(photos)
                for i, (files, _tag) in enumerate(photos if photos_too else ()):
                    if stop.is_set():
                        return
                    about[str(files[0])] = RN.read(files[0])
                    if i % 20 == 19:
                        bridge.message.emit("progress", (i + 1, len(photos)))
            except Exception as e:
                core.alog(f"Rename: couldn't read the photos: {e}", "error", exc=True)
                err = f"Couldn't read the photos: {plain_reason(e)}."
            try:
                bridge.message.emit("read", (about, books, err))
            except RuntimeError:                        # closed meanwhile
                pass
        threading.Thread(target=work, daemon=True, name="rename-read").start()

    def _on_message(self, kind, payload):
        if kind == "progress":
            self.note.setText("Reading the photos: {} of {}".format(*payload))
        elif kind == "read":
            self._reading = False
            self.about, self.books, self.error = payload
            self._show()

    def accept(self):
        if self.plan is None or not self.plan["changed"]:
            return                                      # Enter while the names are being worked out
        core.save_state({"rename": self._choices()})
        super().accept()


class Working(QtWidgets.QDialog):
    """Shown while photos are being renamed: nothing else can be done with them until then."""

    def __init__(self, parent, text, n):
        super().__init__(parent)
        self.setWindowTitle("Rename")
        self.setWindowModality(Qt.ApplicationModal)
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)
        self.over = False
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(QtWidgets.QLabel(text))
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, n)
        self.bar.setMinimumWidth(320)
        lay.addWidget(self.bar)

    def end(self):
        self.over = True
        self.close()
        self.deleteLater()

    def reject(self):                                   # Esc
        if self.over:
            super().reject()

    def closeEvent(self, e):
        if self.over:
            super().closeEvent(e)
        else:
            e.ignore()
