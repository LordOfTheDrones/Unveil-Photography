"""Offers the work that was open when Unveil or the computer crashed, and has the open work written
down while Unveil runs. What is kept and where: open_work.py."""
from __future__ import annotations

import threading

from PySide6 import QtCore, QtWidgets

from . import core, open_work as OW
from .widgets import Bridge, accent, button, hint

Qt = QtCore.Qt
EVERY = 2000              # ms between two looks at what is open
PATIENCE = 4000           # ms to wait for the disk (a network folder that is gone can take a minute)


class RestoreDialog(QtWidgets.QDialog):
    """Which tabs to restore. .answer: 'restore', 'forget', or 'later' (also when it is just closed)."""

    def __init__(self, parent, work, other_photo=False):
        super().__init__(parent)
        self.answer = "later"
        self.setWindowTitle("Restore your open work")
        self.setFixedWidth(560)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(10)
        title = QtWidgets.QLabel("Unveil wasn't closed properly")
        title.setStyleSheet("font-size: 13pt; font-weight: 600;")
        lay.addWidget(title)
        rows, when = OW.rows(work), OW.when(work)
        lay.addWidget(hint(("This was open" if rows else "It stopped") + (f" (last change {when})" if when and rows else "") +
                           (":" if rows else " while it was working.")))
        self.checks = {}
        for tab, text, tick in rows:
            chk = QtWidgets.QCheckBox(tab)
            chk.setAccessibleDescription(text)
            chk.setStyleSheet("font-weight: 600;")
            chk.setEnabled(tick is not None)
            chk.setChecked(bool(tick) and not (tab == "Develop" and other_photo))
            chk.toggled.connect(self._ticked)
            lab = hint(text)
            lab.setTextFormat(Qt.PlainText)
            lab.setContentsMargins(24, 0, 0, 0)
            box = QtWidgets.QVBoxLayout()
            box.setSpacing(2)
            box.addWidget(chk)
            box.addWidget(lab)
            lay.addLayout(box)
            self.checks[tab] = chk
        if work["running"]:
            lab = hint("Unveil was still busy with this. Start it again in its tab if you need it:\n" +
                       "\n".join(f"\u2022 {r}" for r in work["running"]))
            lab.setTextFormat(Qt.PlainText)
            lay.addWidget(lab)
        lay.addWidget(hint("Your original photos weren't changed, and the edits you made in Develop are saved, "
                           "whatever you choose here."))
        self.go = accent(button("Restore", lambda: self._done("restore")))
        self.no = button("Don't restore", lambda: self._done("forget"))
        self.later = button("Ask next time", self.reject, "Decide when you next start Unveil")
        row = QtWidgets.QHBoxLayout()
        if any(c.isEnabled() for c in self.checks.values()):
            row.addWidget(self.later)
            row.addStretch(1)
            row.addWidget(self.no)
            row.addWidget(self.go)
            self.go.setDefault(True)
        else:                                       # only something to know
            self.no.setText("OK")
            row.addStretch(1)
            row.addWidget(self.no)
            self.no.setDefault(True)
            self.go.hide()
            self.later.hide()
        lay.addSpacing(4)
        lay.addLayout(row)
        self._ticked()

    def _ticked(self, *_):
        self.go.setEnabled(bool(self.chosen()))

    def chosen(self):
        return [tab for tab, c in self.checks.items() if c.isEnabled() and c.isChecked()]

    def _done(self, answer):
        self.answer = answer
        self.accept()


class OpenWork(QtCore.QObject):
    """Started once the window is shown (boot.py)."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.tabs = {"Develop": main.develop, "Clean": main.clean, "Review": main.review,
                     "Library": main.library, "Combine": main.combine}
        self.work = self.dialog = self.keeper = None
        self.at_first = {}              # what Review and Combine show by themselves isn't open work
        self.bridge = Bridge()
        self.bridge.message.connect(lambda _kind, work: self._ask(work))
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.look)
        self.lock = QtCore.QLockFile(str(core.data_dir() / "open_work.lock"))
        self.lock.setStaleLockTime(0)   # only a crash leaves it behind, and Qt sees that by itself

    def start(self):
        """Offer what a crash left, and write down what is open from now on."""
        if not self.lock.tryLock(0) and self.lock.error() == QtCore.QLockFile.LockFailedError:
            core.alog("Another Unveil is running: the open work isn't written down here", "warning")
            return
        try:
            self.work = OW.left_over()
        except OSError as e:
            core.alog(f"The open work of last time can't be read: {e}", "warning")
        self.at_first = {tab: self._open_in(tab) for tab in ("Review", "Combine")}
        self.keeper = OW.Keeper()
        self.look()
        self.timer.start(EVERY)
        if self.work:
            core.alog(f"Unveil wasn't closed properly {OW.when(self.work)}; open then: "
                      f"{', '.join(self.work['tabs']) or 'nothing'}")
            work = self.work
            threading.Thread(target=lambda: self.bridge.message.emit("looked", OW.look(work)), daemon=True).start()
            QtCore.QTimer.singleShot(PATIENCE, lambda: self._ask(work))

    # ------------------------------------------------------------ what is open now
    def _open_in(self, tab):
        try:
            return self.tabs[tab].open_work()
        except Exception as e:                       # never get in the way of the work itself
            core.alog(f"What is open in the {tab} tab can't be written down: {e}", "warning", exc=True)
            return None

    def look(self):
        if self.keeper is None:
            return
        tabs = {tab: d for tab in self.tabs if (d := self._open_in(tab)) and d != self.at_first.get(tab)}
        self.keeper.keep(tabs, self._running())

    def _running(self):
        m = self.main
        out = [t for tab in (m.library, m.review, m.combine, m.printing, m.settings_tab.maplearn)
               for t, _ in tab.busy_tasks()]
        return out + ([f"Saving {m.develop.saving_name()} (Develop tab)"] if m.develop.saving_name() else [])

    def end(self):
        """Unveil closes as it should."""
        self.timer.stop()
        if self.keeper is not None:
            self.keeper.end()
            self.keeper = None
        self.lock.unlock()

    # ------------------------------------------------------------ what was open
    def _ask(self, work):
        if self.work is None or self.dialog is not None or not self.main.isVisible():
            return
        self.work = work
        dev = self.main.develop
        self.dialog = RestoreDialog(self.main, work, other_photo=dev.loading or dev.src is not None)
        self.dialog.finished.connect(self._answered)
        self.dialog.open()

    def _answered(self, *_):
        d, work = self.dialog, self.work
        self.dialog = self.work = None
        core.alog(f"Open work: {d.answer} {', '.join(d.chosen()) if d.answer == 'restore' else ''}")
        if d.answer == "restore":
            self.restore({tab: work["tabs"][tab] for tab in d.chosen()})
        if d.answer != "later":
            OW.forget()
        d.deleteLater()

    def restore(self, tabs):
        # written down first: if opening the photo is what makes Unveil crash, the rest is still offered
        try:
            OW.write({"tabs": {t: dict(d, loading=True) if t == "Develop" else d for t, d in tabs.items()},
                      "running": []})
        except OSError as e:
            core.alog(f"The open work couldn't be written down: {e}", "warning")
        done = []
        for tab, d in tabs.items():
            self.at_first.pop(tab, None)
            try:
                self.tabs[tab].restore_work(d)
                done.append(tab)
            except Exception as e:
                core.alog(f"The open work of the {tab} tab couldn't be restored: {e}", "error", exc=True)
        left = [t for t in tabs if t not in done]
        self.main.show_status((f"Restored: {', '.join(done)}." if done else "") +
                              (f" Couldn't restore: {', '.join(left)}. See the log." if left else ""))
