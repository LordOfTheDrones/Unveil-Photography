"""The self-test in Settings: how it went, running it again, and trying it on photos of your own.
The work is done by self_test.py, out of sight."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from . import core, self_test as ST
from .widgets import Bridge, button, hint

Qt = QtCore.Qt
# what each check of tests/photo_test.py needs; one photo can count for several
GOOD_PHOTOS = (
    ("2 landscapes with sky", "one with branches or leaves against it (sky masks)"),
    ("1 clear subject", "such as a tree, a building or an animal, apart from its background (subject masks)"),
    ("1 RAW file at high ISO", "3200 or more, with dark, even areas (noise reduction)"),
    ("2 portraits of the same person", "sharp, with a large face; spots on the skin help (blemishes, People)"),
    ("1 photo of two or more people", "facing the camera (People)"),
    ("1 RAW file with its JPEG", "with the same name, such as DSC_0001.NEF and DSC_0001.JPG (renaming)"),
    ("1 RAW file in bright sun", "with shining leaves or clouds (HDR)"),
    ("1 HEIC or HIF photo", "if your phone or camera makes them"),
    ("1 JPEG with a place in it", "from a phone or a camera with GPS (map)"),
)
FIRST_AFTER = 20                           # seconds after the window opened: by then it has settled


def _now():
    t = time.localtime()
    return f"{t.tm_mday} {time.strftime('%B %Y, %H:%M', t)}"


class SelfTestPanel(QtWidgets.QWidget):
    began = QtCore.Signal(bool)            # of the self-test, not the one on photos. True: by itself
    progressed = QtCore.Signal(int, int)
    ended = QtCore.Signal(bool, str, float)     # all right?, one sentence, seconds it took
    stopped = QtCore.Signal()
    status = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.run = self.kind = None        # the Run at work, and "self" or "photos"
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        lay = QtWidgets.QGridLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setColumnStretch(1, 1)
        self.btn = button("Run self-test", lambda: self._press("self"),
                          "Check that Unveil works on this computer, on made-up pictures. It runs out of sight and gives way\n"
                          "to other work. Your photos and settings aren't touched.")
        self.photos_btn = button("Test with my photos...", lambda: self._press("photos"),
                                 "Choose a folder with the photos listed below. Unveil works on copies, which stay on this computer.")
        self.lbls = {"self": hint(""), "photos": hint("")}
        self.reports = {k: button("Report", lambda _=False, k=k: self.show_report(k), "What was checked, and what went wrong")
                        for k in self.lbls}
        self.pictures_btn = button("Pictures", self._open_pictures, "The masks and photos the test made, to look at yourself")
        for r, (k, b) in enumerate((("self", self.btn), ("photos", self.photos_btn))):
            b.setMinimumWidth(170)
            lay.addWidget(b, r, 0)
            lay.addWidget(self.lbls[k], r, 1)
            lay.addWidget(self.reports[k], r, 3)
        lay.addWidget(self.pictures_btn, 1, 2)
        self.which = hint("Good photos to test with, about 10 in one folder:<ul style='margin: 4px 0 4px -22px;'>" +
                          "".join(f"<li><b>{a}</b>, {b}</li>" for a, b in GOOD_PHOTOS) +
                          "</ul>Use infrared photos where you can, from each of your cameras and filters. If a kind is missing, "
                          "its check uses another photo or is skipped.")
        self.which.setTextFormat(Qt.RichText)
        lay.addWidget(self.which, 2, 0, 1, 4)
        self.refresh()

    # ------------------------------------------------------------ what is remembered
    @staticmethod
    def _kept(kind):
        d = core.load_state().get("self_test" if kind == "self" else "photo_test")
        return d if isinstance(d, dict) else {}

    @staticmethod
    def report_file(kind):
        return core.data_dir() / "logs" / ("self-test.txt" if kind == "self" else "photo-test.txt")

    @staticmethod
    def pictures():
        return core.data_dir() / "photo test"

    def refresh(self):
        for k, lbl in self.lbls.items():
            kept, running = self._kept(k), self.run is not None and self.kind == k
            if not running:
                line = str(kept.get("line") or "")
                lbl.setText(f"{line} {kept.get('when', '')}, Unveil {kept.get('for', '')}." if line else
                            "Runs by itself, out of sight, the first time you open a new version." if k == "self" else
                            "Works on copies of your own photos. They stay on this computer.")
            self.reports[k].setVisible(not running and self.report_file(k).is_file())
            b = self.btn if k == "self" else self.photos_btn
            b.setText("Stop" if running else "Run self-test" if k == "self" else "Test with my photos...")
            b.setEnabled(self.run is None or running)
        self.pictures_btn.setVisible(self.kind != "photos" and self.pictures().is_dir())

    # ------------------------------------------------------------ running
    def first_time(self):
        """Run by itself if this version hasn't been tested here yet."""
        if self.run is None and ST.due(self._kept("self"), core.VERSION):
            kept = self._kept("self")
            same = kept.get("for") == ST.this_one(core.VERSION)
            core.save_state({"self_test": {"for": ST.this_one(core.VERSION),
                                           "tries": (int(kept.get("tries") or 0) if same else 0) + 1}})
            self.start("self", first=True)

    def _press(self, kind):
        if self.run is not None:
            self.stop()
            return
        if kind == "self":
            self.start("self")
            return
        last = str(self._kept("photos").get("folder") or "")
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "A folder with about 10 photos to test with", last)
        if d:
            self.start("photos", d)

    def start(self, kind, folder="", first=False):
        self.kind, self.folder, say = kind, folder, self.bridge.message.emit
        extra = {} if kind == "self" else {
            "script": ST.PHOTO_SCRIPT, "retry": False, "args": ["--photos", folder, "--pictures", str(self.pictures())]}
        run = ST.Run(lambda k, n: say("progress", (run, k, n)), lambda r: say("done", (run, r)), **extra)
        self.run = run
        core.alog(f"Self-test ({kind}) started")
        self.lbls[kind].setText("Starting...")
        self.refresh()
        self._t0 = time.time()
        if kind == "self":
            self.began.emit(first)
        run.start()

    def stop(self):
        """Also when Unveil closes."""
        if self.run is not None:
            run, kind, self.run, self.kind = self.run, self.kind, None, None
            run.stop()
            if kind == "self":
                self.stopped.emit()
            core.alog("Self-test stopped")
            self.refresh()

    def busy_tasks(self):
        return [("Testing with your photos", True)] if self.run is not None and self.kind == "photos" else []

    def _on_message(self, what, payload):
        if payload[0] is not self.run:
            return                         # stopped meanwhile
        if what == "progress":
            _run, k, n = payload
            self.lbls[self.kind].setText(f"Running out of sight: {k} of {n} done.")
            if self.kind == "self":
                self.progressed.emit(k, n)
            return
        kind, report = self.kind, payload[1]
        self.run = self.kind = None
        for ln in (report.line().splitlines()[0], *(f"failed: {n}" for n in report.names("FAIL"))):
            core.alog(f"Self-test ({kind}): {ln}", "info" if report.ok else "warning")
        when = _now()
        try:
            self.report_file(kind).parent.mkdir(parents=True, exist_ok=True)
            self.report_file(kind).write_text(f"Unveil {ST.this_one(core.VERSION)}, {when}\n\n{report.text()}", encoding="utf-8")
        except OSError as e:
            core.alog(f"Self-test: the report can't be written: {e}", "warning")
        kept = {"for": ST.this_one(core.VERSION), "line": report.line().splitlines()[0], "when": when, "ok": report.ok}
        if kind == "photos":
            kept["folder"] = self.folder
        core.save_state({"self_test" if kind == "self" else "photo_test": kept})
        self.refresh()
        if kind == "photos":
            self.status.emit(f"Test with your photos: {report.line().splitlines()[0]}")
        else:
            self.ended.emit(report.ok, report.line().splitlines()[0], time.time() - self._t0)

    # ------------------------------------------------------------ looking at it
    def show_report(self, kind="self"):
        try:
            text = self.report_file(kind).read_text(encoding="utf-8")
        except OSError as e:
            text = f"The report can't be read: {e}"
        d = QtWidgets.QDialog(self.window())
        d.setAttribute(Qt.WA_DeleteOnClose)
        d.setWindowTitle("Self-test" if kind == "self" else "Test with your photos")
        d.resize(820, 600)
        lay = QtWidgets.QVBoxLayout(d)
        t = QtWidgets.QPlainTextEdit(text)
        t.setReadOnly(True)
        lay.addWidget(t)
        box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        box.addButton("Copy", QtWidgets.QDialogButtonBox.ActionRole).clicked.connect(
            lambda: QtWidgets.QApplication.clipboard().setText(text))
        box.rejected.connect(d.reject)
        lay.addWidget(box)
        d.show()
        self.report = d

    def _open_pictures(self, *_):
        from .settings_tab import open_folder
        open_folder(Path(self.pictures()))
