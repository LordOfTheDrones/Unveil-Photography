"""The Check for a hotspot window: measures photos of a plain target taken at several apertures, says
how strong the lens's infrared hotspot is and from which aperture, and makes the flat fields."""
from __future__ import annotations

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
from .widgets import Bridge, ScaledImage, accent, button, guard_all, hint, np_to_qimage, wrap

Qt = QtCore.Qt
HOW = ("Photograph a matt wall or an overcast sky that fills the photo, out of focus. Take three RAW photos at each "
       "aperture, such as f/1.4, 2.8, 5.6, 8, 11 and 16, and turn the camera a little in between. Nothing may be "
       "overexposed. Several filters at once are fine if the photos are tagged with them.")


LEARN_HOW = ("Choose ordinary photos taken with one lens and filter, the more and the more different the better: 20 or more, "
             "and at least 8 at about the same aperture. What they all have in common is the lens. Photos with sky, snow, "
             "grass or walls help most. Test shots of a plain target are more exact, if you can take them.")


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


class HotspotDialog(QtWidgets.QDialog):
    """made: how many flat fields were made."""
    TITLE, HEAD, TEXT = "Check for a hotspot", "Does this lens have an infrared hotspot?", HOW
    PICK, PICK_TIP = "Photos of a plain, evenly lit target", "The photos of the plain target, all apertures together"
    LEARN = False

    def __init__(self, parent, files=(), tag="", start=""):
        super().__init__(parent)
        self.setWindowTitle(self.TITLE)
        self.start, self.made = start, 0
        self.shots, self.groups, self.busy = [], [], False
        self._stop = threading.Event()
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(8)
        lay.addWidget(QtWidgets.QLabel(f"<b>{self.HEAD}</b>"))
        lay.addWidget(hint(self.TEXT))
        self.pick_btn = button("Choose photos...", self.pick, self.PICK_TIP)
        self.filter_box = QtWidgets.QComboBox()
        for k, v in LB.FILTERS.items():
            self.filter_box.addItem(v[0], k)
        self.filter_box.setCurrentIndex(max(0, self.filter_box.findData(tag or "")))
        self.filter_box.setToolTip("The filter of the photos that have no filter tag in the Library")
        self.filter_box.setAccessibleName("Filter of photos without a tag")
        self.filter_box.activated.connect(self._regroup)
        lay.addWidget(wrap(self.pick_btn, hint("Photos without a filter tag:", wrap=False), self.filter_box))
        self.list = QtWidgets.QTreeWidget()
        self.list.setHeaderLabels(["Aperture", "Photos", "Hotspot", "Brighter", "Colour"])
        self.list.setUniformRowHeights(True)
        self.list.setAccessibleName("Hotspot at each aperture")
        for i, tip in enumerate(("", "Photos that were measured", "None: below 3%. Faint: 3 to 5%. Clear: 5 to 15%. "
                                 "Strong: over 15%", "How much brighter the middle is because of the hotspot",
                                 "How far red, green and blue are apart in the hotspot")):
            self.list.headerItem().setToolTip(i, tip)
        for i, w in enumerate((150, 70, 155, 75, 70)):
            self.list.setColumnWidth(i, w)
        self.list.currentItemChanged.connect(self._show_row)
        self.picture = ScaledImage(150)
        self.caption = hint("")
        side = QtWidgets.QWidget()
        sl = QtWidgets.QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.addWidget(self.picture, 1)
        sl.addWidget(self.caption)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(self.list, 5)
        row.addWidget(side, 3)
        lay.addLayout(row, 1)
        self.verdict = QtWidgets.QLabel("")
        self.verdict.setWordWrap(True)
        self.verdict.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.verdict)
        self.note = hint("")
        lay.addWidget(self.note)
        self.bar = QtWidgets.QProgressBar()
        self.bar.hide()
        lay.addWidget(self.bar)
        self.make_btn = accent(button("Make flat fields", self.make_flats,
                                      "One for each aperture in the list. With Flat field set to Automatic, Develop uses "
                                      "the one that fits each photo, and takes off the hotspot and the dark corners"))
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        bb.addButton(self.make_btn, QtWidgets.QDialogButtonBox.ActionRole)
        self.report_btn = button("Save report...", self.save_report,
                                 "A text file with everything that was measured, and which corrections your photos got, "
                                 "to keep or to send. It has photo names and camera settings, but no pictures")
        bb.addButton(self.report_btn, QtWidgets.QDialogButtonBox.ActionRole)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        self.finished.connect(lambda _=0: self._stop.set())
        guard_all(self)
        self.resize(920, 660)
        self._ready()
        if files:
            self.check([str(f) for f in files])

    # ------------------------------------------------------------ work in the background
    def _ready(self):
        self.pick_btn.setEnabled(not self.busy)
        self.filter_box.setEnabled(not self.busy)
        self.report_btn.setEnabled(not self.busy)
        self.make_btn.setEnabled(not self.busy and bool(HT.can_make(self.groups)))
        self.bar.setVisible(self.busy)

    def _run(self, fn):
        if self.busy:
            return
        self.busy = True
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
        threading.Thread(target=work, daemon=True, name="hotspot-check").start()

    def pick(self):
        files = pick_photos(self, self.start, self.PICK)
        if files:
            self.start = str(Path(files[0]).parent)
            self.check(files)

    def check(self, files):
        self.note.setText(f"Measuring {len(files)} photo{'s' if len(files) != 1 else ''}...")
        tag, stop = self.filter_box.currentData(), self._stop

        def work(send):
            shots = []
            for i, f in enumerate(files):
                if stop.is_set():
                    return
                shots.append(self._look(f, tag))
                send("progress", (i + 1, len(files)))
            self._put_together(send, shots, tag)
        self._run(work)

    def _look(self, path, _tag):
        return HT.look(path)

    def _put_together(self, send, shots, tag):
        gs = HT.groups(shots, tag, self.LEARN)
        HL.checked(shots, gs, self.LEARN)
        send("measured", (shots, gs))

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
        mp = core.load_settings().get("map")
        mp = mp if mp and Path(mp).is_file() else None
        gs, stop = self.groups, self._stop
        self.note.setText("Making the flat fields...")
        self._run(lambda send: send("made", HT.make_flats(gs, mp, lambda i, n: send("progress", (i, n)), stop)))

    def _on_message(self, kind, payload):
        if kind == "progress":
            self.bar.setRange(0, payload[1])
            self.bar.setValue(payload[0])
            return
        self.busy = False
        if kind == "measured":
            self.shots, self.groups = payload
            self._fill()
        elif kind == "made":
            made, failed = payload
            self.made += len(made)
            n = len(made)
            self.note.setText((f"{n} flat field{'s' if n != 1 else ''} made. Choose Flat field > Automatic in Develop > "
                               "Retouch > Infrared hotspot to use them. " if n else "")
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


class LearnDialog(HotspotDialog):
    """The same from ordinary photos: what they have in common is the lens (ir_hotspot.learn)."""
    TITLE, HEAD, TEXT = "Learn from my photos", "Learn this lens's hotspot and dark corners from ordinary photos", LEARN_HOW
    PICK, PICK_TIP = "Ordinary photos taken with one lens and filter", "Different photos taken with this lens and filter"
    LEARN = True
    _verdict = staticmethod(HT.learn_verdict)
    _remarks = staticmethod(HT.learn_remarks)

    def _look(self, path, tag):
        return HT.look_ordinary(path, tag)

    def _regroup(self, *_):
        if any(not s["tag"] for s in self.shots):              # another filter: they are developed differently
            self.check([s["path"] for s in self.shots])
