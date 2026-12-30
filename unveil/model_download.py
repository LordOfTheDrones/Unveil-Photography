"""The windows for optional AI models: asking before a download and showing how far it is, and
the list in Settings. What there is to download, and the download itself, is in models.py."""
from __future__ import annotations

import threading

from PySide6 import QtCore, QtWidgets

from . import core, models
from .widgets import Bridge, accent, button, hint, in_background

Qt = QtCore.Qt


def mb(n):
    return f"{max(1, round(n / 1e6))} MB"


class ModelDialog(QtWidgets.QDialog):
    """Ask before a pack is downloaded, then show how far it is. Accepted once it can be used."""

    def __init__(self, parent, pack, why=""):
        super().__init__(parent)
        self.pack, self.stop, self.thread = pack, threading.Event(), None
        self.setWindowTitle(pack.label)
        self.setMinimumWidth(440)
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(hint((why + " " if why else "") + f"{pack.label}: a download of about "
                           f"{mb(pack.missing_bytes())}, once."))
        lay.addWidget(hint("This is optional: you don't have to install or use it, and the rest of Unveil works without it. "
                           "It runs on this computer, and your photos aren't sent anywhere."))
        lay.addWidget(hint(pack.about()))
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setAccessibleName("Download")
        self.lbl = hint(" ")
        self.lbl.setAccessibleName("Download status")
        lay.addWidget(self.bar)
        lay.addWidget(self.lbl)
        self.bar.hide()
        box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.go = accent(button("Download", self.start))
        self.go.setDefault(True)
        box.addButton(self.go, QtWidgets.QDialogButtonBox.ActionRole)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def start(self, *_):
        if self.thread is not None:
            return
        self.go.setEnabled(False)
        self.bar.show()
        self.layout().activate()
        self.resize(self.width(), max(self.height(), self.heightForWidth(self.width())))   # room for the bar
        self.lbl.setText("Starting...")
        self.stop = stop = threading.Event()
        say, last = self.bridge.message.emit, [-1]

        def progress(done, total):
            at = done * 1000 // max(total, 1)
            if at != last[0]:                              # (not a message for every piece)
                last[0] = at
                say("progress", (done, total))

        def work():
            try:
                self.pack.download(progress, stop)
                say("done", None)
            except models.Stopped:
                say("stopped", None)
            except Exception as e:
                core.alog(f"Download of {self.pack.name} failed: {e}", "warning", exc=True)
                say("failed", str(e))

        self.thread = in_background(work, self, "model-download")

    def _on_message(self, kind, payload):
        if self.stop.is_set():                             # closed: there is nothing left to show it in
            self.thread = None if kind != "progress" else self.thread
            return
        if kind == "progress":
            done, total = payload
            self.bar.setValue(int(done * 1000 / max(total, 1)))
            self.lbl.setText(f"{mb(done)} of {mb(total)}")
            return
        self.thread = None
        if kind == "done":
            self.accept()
        elif kind == "failed":
            self.lbl.setText(payload)
            self.go.setText("Try again")
            self.go.setEnabled(True)

    def reject(self):
        self.stop.set()
        super().reject()


def ensure(parent, pack, why=""):
    """Whether a pack can be used, after offering to download it. why: a sentence shown first."""
    if not pack.works_here:
        QtWidgets.QMessageBox.information(parent, pack.label, models.not_here())
        return False
    return pack.ready() or ModelDialog(parent, pack, why).exec() == QtWidgets.QDialog.Accepted


class ModelList(QtWidgets.QWidget):
    """Every pack with its size and a button to download or remove it, and one for all of them (Settings)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.grid = QtWidgets.QGridLayout()
        lay.addLayout(self.grid)
        self.all_btn = button("", self._download_all, "Get every model that isn't on this computer yet, in one go.\n"
                                                      "Finding people stays off until you turn it on in the Library.")
        lay.addWidget(self.all_btn, 0, Qt.AlignLeft)
        self.grid.setColumnStretch(1, 1)
        self.rows = {}
        self.refresh()

    def refresh(self):
        for name, pack in models.PACKS.items():
            if name not in self.rows:
                n = len(self.rows)
                lbl, btn = QtWidgets.QLabel(), button("", lambda _=False, p=pack: self._press(p))
                self.grid.addWidget(QtWidgets.QLabel(pack.label), n, 0)
                self.grid.addWidget(lbl, n, 1)
                self.grid.addWidget(btn, n, 2)
                self.rows[name] = (lbl, btn)
            lbl, btn = self.rows[name]
            on = pack.ready()
            size = sum(f.size for f in pack.files if f.url)
            here = any(models.have(f) for f in pack.files if f.url)
            lbl.setText(f"Off with {models.PY.called()}" if not pack.works_here else
                        f"Downloaded ({mb(size)})" if on else f"Not downloaded ({mb(pack.missing_bytes())})")
            btn.setText("Remove" if on or not pack.works_here and here else "Download...")
            btn.setEnabled(pack.works_here or here)
            btn.setAccessibleName(f"{btn.text().rstrip('.')} {pack.label}")
            lbl.setToolTip(pack.about())
        n = models.Missing().missing_bytes()
        self.all_btn.setText(f"Download all ({mb(n)})..." if n else "All downloaded")
        self.all_btn.setEnabled(n > 0)

    def _download_all(self, *_):
        ModelDialog(self, models.Missing()).exec()
        self.refresh()

    def _press(self, pack):
        if not pack.ready() and pack.works_here:
            ModelDialog(self, pack).exec()
        elif QtWidgets.QMessageBox.question(self, pack.label, f"Remove the files of {pack.label}? You can "
                                            "download them again later.") \
                == QtWidgets.QMessageBox.Yes:
            try:
                pack.remove()
            except OSError as e:
                core.alog(f"Removing {pack.name} failed: {e}", "warning")
        self.refresh()

    def showEvent(self, e):
        self.refresh()
        super().showEvent(e)
