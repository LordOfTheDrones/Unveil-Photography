"""The Check for a hotspot window: measures photos of a plain target taken at several apertures, says
how strong the lens's infrared hotspot is and from which aperture, and makes the flat fields."""
from __future__ import annotations

import html
import threading
import time
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from ir_files import plain_reason, write_text

from . import core
from . import hotspot_log as HL
from . import hotspots as HT
from . import library as LB
from .core import L
from .widgets import Bridge, FileList, ScaledImage, accent, button, guard_all, hint, in_background, np_to_qimage, photo_hub, wrap

Qt = QtCore.Qt
HOW = ("Photograph a matt wall or an overcast sky that fills the photo, out of focus. Take three RAW photos at each "
       "aperture, such as f/1.4, 2.8, 5.6, 8, 11 and 16, and turn the camera a little in between. Nothing may be "
       "overexposed. Several filters at once are fine if the photos are tagged with them.")


LEARN_HOW = ("Choose ordinary photos taken with one lens and filter, the more and the more different the better: 20 or more, "
             "and at least 8 at about the same aperture. What they all have in common is the lens. Photos with sky, snow, "
             "grass or walls help most. Test shots of a plain target are more exact, if you can take them.")


# what flat fields are used for, once they are made
USED = ("RAW photos that fit get their hotspot taken off while they are being cleaned (Clean > Options). For photos you don't "
        "clean, and for the dark corners: open one in Develop, click Retouch, and under Infrared hotspot set Flat field to "
        "Automatic.")


def pick_photos(parent, start="", title="Photos of a plain, evenly lit target"):
    exts = " ".join(f"*{e}" for e in sorted(core.PHOTO_EXTS))
    files, _ = QtWidgets.QFileDialog.getOpenFileNames(parent, title, start,
                                                      f"Photos ({exts});;All files (*)")
    return files


def save_report(parent, folder=""):
    """Ask where, and save what was measured and corrected so far. Returns what to say, "" if cancelled."""
    text = HL.report()
    if not text:
        return "Nothing to report yet: check for a hotspot first, or develop a photo with a correction."
    out, _ = QtWidgets.QFileDialog.getSaveFileName(
        parent, "Save the hotspot report", str(Path(folder) / f"Unveil hotspot report {time.strftime('%Y-%m-%d')}.txt"),
        "Text (*.txt)")
    if not out:
        return ""
    try:
        write_text(Path(out), text)
    except OSError as e:
        return f"The report couldn't be saved: {plain_reason(e, out)}"
    return f"Saved {Path(out).name}."


class LensTools:
    """What the windows and the Clean tab's pages have in common: a list of photos, from as many folders as
    you like, what was measured on them, and the flat fields. made: how many flat fields were made."""
    PAGE = "Check for a hotspot"                   # its name in the Clean tab
    TITLE, HEAD, TEXT = "Check for a hotspot", "Does this lens have an infrared hotspot?", HOW
    PICK, PICK_TIP = "Photos of a plain, evenly lit target", "The photos of the plain target, all apertures together"
    GO, LEARN = "Check", False
    HEADS = (("Aperture", "", 150), ("Photos", "Photos that were measured", 70),
             ("Hotspot", "None: below 3%. Faint: 3 to 5%. Clear: 5 to 15%. Strong: over 15%", 155),
             ("Brighter", "How much brighter the middle is because of the hotspot", 75),
             ("Colour", "How far red, green and blue are apart in the hotspot", 70))
    LIST = "Hotspot at each aperture"
    WORKERS = 0                       # photos measured at the same time; 0: up to 4

    def _setup(self, lay, tag="", start=""):
        self.start, self.made = start, 0
        self.files, self.shots, self.groups, self.busy = [], [], [], False
        self._known = {}                                         # photos that were measured already
        self._stop = threading.Event()
        lay.setSpacing(8)
        lay.addWidget(QtWidgets.QLabel(f"<b>{self.HEAD}</b>"))
        lay.addWidget(hint(self.TEXT))
        self.file_list = FileList()
        self.file_list.setMinimumHeight(200)                     # (room for the picture and its words next to it)
        self.file_list.setAccessibleName("Photos to measure")
        self.file_list.dropped.connect(self.add_paths)
        self.count = hint("", wrap=False)
        self.pick_btn = button("Add photos...", self.pick, self.PICK_TIP + ". Add more from other folders as often as you like")
        self.folder_btn = button("Add folder...", self.pick_folder, "All photos in a folder and the folders in it")
        self.remove_btn = button("Remove selected", self.remove_selected)
        self.clear_btn = button("Clear", self.clear_files, "Empty the list. The photos themselves stay where they are")
        self.go_btn = accent(button(self.GO, self.go, "Measure the photos in the list. Those that were measured before go quickly"))
        self.filter_box = QtWidgets.QComboBox()
        for k, v in LB.FILTERS.items():
            self.filter_box.addItem(v[0], k)
        self.filter_box.setCurrentIndex(max(0, self.filter_box.findData(tag or "")))
        self.filter_box.setToolTip("The filter of the photos that have no filter tag in the Library")
        self.filter_box.setAccessibleName("Filter of photos without a tag")
        self.filter_box.activated.connect(self._regroup)
        self.list = QtWidgets.QTreeWidget()
        self.list.setHeaderLabels([name for name, _tip, _w in self.HEADS])
        self.list.setUniformRowHeights(True)
        self.list.setAccessibleName(self.LIST)
        for i, (_name, tip, w) in enumerate(self.HEADS):
            self.list.headerItem().setToolTip(i, tip)
            self.list.setColumnWidth(i, w)
        self.list.currentItemChanged.connect(self._show_row)
        self.picture = ScaledImage(120)
        self.caption = hint("")
        side = QtWidgets.QWidget()
        sl = QtWidgets.QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.addWidget(self.picture, 1)
        sl.addWidget(self.caption)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(self.file_list, 5)
        row.addWidget(side, 4)
        lay.addLayout(row, 3)
        lay.addWidget(wrap(self.pick_btn, self.folder_btn, self.remove_btn, self.clear_btn, None, self.count))
        self.filter_lbl = hint("Photos without a filter tag:", wrap=False)
        lay.addWidget(wrap(self.filter_lbl, self.filter_box, None, self.go_btn))
        self.odd = []                                            # photos of a zoom lens without a zoom position
        self.odd_lbl = QtWidgets.QLabel("")
        self.odd_lbl.setWordWrap(True)
        self.odd_box = QtWidgets.QWidget()
        ol = QtWidgets.QVBoxLayout(self.odd_box)
        ol.setContentsMargins(0, 4, 0, 4)
        ol.addWidget(self.odd_lbl)
        self.odd_btns = (button("Set their lens...", self.set_odd_lens, "Choose the lens these photos were really taken with, or "
                                "their zoom position. They are measured again after that"),
                         button("Take them off the list", self.drop_odd, "The photos themselves stay where they are"))
        ol.addWidget(wrap(*self.odd_btns, None))
        self.odd_box.hide()
        lay.addWidget(self.odd_box)
        self.list.setMinimumHeight(120)
        lay.addWidget(self.list, 4)
        self.verdict = QtWidgets.QLabel("")
        self.verdict.setWordWrap(True)
        self.verdict.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.verdict)
        self.note = hint("")
        lay.addWidget(self.note)
        self.better_btn = button("Improve existing", self.improve,
                                 "Make better versions of all flat fields you already have, without their photos: light "
                                 "from one side and dips in the middle go, and with 4 or more apertures their colours are "
                                 "corrected with each other. The old ones stay, and Automatic uses the new ones")
        self.bar = QtWidgets.QProgressBar()
        self.bar.hide()
        lay.addWidget(self.bar)
        self.make_btn = accent(button("Make flat fields", self.make_flats,
                                      "One for each aperture in the list. Cleaning takes the hotspot off RAW photos that fit. "
                                      "With Flat field set to Automatic, Develop uses "
                                      "the one that fits each photo, and takes off the hotspot and the dark corners"))
        self.report_btn = button("Save report...", self.save_report,
                                 "A text file with everything that was measured, and which corrections your photos got, "
                                 "to keep or to send. It has photo names and camera settings, but no pictures")
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        self._ready()

    # ------------------------------------------------------------ the photos
    def add_paths(self, paths):
        """Files and folders, added to those in the list. Returns how many were new."""
        new = [f for f in L.expand_paths(paths, recursive=True) if f.suffix.lower() in core.PHOTO_EXTS]
        files, n = L.merge_selection(self.files, new)
        self.put_files(files)
        self.note.setText(f"Added {n} photo{'s' if n != 1 else ''}. Click {self.GO} when the list is complete." if n
                          else "No new photos there.")
        return n

    def put_files(self, files):
        self.files = [str(f) for f in files]
        here = set(self.files)
        self.odd = [f for f in self.odd if f in here]
        self._show_files()
        self._ready()

    def _show_files(self):
        folders = {str(Path(f).parent) for f in self.files}
        why = {s["path"]: s["problem"] for s in self.shots if s["problem"]}
        why.update(dict.fromkeys(self.odd, "no zoom position"))
        self.file_list.clear()
        for f in self.files:
            p = Path(f)
            it = QtWidgets.QListWidgetItem(p.name + (f"  in {p.parent.name}" if len(folders) > 1 else "")
                                           + (f"  (left out: {why[f]})" if f in why else ""))
            it.setToolTip(f)
            self.file_list.addItem(it)
        n = len(self.files)
        self.count.setText("" if not n else f"{n} photo{'s' if n != 1 else ''}"
                           + (f" from {len(folders)} folders" if len(folders) > 1 else ""))

    def pick(self):
        files = pick_photos(self, self.start, self.PICK)
        if files:
            self.start = str(Path(files[0]).parent)
            self.add_paths(files)

    def pick_folder(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Choose a folder with photos", self.start)
        if d:
            self.start = d
            self.add_paths([d])

    def remove_selected(self):
        rows = {self.file_list.row(it) for it in self.file_list.selectedItems()}
        self.put_files([f for i, f in enumerate(self.files) if i not in rows])

    def clear_files(self):
        self.put_files([])

    def photos_renamed(self, new):
        """new(path): the photo's new path, or None when it kept its name."""
        if any(new(f) for f in self.files):
            self.odd = [new(f) or f for f in self.odd]
            self.put_files([new(f) or f for f in self.files])

    def go(self):
        if self.busy:
            self.stop()
            self.go_btn.setEnabled(False)
            self.note.setText("Stopping...")
        elif self.files:
            self.check(self.files)

    def stop(self):
        self._stop.set()

    # ------------------------------------------------------------ work in the background
    def _ready(self):
        for b in (self.pick_btn, self.folder_btn, self.file_list):
            b.setEnabled(not self.busy)
        for b in (self.remove_btn, self.clear_btn):
            b.setEnabled(not self.busy and bool(self.files))
        self.go_btn.setText("Stop" if self.busy else self.GO)
        self.go_btn.setEnabled(self.busy or bool(self.files))
        self.filter_box.setEnabled(not self.busy)
        self.report_btn.setEnabled(not self.busy)
        self.better_btn.setEnabled(not self.busy)
        self.make_btn.setEnabled(not self.busy and self._can_make())
        self.odd_box.setVisible(bool(self.odd))
        for b in self.odd_btns:
            b.setEnabled(not self.busy)
        self.bar.setVisible(self.busy)

    def _can_make(self):
        return bool(HT.can_make(self.groups))

    def _actions(self):
        return self.make_btn, self.better_btn, self.report_btn

    def _run(self, fn):
        if self.busy:
            return
        self.busy = True
        self._stop = threading.Event()                           # (each run has its own)
        self.bar.setRange(0, 0)
        self._ready()

        def send(kind, payload):
            try:
                self.bridge.message.emit(kind, payload)
            except RuntimeError:                                 # closed meanwhile
                pass

        def work():
            try:
                fn(send)
            except Exception as e:
                core.alog(f"Hotspot check failed: {e}", "error", exc=True)
                send("failed", str(e))
        in_background(work, self, "hotspot-check")

    def check(self, files):
        """Measure these photos: they become the list."""
        self.put_files(files)
        files, tag, known = self.files, self.filter_box.currentData(), self._known
        self.note.setText(f"Measuring {len(files)} photo{'s' if len(files) != 1 else ''}...")

        def work(send):
            def one(f):
                key = self._key(f, tag)
                if key not in known:
                    known[key] = self._look(f, tag)
                return known[key]
            shots, stop = [], self._stop
            LB.tags()                                            # (read once, before several ask for them)
            for s in HT.each(one, files, stop, self.WORKERS):
                shots.append(s)
                send("progress", (len(shots), len(files)))
            if len(shots) < len(files):
                send("stopped", len(shots))
                return
            self._put_together(send, shots, tag)
        self._run(work)

    def _key(self, path, tag):
        """What a photo's measurement depends on."""
        try:
            at = Path(path).stat().st_mtime_ns
        except OSError:
            at = None
        own = LB.tags().get(path)
        from . import my_lenses as ML
        return str(path), at, own, str(ML.store().of(path)), tag if self.LEARN and not own else ""

    def _look(self, path, _tag):
        return HT.look(path)

    def _put_together(self, send, shots, tag):
        gs = HT.groups(shots, tag, self.LEARN)
        HL.checked(shots, gs, self.LEARN)
        send("measured", (shots, gs))

    def set_odd_lens(self, *_):
        from . import my_lenses as ML
        from .lens_window import LensDialog
        d = LensDialog(self, self.odd, self.window())
        photos = d.photos if d.exec() == QtWidgets.QDialog.Accepted else []
        d.deleteLater()
        if photos:
            self.note.setText("Saving the lens...")

            def work(send):
                ML.store().put_photos(photos)
                send("lenses", [str(p) for p, _lens in photos])
            self._run(work)

    def drop_odd(self, *_):
        gone, self.groups = set(self.odd), [g for g in self.groups if not g.get("odd")]
        self.shots = [s for s in self.shots if s["path"] not in gone]
        self.put_files([f for f in self.files if f not in gone])
        self._fill()

    def _regroup(self, *_):
        shots, tag = self.shots, self.filter_box.currentData()
        if any(not s["tag"] for s in shots):
            self._run(lambda send: self._put_together(send, shots, tag))

    def save_report(self, *_):
        first = self.shots[0]["path"] if self.shots else ""
        said = save_report(self, str(Path(first).parent) if first else self.start)
        if said:
            self.note.setText(said)

    def make_flats(self, *_):
        gs = self.groups
        self.note.setText("Making the flat fields...")
        self._run(lambda send: send("made", HT.make_flats(gs, lambda i, n: send("progress", (i, n)), self._stop)))

    def improve(self, *_):
        self.note.setText("Improving the flat fields...")
        self._run(lambda send: send("improved", HT.improve_flats()))

    def _on_message(self, kind, payload):
        if kind == "progress":
            all_seen = payload[0] >= payload[1]                  # what comes then takes a few seconds too
            self.bar.setRange(0, 0 if all_seen else payload[1])
            self.bar.setValue(payload[0])
            return
        self.busy = False
        if kind == "measured":
            self.shots, self.groups = payload
            self.odd = HT.odd_ones(self.groups)
            self.odd_lbl.setText(f"<b>Check these photos.</b> {html.escape(HT.odd_words(self.groups))}")
            self._show_files()
            self._fill()
        elif kind == "stopped":
            self.note.setText(f"Stopped after {payload} photo{'s' if payload != 1 else ''}. Click {self.GO} to go on.")
        elif kind == "lenses":
            photo_hub().looksChanged.emit(payload)
            self.check(self.files)
            return
        elif kind == "made":
            made, failed = payload
            self.made += len(made)
            if made:
                self.flatsMade.emit()
            n = len(made)
            self.note.setText((f"{n} flat field{'s' if n != 1 else ''} made. {USED} " if n else "")
                              + (f"Not made: {'; '.join(dict.fromkeys(failed))}" if failed else ""))
        elif kind == "improved":
            made, failed = payload
            self.made += len(made)
            if made:
                self.flatsMade.emit()
            n = len(made)
            self.note.setText((f"{n} improved flat field{'s' if n != 1 else ''} made, and the old ones stay. {USED} " if n else "" if failed else
                               "There is nothing to improve: no flat fields that say their lens and aperture, or all "
                               "of them are improved already.")
                              + (f"Not made: {'; '.join(dict.fromkeys(failed))}" if failed else ""))
        else:
            self.note.setText(f"That didn't work: {payload}")
        self._ready()

    # ------------------------------------------------------------ what was found
    _verdict = staticmethod(HT.verdict)
    _remarks = staticmethod(HT.remarks)

    def _fill(self):
        self.list.clear()
        worst = None
        for g in self.groups:
            head = QtWidgets.QTreeWidgetItem([g["title"]])
            head.setToolTip(0, f"{g['camera']}, {g['title']}")
            head.setData(0, Qt.UserRole, (g, None))
            self.list.addTopLevelItem(head)
            head.setFirstColumnSpanned(True)
            head.setExpanded(True)
            for r in g["rows"]:
                res, bad = r["result"], r["bad"]
                n = len(r["paths"])
                it = QtWidgets.QTreeWidgetItem([
                    f"f/{r['f']:g}" if r["f"] else "Not recorded", f"{n} of {n + len(bad)}" if bad else str(n),
                    HT.WORDS[HT.HS.level(res["strength"])] if res else r["few"] or f"Left out: {next(iter(bad.values()))}",
                    f"{res['bright']:.0f}%" if res else "", f"{res['colour']:.0f}%" if res else ""])
                if bad:
                    tip = "Left out:\n" + "\n".join(f"{Path(p).name}: {why}" for p, why in bad.items())
                    it.setToolTip(1, tip)
                    it.setToolTip(2, tip)
                it.setData(0, Qt.UserRole, (g, r))
                head.addChild(it)
                if res and (worst is None or res["strength"] > worst[0]):
                    worst = (res["strength"], it)
        self.list.setCurrentItem(worst[1] if worst else self.list.topLevelItem(0))

    def _show_row(self, it, _before=None):
        got = it.data(0, Qt.UserRole) if it is not None else None
        g, r = got or (None, None)
        self.verdict.setText(self._verdict(g) if g else "")
        self.note.setText(self._remarks(g) if g else "")
        res = r and r["result"]
        if not res:
            self.picture.clear()
            self.caption.setText("")
            return
        pic = np.clip(0.5 + (res["picture"] - 1) * 2.5, 0, 1)
        self.picture.set_image(QtGui.QPixmap.fromImage(np_to_qimage((pic * 255).astype(np.uint8))).scaled(
            480, 480, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        what = "What these photos have in common" if self.LEARN else "The target"
        self.caption.setText((f"{what} at f/{r['f']:g}" if r["f"] else what)
                             + ", without the lens's dark corners and with every difference made much stronger. "
                               "Even grey means no hotspot.")


class LearnTools(LensTools):
    """The same from ordinary photos: what they have in common is the lens (ir_hotspot.learn)."""
    PAGE = "Learn a lens"
    TITLE, HEAD, TEXT = "Learn from my photos", "Learn this lens's hotspot and dark corners from ordinary photos", LEARN_HOW
    PICK, PICK_TIP = "Ordinary photos taken with one lens and filter", "Different photos taken with this lens and filter"
    GO, LEARN = "Learn", True
    _verdict = staticmethod(HT.learn_verdict)
    _remarks = staticmethod(HT.learn_remarks)

    def _look(self, path, tag):
        return HT.look_ordinary(path, tag)

    def _regroup(self, *_):
        if any(not s["tag"] for s in self.shots):              # another filter: they are developed differently
            self.check([s["path"] for s in self.shots])


class _Window(QtWidgets.QDialog):
    flatsMade = QtCore.Signal()

    def __init__(self, parent, files=(), tag="", start=""):
        super().__init__(parent)
        self.setWindowTitle(self.TITLE)
        lay = QtWidgets.QVBoxLayout(self)
        self._setup(lay, tag, start)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        for b in self._actions():
            bb.addButton(b, QtWidgets.QDialogButtonBox.ActionRole)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.finished.connect(lambda _=0: self.stop())
        guard_all(self)
        self.resize(920, 740)
        if files:
            self.check(files)


class _Page(QtWidgets.QWidget):
    flatsMade = QtCore.Signal()

    def __init__(self, parent):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 8, 4, 4)
        self._setup(lay)
        lay.addWidget(wrap(None, *self._actions()))


class HotspotDialog(LensTools, _Window):
    pass


class LearnDialog(LearnTools, _Window):
    pass


class HotspotPanel(LensTools, _Page):
    """A page of the Clean tab."""


class LearnPanel(LearnTools, _Page):
    pass
