"""The windows for your own lenses: asking which lens photos were taken with, the list of lenses, and one lens with
the search for its profile. What they are and where they are kept is in my_lenses.py."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import core
from . import lenses as LN
from . import my_lenses as ML
from .widgets import Bridge, ScaledImage, accent, button, guard_all, hbox, hint, in_background, np_to_qimage

Qt = QtCore.Qt
FITS = {2: "looks like this lens", 1: "same maker and numbers", 0: "same numbers, another maker"}
FITS_LENGTH = {2: "looks like this lens", 1: "same maker and focal length", 0: "same focal length, another maker"}


def _number(top, name, unit="", empty="Not known", decimals=1):
    w = QtWidgets.QDoubleSpinBox()
    w.setRange(0, top)
    w.setDecimals(decimals)
    w.setSpecialValueText(empty)
    w.setSuffix(unit)
    w.setAccessibleName(name)
    w.setMinimumWidth(110)
    return w


class EditLensDialog(QtWidgets.QDialog):
    """One lens: its name, its numbers and its profile. lens: the saved one once it is accepted."""

    def __init__(self, parent, lens=None):
        super().__init__(parent)
        self.lens, self.profile, self._searching = lens, lens["profile"] if lens else None, 0
        self._sure = True                                 # the aperture was known when the profiles were searched
        self.setWindowTitle("Change lens" if lens else "Add a lens")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(8)
        self.name = QtWidgets.QLineEdit(lens["name"] if lens else "")
        self.name.setPlaceholderText("For example Soligor 35mm f/2.8")
        self.name.setAccessibleName("Name of the lens")
        self.focal = [_number(2000, "Shortest focal length", " mm"), _number(2000, "Longest focal length", " mm", "Not a zoom")]
        self.widest = [_number(64, "Widest aperture"), _number(64, "Widest aperture at the longest focal length", "", "The same")]
        for w in self.widest:
            w.setPrefix("f/")
        self.widest[0].setSpecialValueText("Not known")
        form = QtWidgets.QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Focal length", hbox(self.focal[0], hint("to", wrap=False), self.focal[1], None))
        form.addRow("Widest aperture", hbox(self.widest[0], hint("to", wrap=False), self.widest[1], None))
        lay.addLayout(form)
        lay.addWidget(hint("The numbers are filled in from the name if it has them. Several copies of a lens, or one with an "
                           "adapter, can be told apart by their names."))
        lay.addWidget(QtWidgets.QLabel("<b>Correction profile</b>"))
        lay.addWidget(hint("For distortion, dark corners and colour fringing in Develop. The hotspot and light leaks aren't in any "
                           "profile: Unveil learns those from your photos."))
        self.search_btn = button("Search online for a profile", self.search,
                                 "Search the lens database of the Lensfun project. It is downloaded once (1.5 MB) and searched on this "
                                 "computer")
        self.web_btn = button("Look it up on the web", self.web, "Search the web for this lens's numbers, in your web browser")
        lay.addWidget(hbox(self.search_btn, self.web_btn, None))
        self.found = QtWidgets.QListWidget()
        self.found.setAccessibleName("Profiles")
        self.found.setMinimumHeight(130)
        lay.addWidget(self.found, 1)
        self.note = hint("")
        lay.addWidget(self.note)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.ok = accent(button("Save lens"))
        self.ok.setDefault(True)
        bb.addButton(self.ok, QtWidgets.QDialogButtonBox.AcceptRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        if lens:
            a, b = lens["focal"]
            f, g = lens["widest"]
            for w, v in zip((*self.focal, *self.widest), (a, b if b != a else 0, f, g if g != f else 0)):
                w.setValue(v)
        self._typed = {w for w in (*self.focal, *self.widest) if w.value()}      # numbers typed by hand stay
        if lens and self.focal[0].value():
            self._typed.update(self.focal)
        for w in (*self.focal, *self.widest):
            w.valueChanged.connect(lambda v, w=w: self._typed.add(w) if v else self._typed.discard(w))
        for w in self.focal:                                  # a lens without a zoom has one widest aperture
            w.valueChanged.connect(lambda _=0: self._one_or_two())
        self.name.textChanged.connect(lambda _="": self._fill_numbers())
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        self._show([])
        self.found.currentRowChanged.connect(lambda _=0: self._fill_numbers())
        if self.profile:
            self._fill_numbers()                          # (a lens that was saved without its aperture)
        self._one_or_two()
        guard_all(self)
        self.resize(600, 560)
        self.name.setFocus()

    def _fill_numbers(self):
        """The numbers that weren't typed: from the name, and an aperture it doesn't have from the chosen profile."""
        a, b, f, g = ML.parse(self.name.text())
        if not f:
            f, g = ML.widest_of(self.chosen())
        for w, v in zip((*self.focal, *self.widest), (a, b if b != a else 0, f, g if g != f else 0)):
            if w not in self._typed and not (w is self.widest[1] and self.widest[0] in self._typed):
                w.blockSignals(True)
                w.setValue(v or 0)
                w.blockSignals(False)
        self._one_or_two()

    def _one_or_two(self):
        a, b = (w.value() for w in self.focal)
        self.widest[1].setEnabled(bool(b and b != a))

    def numbers(self):
        a, b = (w.value() for w in self.focal)
        f, g = (w.value() for w in self.widest)
        return [a, b or a], [f, g or f]

    def _show(self, found):
        """The profiles to choose from; the one it has stays in the list."""
        self.found.blockSignals(True)
        self.found.clear()
        self.found.addItem("No profile")
        mine = [(None, self.profile)] if self.profile else []
        for fit, p in mine + [x for x in found if not (self.profile and x[1]["model"] == self.profile["model"]
                                                       and x[1]["maker"] == self.profile["maker"])]:
            has = ", ".join(w for k, w in (("dist", "distortion"), ("vig", "dark corners"), ("tca", "colour fringing")) if p.get(k))
            it = QtWidgets.QListWidgetItem(f"{p['maker']} {p['model']}" if not p["model"].lower().startswith(p["maker"].lower())
                                           else p["model"])
            it.setText(f"{it.text()}  ({'in use' if fit is None else FITS[fit] if self._sure else FITS_LENGTH[fit]}; {has})")
            it.setData(Qt.UserRole, p)
            self.found.addItem(it)
        self.found.setCurrentRow(1 if mine else 0)
        self.found.blockSignals(False)

    def search(self, *_):
        focal, widest = self.numbers()
        if not self.name.text().strip() or not focal[0]:
            self.note.setText("Fill in the name and the focal length first.")
            return
        from .model_download import ensure
        if not ensure(self, ML.DATABASE, "Unveil can search the Lensfun project's database of lenses."):
            return
        self.profile, self._sure = self.chosen(), bool(widest[0])
        self._searching += 1
        n, name = self._searching, self.name.text()
        self.search_btn.setEnabled(False)
        self.note.setText("Searching...")

        def work():
            try:
                self.bridge.message.emit("found", (n, ML.search(name, focal, widest)))
            except Exception as e:
                core.alog(f"Lens search failed: {e}", "warning", exc=True)
                self.bridge.message.emit("failed", (n, str(e)))
        in_background(work, self, "lens-search")

    def _on_message(self, kind, payload):
        n, got = payload
        if n != self._searching:
            return
        self.search_btn.setEnabled(True)
        if kind == "failed":
            self.note.setText(f"The search failed: {got}")
            return
        self._show(got)
        best = max((fit for fit, _p in got), default=-1)
        k = len(got)
        self.note.setText(
            "The database has no profile for this lens, or for another one with these numbers. You can use the lens without "
            "one, and Unveil can learn its hotspot and dark corners from your photos." if best < 0 else
            "This lens seems to be in the database. Choose its profile above." if best == 2 else
            f"This lens isn't in the database. {'These have' if k > 1 else 'This one has'} the same focal length{' and aperture' if self._sure else ''}, but "
            "distortion can be quite different. It is safest to choose none and let Unveil learn the hotspot and dark corners "
            "from your photos.")

    def web(self, *_):
        if self.name.text().strip():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl(ML.web_address(self.name.text().strip())))
        else:
            self.note.setText("Fill in the name first.")

    def chosen(self):
        it = self.found.currentItem()
        return it.data(Qt.UserRole) if it else None

    def accept(self):
        focal, widest = self.numbers()
        try:
            self.lens = ML.store().put(self.name.text(), focal, widest, self.chosen(), self.lens and self.lens["id"])
        except (ValueError, OSError) as e:
            self.note.setText(str(e))
            return
        super().accept()


class MyLensesDialog(QtWidgets.QDialog):
    """The user's own lenses."""

    def __init__(self, parent, main):
        super().__init__(parent)
        self.main = main
        self.setWindowTitle("My lenses")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(8)
        lay.addWidget(hint("Lenses that the camera doesn't recognise, such as manual ones on an adapter. Set them for photos in the "
                           "Library with Set lens. Each lens has its own hotspot, dark corners and light leak maps."))
        self.list = QtWidgets.QTreeWidget()
        self.list.setHeaderLabels(["Lens", "Numbers", "Profile", "Photos", "Learned"])
        self.list.setRootIsDecorated(False)
        self.list.setAccessibleName("My lenses")
        self.list.itemDoubleClicked.connect(lambda *_: self.edit())
        self.list.currentItemChanged.connect(lambda *_: self._buttons())
        h = self.list.header()
        h.setStretchLastSection(True)
        h.setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        lay.addWidget(self.list, 1)
        self.note = hint("")
        lay.addWidget(self.note)
        self.edit_btn = button("Change...", self.edit, "Its name, its numbers and its profile")
        self.learn_btn = button("Learn from its photos", self.learn, "Put the photos taken with this lens in Clean > Learn a lens. It "
                                "takes 8 or more ordinary photos with the same filter tag")
        self.del_btn = button("Delete", self.delete, "Forget this lens. Its photos and its flat fields stay")
        lay.addWidget(hbox(accent(button("Add a lens...", self.add)), self.edit_btn, self.learn_btn, self.del_btn, None))
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.refresh()
        guard_all(self)
        self.resize(820, 460)

    def refresh(self, id_=None):
        self.list.clear()
        for x in ML.store().lenses:
            flats, leaks = ML.learned(x)
            got = [f"{n} {one if n == 1 else more}" for n, one, more in (
                (len(flats), "flat field", "flat fields"), (len(leaks), "light leak map", "light leak maps")) if n]
            photos = sum(v["lens"] == x["id"] for v in ML.store().photos.values())
            it = QtWidgets.QTreeWidgetItem([x["name"], ML.words(x), x["profile"]["model"] if x["profile"] else "None",
                                            str(photos), ", ".join(got) or "Nothing yet"])
            it.setData(0, Qt.UserRole, x["id"])
            self.list.addTopLevelItem(it)
            if x["id"] == id_:
                self.list.setCurrentItem(it)
        if self.list.currentItem() is None and self.list.topLevelItemCount():
            self.list.setCurrentItem(self.list.topLevelItem(0))
        self._buttons()

    def _buttons(self):
        for b in (self.edit_btn, self.learn_btn, self.del_btn):
            b.setEnabled(self.current() is not None)

    def current(self):
        it = self.list.currentItem()
        return ML.store().get(it.data(0, Qt.UserRole)) if it else None

    def _open(self, lens):
        d = EditLensDialog(self, lens)
        if d.exec() == QtWidgets.QDialog.Accepted:
            self.refresh(d.lens["id"])
        d.deleteLater()

    def add(self, *_):
        self._open(None)

    def edit(self, *_):
        if self.current():
            self._open(self.current())

    def delete(self, *_):
        x = self.current()
        if x and QtWidgets.QMessageBox.question(
                self, "Delete lens", f"Delete {x['name']}? Its photos won't have a lens any more. Its flat fields and light leak "
                "maps stay, and are used again if you add a lens with the same name.") == QtWidgets.QMessageBox.Yes:
            ML.store().delete(x["id"])
            self.refresh()

    def learn(self, *_):
        x = self.current()
        files = ML.store().taken_with(x["id"]) if x else []
        if not files:
            self.note.setText("No photos were set to this lens yet. Select them in the Library and choose Set lens.")
            return
        clean = self.main.clean
        if clean.send_to(clean.learn, files) is None:
            self.note.setText("Learn a lens is busy in the Clean tab. Try again when it has finished.")
            return
        self.main.tabs.setCurrentWidget(clean)
        self.accept()


class LensDialog(QtWidgets.QDialog):
    """Which lens were these photos taken with? photos: [(path, {"lens", "focal", "fnumber"} or None)] for
    my_lenses.put_photos, once it is accepted: those whose answer changed."""

    def __init__(self, parent, files, main, after_import=False):
        super().__init__(parent)
        self.main, self.files, self.photos = main, [Path(f) for f in files], []
        self.setWindowTitle("Which lens?")
        n = len(self.files)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(8)
        lay.addWidget(QtWidgets.QLabel(f"<b>{'The new photo doesn' if n == 1 else f'{n} new photos don'}'t say which lens "
                                       f"{'it was' if n == 1 else 'they were'} taken with</b>" if after_import else
                                       f"<b>Lens for {n} photo{'s' if n != 1 else ''}</b>"))
        lay.addWidget(hint("Unveil needs the lens to choose the right hotspot and light leak map. If you changed lenses, select the "
                           "photos of one lens (Shift+click or Ctrl+click), choose the lens, and go on with the next."))
        store = ML.store()
        self.was = [store.of(f) for f in self.files]
        self.now = [dict(x) if x else None for x in self.was]
        self.meta = [None] * n
        self.list = QtWidgets.QTreeWidget()
        self.list.setHeaderLabels(["Photo", "Taken", "Exposure", "Lens"])
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.list.setAccessibleName("Photos and their lens")
        for i, f in enumerate(self.files):
            it = QtWidgets.QTreeWidgetItem([f.name, "", "", ""])
            it.setData(0, Qt.UserRole, i)
            self.list.addTopLevelItem(it)
        for c, w in enumerate((150, 130, 130)):
            self.list.setColumnWidth(c, w)
        self.big = ScaledImage(180)
        self.big.setMinimumWidth(240)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.list, 3)
        row.addWidget(self.big, 1)
        lay.addLayout(row, 1)
        self.box = QtWidgets.QComboBox()
        self.box.setAccessibleName("Lens")
        self.box.setMinimumWidth(240)
        self.focal = _number(2000, "Focal length", " mm")
        self.focal.setToolTip("The focal length the zoom was set to")
        self.stop = QtWidgets.QComboBox()
        self.stop.setAccessibleName("Aperture")
        self.stop.addItem("As recorded, or not known", None)
        for f in ML.STOPS:
            self.stop.addItem(f"f/{f:g}", f)
        self.stop.setToolTip("Hotspots depend on the aperture. If you remember it, Unveil can choose more exactly.\n"
                             "Manual lenses don't tell the camera")
        form = QtWidgets.QFormLayout()
        form.addRow("Lens", hbox(self.box, button("Add a lens...", self.add), None))
        form.addRow("Focal length", hbox(self.focal, None))
        form.addRow("Aperture", hbox(self.stop, None))
        lay.addLayout(form)
        bb = QtWidgets.QDialogButtonBox()
        self.ok = accent(button("Save"))
        self.ok.setDefault(True)
        bb.addButton(self.ok, QtWidgets.QDialogButtonBox.AcceptRole)
        bb.addButton("Not now" if after_import else "Cancel", QtWidgets.QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._fill()
        self.box.activated.connect(lambda _=0: self._lens_chosen())
        self.focal.valueChanged.connect(lambda _=0: self._set("focal", self.focal.value() or None))
        self.stop.activated.connect(lambda _=0: self._set("fnumber", self.stop.currentData()))
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        self._closed, self._showing = False, None
        self.finished.connect(self._over)
        self.list.itemSelectionChanged.connect(self._selected)
        self.list.currentItemChanged.connect(lambda *_: self._picture())
        guard_all(self)
        self.resize(860, 600)
        if n:
            self.list.setCurrentItem(self.list.topLevelItem(0))
        self.list.selectAll()
        in_background(self._read, self, "lens-photos")

    def _over(self, *_):
        self._closed = True

    # ------------------------------------------------------------ reading the photos
    def _read(self):
        for i, f in enumerate(self.files):
            if self._closed:
                return
            try:
                m = LN._recorded(f)
            except Exception:
                m = {}
            self.bridge.message.emit("meta", (i, m))

    def _picture(self):
        i = self._rows(True)
        if i is None:
            return
        self._showing = f = self.files[i]
        self.big.clear()

        def work():
            from . import ir_thumbs as IT
            time.sleep(0.1)
            if self._showing != f or self._closed:            # arrowing past it
                return
            try:
                self.bridge.message.emit("picture", (f, np_to_qimage(IT.picture(f, (), 500))))
            except Exception:
                pass
        in_background(work, self, "lens-picture")

    def _on_message(self, kind, payload):
        if kind == "meta":
            i, self.meta[payload[0]] = payload
            self._row(i)
        elif kind == "picture" and payload[0] == self._showing:
            self.big.set_image(QtGui.QPixmap.fromImage(payload[1]))

    # ------------------------------------------------------------ showing and choosing
    def _rows(self, current=False):
        if current:
            it = self.list.currentItem()
            return it.data(0, Qt.UserRole) if it else None
        return [it.data(0, Qt.UserRole) for it in self.list.selectedItems()]

    def _row(self, i):
        it, m, d = self.list.topLevelItem(i), self.meta[i] or {}, self.now[i]
        it.setText(1, str(m.get("taken") or "")[:16])
        t = m.get("exposure")
        f = (d or {}).get("fnumber") or m.get("fnumber")
        it.setText(2, "  ".join(x for x in (f"1/{round(1 / t)} s" if t and t < 0.3 else f"{t:g} s" if t else "",
                                            f"f/{f:g}" if f else "", f"ISO {m['iso']:g}" if m.get("iso") else "") if x))
        lens = ML.store().get(d["lens"]) if d else None
        it.setText(3, (lens["name"] + (f", {d['focal']:g} mm" if d.get("focal") and lens["focal"][0] != lens["focal"][1] else ""))
                   if lens else m.get("lens") or "Not set")

    def _fill(self, id_=""):
        self.box.clear()
        self.box.addItem("As recorded, or not known", "")
        for x in ML.store().lenses:
            self.box.addItem(x["name"], x["id"])
        self.box.setCurrentIndex(max(0, self.box.findData(id_)))
        self._ready()

    def _ready(self):
        lens = ML.store().get(self.box.currentData() or "")
        self.focal.setEnabled(bool(lens and lens["focal"][0] != lens["focal"][1]))
        self.stop.setEnabled(lens is not None)

    def _selected(self):
        """Show what the selected photos have, if it is the same for all."""
        rows = [self.now[i] or {} for i in self._rows()]
        same = lambda k: rows[0].get(k) if rows and len({d.get(k) for d in rows}) == 1 else None  # noqa: E731
        self.box.setCurrentIndex(max(0, self.box.findData(same("lens") or "")))
        self.focal.blockSignals(True)
        self.focal.setValue(same("focal") or 0)
        self.focal.blockSignals(False)
        self.stop.setCurrentIndex(max(0, next((k for k in range(self.stop.count()) if self.stop.itemData(k) == same("fnumber")), 0)))
        self._ready()

    def _lens_chosen(self):
        id_ = self.box.currentData()
        for i in self._rows():
            self.now[i] = {"lens": id_, "focal": None, "fnumber": (self.now[i] or {}).get("fnumber")} if id_ else None
            self._row(i)
        self._selected()

    def _set(self, what, value):
        for i in self._rows():
            if self.now[i]:
                self.now[i][what] = value
                self._row(i)

    def add(self, *_):
        d = EditLensDialog(self)
        if d.exec() == QtWidgets.QDialog.Accepted:
            self._fill(d.lens["id"])
            self._lens_chosen()
        d.deleteLater()

    def accept(self):
        keys = ("lens", "focal", "fnumber")
        plain = lambda d: tuple((d or {}).get(k) or None for k in keys)  # noqa: E731
        self.photos = [(f, now) for f, was, now in zip(self.files, self.was, self.now) if plain(was) != plain(now)]
        super().accept()
