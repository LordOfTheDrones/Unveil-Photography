"""The Library's People window: finds faces in the open photos, shows the ones that look like the
same person together, and takes a name for them. Also the box that turns this on."""
from __future__ import annotations

import threading
import time

from PySide6 import QtCore, QtGui, QtWidgets

from . import albums as AL
from . import core
from . import models as MD
from . import people as PP
from .widgets import Bridge, COLORS, GridDelegate, accent, button, even, flat, guard_all, hbox, hint, np_to_qimage, splitter
from ir_files import plain_reason

Qt = QtCore.Qt
DATA = Qt.UserRole + 1
FACE = 96                         # a face in the grid, pixels
MOST_SHOWN = 400                  # faces shown of one person
ONCE = "once"                     # the row with the faces that are alone

ABOUT = (
    "Unveil can find the faces in your photos and put the ones that look like the same person together. You give them a "
    "name, and the Library's search then finds that person.<br><br>"
    "<b>Everything stays on this computer.</b> No photo is sent anywhere. The names and a small picture of each face are "
    "kept in Unveil's data folder, not in your photos, and you can delete them at any time.<br><br>"
    "It isn't always right, least of all with small, blurred or turned faces, and it may take a dog for a person. So it "
    "only suggests: names always come from you.<br><br>"
    "This is optional: you don't have to turn it on, and the rest of Unveil works without it.")


class PeopleWork(QtCore.QObject):
    """Looks for faces in the background; goes on when the window is closed."""
    progress = QtCore.Signal(int, int)
    done = QtCore.Signal(str, bool)                # what to say, whether something went wrong

    def __init__(self, parent):
        super().__init__(parent)
        self.left, self.t0 = 0, 0.0
        self.stop = threading.Event()
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)

    def start(self, files):
        if self.left or not files:
            return
        self.left, self.t0 = len(files), time.time()
        self.stop = stop = threading.Event()
        self.progress.emit(0, len(files))
        shown = [0.0]

        def tell(i, n):
            if time.time() - shown[0] > 0.2:
                shown[0] = time.time()
                self.bridge.message.emit("progress", (i, n))

        def work():
            try:
                done, found, failed = PP.scan(PP.store().unread(files), tell, stop)
                for f, e in failed:
                    core.alog(f"People: couldn't read {f}: {e}", "warning")
                core.alog(f"People: {found} faces in {done} photos")
                text = f"Found {found} face{'s' if found != 1 else ''} in {done} photo{'s' if done != 1 else ''}."
                if stop.is_set():
                    text = f"Stopped. {text}"
                if failed:
                    text += f" {len(failed)} couldn't be read (the log says why)."
                self.bridge.message.emit("done", (text, bool(failed)))
            except Exception as e:
                core.alog(f"People: looking for faces failed: {e}", "error", exc=True)
                self.bridge.message.emit("done", (f"Couldn't look for faces: {plain_reason(e)}", True))
        threading.Thread(target=work, daemon=True, name="people-scan").start()

    def _on_message(self, kind, payload):
        if kind == "progress":
            self.left = payload[1] - payload[0]
            self.progress.emit(*payload)
        else:
            self.left = 0
            self.done.emit(*payload)


def _faces_word(n):
    return f"{n} face{'s' if n != 1 else ''}"


class PeopleDialog(QtWidgets.QDialog):
    showPhotos = QtCore.Signal(str)                # a name: search for it in the Library
    changed = QtCore.Signal()                      # names were given or taken away

    def __init__(self, parent, work, files, place):
        """files: the photos open in the Library; place: what their folder or album is called."""
        super().__init__(parent)
        self.setWindowTitle("People")
        self.work, self.files, self.place = work, files, place
        self._undo = []                            # [(what it was, state, names)]
        self._filling, self._keep = 0, None        # which filling of the list is awaited; the row to select then
        self._icons, self.names = {}, {}
        self._said = ""                            # what the search for faces found
        self._stop = threading.Event()             # of the download
        self.downloading = False
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        self.pages = QtWidgets.QStackedWidget()
        self.pages.addWidget(self._about_page())
        self.pages.addWidget(self._people_page())
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(self.pages)
        work.progress.connect(self._progress)
        work.done.connect(self._scanned)
        self.finished.connect(lambda _=0: self._stop.set())
        guard_all(self)
        self.resize(940, 660)
        self._page()

    # ------------------------------------------------------------ turning it on
    def _about_page(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(60, 30, 60, 30)
        lay.addStretch(1)
        head = QtWidgets.QLabel("Find people in your photos")
        head.setProperty("title", True)
        lay.addWidget(head)
        text = QtWidgets.QLabel(ABOUT)
        text.setWordWrap(True)
        lay.addWidget(text)
        lay.addSpacing(10)
        self.size_lbl = hint("")
        self.size_lbl.setOpenExternalLinks(True)
        lay.addWidget(self.size_lbl)
        self.bar = QtWidgets.QProgressBar()
        self.bar.hide()
        lay.addWidget(self.bar)
        self.on_btn = accent(button("Turn on", self._turn_on))
        self.no_btn = button("Not now", self.reject)
        lay.addSpacing(10)
        lay.addWidget(hbox(self.on_btn, self.no_btn, None))
        lay.addStretch(2)
        return w

    def _page(self):
        on = PP.is_on()
        self.pages.setCurrentIndex(1 if on else 0)
        if on:
            self.fill()
            return
        n = PP.PACK.missing_bytes()
        self.on_btn.setText(f"Download {n / 1e6:.0f} MB and turn on" if n else "Turn on")
        self.size_lbl.setText((f"This needs one download of {n / 1e6:.0f} MB: " if n else "The model is already downloaded: ") +
                              f"SFace, {PP.PACK.licence} licence, from <a href='{PP.PACK.link}' style='color: {COLORS['accent']}'>"
                              "OpenCV Zoo</a>.")

    def _turn_on(self):
        if PP.PACK.ready():
            PP.turn(True)
            self.changed.emit()
            self._page()
            return
        self.downloading = True
        self._stop.clear()
        self.on_btn.setEnabled(False)
        self.no_btn.setText("Cancel")
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.show()
        bridge, stop = self.bridge, self._stop

        def tell(what, value):
            try:
                bridge.message.emit(what, value)
            except RuntimeError:                        # closed meanwhile
                pass

        def work():
            try:
                PP.PACK.download(lambda n, total: tell("bytes", n / max(1, total)), stop)
                tell("downloaded", "")
            except MD.Stopped:
                pass
            except Exception as e:
                core.alog(f"People: the download failed: {e}", "warning")
                tell("downloaded", str(e))
        threading.Thread(target=work, daemon=True, name="people-download").start()

    def _on_message(self, kind, payload):
        if kind == "bytes":
            self.bar.setValue(int(payload * 1000))
        elif kind == "downloaded":
            self.downloading = False
            self.bar.hide()
            self.on_btn.setEnabled(True)
            self.no_btn.setText("Not now")
            if payload:
                self.size_lbl.setText(payload)
            elif not self._stop.is_set():
                self._turn_on()
        elif kind == "groups":
            token, people, groups, todo, failed = payload
            if token == self._filling and PP.is_on():
                self._scan_row(todo)
                if failed:
                    self.note.setText(failed)
                else:
                    self._show_groups(people, groups)

    # ------------------------------------------------------------ the people
    def _people_page(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.scan_btn = accent(button("Find faces", self._scan))
        self.scan_lbl = hint("")
        row = hbox(self.scan_btn, self.scan_lbl)
        row.layout().setStretch(1, 1)
        lay.addWidget(row)

        self.list = QtWidgets.QListWidget()
        self.list.setAccessibleName("People")
        self.list.setIconSize(QtCore.QSize(48, 48))
        self.list.setSpacing(1)
        self.list.setUniformItemSizes(True)
        self.list.currentItemChanged.connect(lambda *_: self._show_person())
        right = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(right)
        rl.setContentsMargins(10, 0, 0, 0)
        rl.setSpacing(8)
        self.name = QtWidgets.QLineEdit()
        self.name.setPlaceholderText("Who is this?")
        self.name.setAccessibleName("Name")
        self.name.returnPressed.connect(self._give_name)
        self.name.textChanged.connect(lambda _: self._buttons())
        self.known = QtCore.QStringListModel(self)
        c = QtWidgets.QCompleter(self.known, self.name)
        c.setCaseSensitivity(Qt.CaseInsensitive)
        self.name.setCompleter(c)
        self.name_btn = button("Save name", self._give_name)
        self.yes_btn = accent(button("", self._yes))
        rl.addWidget(hbox(self.yes_btn, self.name, self.name_btn))
        self.note = hint("")
        rl.addWidget(self.note)
        self.grid = QtWidgets.QListWidget()
        self.grid.setObjectName("photoGrid")
        self.grid.setAccessibleName("Faces")
        self.grid.setViewMode(QtWidgets.QListView.IconMode)
        self.grid.setIconSize(QtCore.QSize(FACE, FACE))
        self.grid.setGridSize(QtCore.QSize(FACE + 18, FACE + 18))
        self.grid.setResizeMode(QtWidgets.QListView.Adjust)
        self.grid.setMovement(QtWidgets.QListView.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.grid.setItemDelegate(GridDelegate(self.grid))
        self.grid.itemSelectionChanged.connect(self._buttons)
        rl.addWidget(self.grid, 1)
        self.not_btn = button("", self._not_them)
        self.hide_btn = button("Not a person", self._hide, "Take away what isn't a face, or an animal's. With faces selected: "
                                                           "only those; otherwise all that are shown.")
        self.show_btn = button("Show photos", self._show_photos, "Search for this person among the photos open in the Library")
        self.album_btn = button("Make an album", self._album, "An album with this person's photos from every folder")
        rl.addWidget(even(2, self.not_btn, self.hide_btn, self.show_btn, self.album_btn))
        lay.addWidget(splitter(Qt.Horizontal, "people_split", [300, 600], self.list, right), 1)

        self.undo_btn = button("Undo", self._undo_last, "Take back the last change made in this window")
        self.undo_btn.setEnabled(False)
        off = flat(button("Turn off...", self._turn_off, "Stop using this, and choose whether to delete what it found"))
        close = button("Close", self.accept)
        lay.addWidget(hbox(self.undo_btn, off, None, close))
        return w

    def _scan_row(self, todo):
        if self.work.left:
            return                                      # (it tells how far it is)
        self.scan_btn.setText("Find faces")
        looked, faces = PP.store().counts()
        self.scan_btn.setEnabled(todo > 0)
        found = f" {_faces_word(faces)} found so far, in every folder looked at." if looked else ""
        self.scan_lbl.setText(("Open a folder or album in the Library first." if not self.files else
                               f"{todo} photo{'s' if todo != 1 else ''} in {self.place} not looked at yet." if todo else
                               f"Every photo in {self.place} has been looked at.") + found if not self._said else self._said)
        self._said = ""

    def _scan(self):
        if self.work.left:
            self.work.stop.set()
            self.scan_btn.setEnabled(False)
            return
        self.work.start(self.files)

    def _progress(self, i, n):
        self.scan_btn.setText("Stop")
        self.scan_btn.setEnabled(not self.work.stop.is_set())
        self.scan_lbl.setText(f"Looking for faces: photo {i + 1} of {n}. You can close this window meanwhile.")

    def _scanned(self, text, _bad):
        if PP.is_on():
            self._said = text
            self.fill()

    def fill(self, keep=None):
        """Read the people again, and how many photos are left; sorting thousands of faces takes a moment, so in the background.
        keep: the row to select then, ("person", id) or ("group", a face in it)."""
        self._filling += 1
        token, bridge, files = self._filling, self.bridge, self.files
        self._keep = keep or self._row_key()

        def work():
            try:
                got = PP.store().people(), PP.store().groups(), len(PP.store().unread(files)), ""
            except Exception as e:
                core.alog(f"People: couldn't sort the faces: {e}", "error", exc=True)
                got = [], [], 0, f"Couldn't sort the faces: {plain_reason(e)}"
            try:
                bridge.message.emit("groups", (token, *got))
            except RuntimeError:                        # closed meanwhile
                pass
        threading.Thread(target=work, daemon=True, name="people-groups").start()

    def _icon(self, face):
        if face not in self._icons:
            rgb = PP.store().picture(face)
            pm = QtGui.QPixmap(PP.PICTURE, PP.PICTURE)
            pm.fill(Qt.transparent)
            if rgb is not None:
                pm = QtGui.QPixmap.fromImage(np_to_qimage(rgb))
            icon = QtGui.QIcon(pm)
            icon.addPixmap(pm, QtGui.QIcon.Selected)     # (or a selected one is tinted)
            self._icons[face] = icon
        return self._icons[face]

    def _row_key(self):
        it = self.list.currentItem()
        if it is None:
            return None
        kind, person, faces, _like = it.data(DATA)
        return (kind, person if kind == "person" else faces[0] if faces else None)

    def _show_groups(self, people, groups):
        self.names = {i: name for i, name, _f in people}
        self.known.setStringList(list(self.names.values()))
        rows = [("person", i, faces, None, f"{name}\n{_faces_word(len(faces))}") for i, name, faces in people]
        alone = []
        for faces, like in groups:
            like = like if like in self.names else None
            if len(faces) == 1 and like is None:
                alone += faces
                continue
            rows.append(("group", None, faces, like, (f"{self.names[like]}?" if like else "No name yet") + f"\n{_faces_word(len(faces))}"))
        if alone:
            rows.append((ONCE, None, sorted(alone), None, f"Seen once\n{_faces_word(len(alone))}"))
        self.list.blockSignals(True)
        self.list.clear()
        pick = None
        for n, (kind, person, faces, like, text) in enumerate(rows):
            it = QtWidgets.QListWidgetItem(self._icon(faces[0]), text)
            it.setData(DATA, (kind, person, faces, like))
            self.list.addItem(it)
            if self._keep and pick is None and self._keep[0] == kind and (
                    self._keep[1] == person if kind == "person" else self._keep[1] in faces or kind == ONCE):
                pick = n
        if pick is None:                                # the next one to name, or the first
            pick = next((n for n, r in enumerate(rows) if r[0] != "person"), 0)
        self.list.setCurrentRow(pick if rows else -1)
        self.list.blockSignals(False)
        self._show_person()

    def _current(self):
        it = self.list.currentItem()
        return it.data(DATA) if it is not None else (None, None, [], None)

    def _show_person(self):
        kind, person, faces, like = self._current()
        self.grid.blockSignals(True)
        self.grid.clear()
        shown = faces[:MOST_SHOWN]
        paths = PP.store().photos_of(shown) if shown else {}
        for f in shown:
            it = QtWidgets.QListWidgetItem(self._icon(f), "")
            it.setData(DATA, f)
            it.setToolTip(paths.get(f, ""))
            self.grid.addItem(it)
        self.grid.blockSignals(False)
        self.name.setText(self.names[person] if kind == "person" else "")
        more = f" The first {MOST_SHOWN} are shown." if len(faces) > MOST_SHOWN else ""
        self.note.setText({
            None: "Nobody here yet. Click 'Find faces' to look through the photos open in the Library.",
            "person": "Select faces that are someone else, then take them out." + more,
            "group": "Is one of these someone else? Select those faces first: a name then goes to them only." + more,
            ONCE: "Faces that look like no other. Select the ones you know and give them a name." + more}[kind])
        for b in (self.show_btn, self.album_btn):
            b.setVisible(kind == "person")
        self.yes_btn.setVisible(like is not None)
        if like is not None:
            self.yes_btn.setText(f"Yes, {self.names[like]}".replace("&", "&&"))
        self._buttons()

    def _selected(self):
        return [it.data(DATA) for it in self.grid.selectedItems()]

    def _about(self):
        """The faces a button is about: the selected ones, or all of this person or group."""
        kind, _person, faces, _like = self._current()
        return self._selected() or ([] if kind == ONCE else faces)

    def _buttons(self):
        kind, person, faces, like = self._current()
        some, text = self._selected(), self.name.text().strip()
        self.name.setEnabled(kind is not None)
        self.name_btn.setText(f"Name {len(some)} selected" if some else "Save name")
        self.name_btn.setEnabled(bool(text) and bool(self._about()) and not (
            kind == "person" and not some and text == self.names[person]))
        name = self.names[person if kind == "person" else like] if kind == "person" or like is not None else ""
        self.not_btn.setVisible(bool(name))
        self.not_btn.setText(f"Not {name}".replace("&", "&&"))
        self.not_btn.setToolTip(f"The selected faces aren't {name}" if kind == "person" else f"These faces aren't {name}")
        self.not_btn.setEnabled(bool(some) if kind == "person" else bool(faces))
        self.hide_btn.setEnabled(bool(some) if kind in ("person", ONCE) else bool(faces))

    # ------------------------------------------------------------ changes
    def _change(self, what, faces, fn, *args, keep=None):
        """One change, that Undo takes back."""
        st = PP.store()
        before, names = st.state(faces), st.names()
        try:
            out = fn(*args)
        except Exception as e:
            if not isinstance(e, ValueError):
                core.alog(f"People: {what} failed: {e}", "error", exc=True)
            self.note.setText(str(e) if isinstance(e, ValueError) else f"Couldn't save that: {plain_reason(e)}")
            return None
        self._undo.append((what, before, names))
        self._show_undo()
        self.changed.emit()
        self.fill(keep(out) if keep else None)
        return out

    def _show_undo(self):
        self.undo_btn.setEnabled(bool(self._undo))
        self.undo_btn.setToolTip(f"Take back: {self._undo[-1][0]}" if self._undo else "")

    def _undo_last(self):
        if self._undo:
            _what, before, names = self._undo.pop()
            now = PP.store().names()
            PP.store().put_back(before, {i: n for i, n in names.items() if now.get(i) != n})
            self._show_undo()
            self.changed.emit()
            self.fill()

    def _next_group(self, _=None):
        """After naming a group: on to the one below it."""
        it = self.list.item(self.list.currentRow() + 1)
        if it is None:
            return ("none", None)
        kind, person, faces, _like = it.data(DATA)
        return (kind, person if kind == "person" else faces[0])

    def _give_name(self):
        if not self.name_btn.isEnabled():
            return
        kind, person, faces, _like = self._current()
        text, some, st = AL.clean_name(self.name.text()), self._selected(), PP.store()
        if kind == "person" and not some:
            other = st.find(text)
            if other not in (None, person) and QtWidgets.QMessageBox.question(
                    self, "People", f"There is already someone called {self.names[other]}. Are they the same person?") \
                    != QtWidgets.QMessageBox.Yes:
                return
            self._change("a name", faces, st.rename_person, person, text,
                         keep=lambda _: ("person", other if other is not None else person))
            return
        if some or kind == ONCE:
            self._change(f"the name {text}", some, st.give_name, some, text)
        else:
            self._change(f"the name {text}", faces, st.give_name, faces, text, keep=self._next_group)

    def _yes(self):
        _kind, _person, faces, like = self._current()
        some = self._selected()
        if like is not None:
            self._change(f"the name {self.names[like]}", some or faces, PP.store().give_name, some or faces, self.names[like],
                         keep=None if some else self._next_group)

    def _not_them(self):
        kind, person, _faces, like = self._current()
        who, faces = person if kind == "person" else like, self._about()
        if who is not None and faces:
            self._change(f"not {self.names[who]}", faces, PP.store().not_them, faces, who)

    def _hide(self):
        faces = self._about()
        if faces:
            self._change("not a person", faces, PP.store().hide, faces, keep=None if self._selected() else self._next_group)

    def _show_photos(self):
        kind, person, _faces, _like = self._current()
        if kind == "person":
            self.showPhotos.emit(self.names[person])
            self.accept()

    def _album(self):
        kind, person, faces, _like = self._current()
        if kind != "person":
            return
        files = list(dict.fromkeys(PP.store().photos_of(faces).values()))
        name, n = self.names[person], 1
        while AL.store().find(name):
            n += 1
            name = f"{self.names[person]} ({n})"
        try:
            AL.store().create(name, files)
        except (OSError, ValueError) as e:
            self.note.setText(f"Couldn't save the album: {plain_reason(e)}")
            return
        self.note.setText(f"Made the album {name} with {len(files)} photo{'s' if len(files) != 1 else ''}. "
                          "New photos aren't added to it by themselves.")
        self.changed.emit()

    def _turn_off(self):
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, "People", "Turn off finding people?", parent=self)
        box.setInformativeText("Keep the names and faces for when you turn it on again, or delete them and the downloaded "
                               "model for good? Your photos and albums aren't touched.")
        keep = box.addButton("Turn off, keep them", QtWidgets.QMessageBox.AcceptRole)
        gone = box.addButton("Turn off and delete", QtWidgets.QMessageBox.DestructiveRole)
        box.addButton(QtWidgets.QMessageBox.Cancel)
        self.box = box                                  # kept for the self-test
        box.exec()
        if box.clickedButton() in (keep, gone):
            self.turn_off(box.clickedButton() is gone)

    def turn_off(self, delete):
        self.work.stop.set()
        PP.turn(False)
        self._undo.clear()
        self._show_undo()
        if delete:
            self._icons.clear()
            try:
                PP.store().forget_all()
                PP.PACK.remove()
            except Exception as e:
                core.alog(f"People: deleting failed: {e}", "error", exc=True)
                QtWidgets.QMessageBox.warning(self, "People", f"Not everything could be deleted: {plain_reason(e)}")
            core.alog("People: turned off, names and faces deleted")
        self.changed.emit()
        self._page()
