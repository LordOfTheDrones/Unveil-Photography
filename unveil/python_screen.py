"""The question at start-up when the optional AI features can't run on this Python: go on without
them, or start again in another. Shown before the rest of Unveil loads, so it uses nothing else of it
than pythons.py. Settings > AI models opens it again."""
from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtWidgets

from . import pythons as PY

Qt = QtCore.Qt
STAY, RESTART, SET_UP = "stay", "restart", "set up"

STYLE = """
QDialog { background: #1e1f22; }
QLabel, QCheckBox { color: #d8dadf; font-size: 10pt; }
QLabel#title { font-size: 15pt; font-weight: 600; color: #f0f1f3; }
QPushButton { background: #323339; color: #e8e8ea; border: 1px solid #383a40; border-radius: 5px; padding: 8px 16px;
              font-size: 10pt; }
QPushButton:hover { background: #3f4148; }
QPushButton:focus { border-color: #e0bb45; }
QPushButton#go { background: #d4ac35; color: #17181a; border-color: #d4ac35; font-weight: 600; }
QPushButton#go:hover { background: #e0bb45; }
"""


def text(found, can_set_up):
    """(what can be done about it, the button for that or "")."""
    now = PY.called()
    if found and found[2]:
        other = PY.called(found[1])
        return f"{other} is on this computer. Restart Unveil in {other} if you want to use them.", f"Restart in {other}"
    if found:
        other = PY.called(found[1])
        what = f"{other} is on this computer, but Unveil's libraries aren't installed in it yet."
    else:
        other, what = "Python 3.13", "Python 3.13, which they work with, isn't installed on this computer."
    if can_set_up:
        return (f"{what} If you want to use them, setup can do that; {now} stays as it is. Unveil closes "
                "meanwhile. Start it again when setup is done.", f"Set up {other}...")
    return (f"{what} If you want to use them, run this in the folder you installed Unveil from:\n\n"
            "PYTHON=python3.13 bash install.sh", "")


class PythonScreen(QtWidgets.QDialog):
    """After exec(), .choice is STAY, RESTART or SET_UP, and .always whether to do so every time."""

    def __init__(self, found, parent=None, can_set_up=None, always=False):
        super().__init__(parent)
        self.found, self.choice = found, STAY
        now = PY.called()
        self.setWindowTitle("Unveil")
        # (opened from Settings it has the colours of the window)
        self.setStyleSheet(STYLE if parent is None else "QLabel#title { font-size: 15pt; font-weight: 600; }")
        self.setFixedWidth(560)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 22)
        lay.setSpacing(12)
        title = QtWidgets.QLabel(f"The AI features don't work with {now}")
        title.setObjectName("title")
        what, button = text(found, PY.installer() is not None if can_set_up is None else can_set_up)
        self.what = QtWidgets.QLabel(what)
        self.what.setTextInteractionFlags(Qt.TextSelectableByMouse)
        for w in (title, QtWidgets.QLabel(f"{PY.FEATURES} are switched off for now. They are optional: you don't have to "
                                          "install or use them, and the rest of Unveil works without them."), self.what):
            w.setWordWrap(True)
            lay.addWidget(w)
        self.every = QtWidgets.QCheckBox("Do this every time, without asking" if found and found[2] else
                                         f"Go on with {now} every time, without asking")
        self.every.setChecked(always)
        lay.addSpacing(4)
        lay.addWidget(self.every)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        self.stay_btn = QtWidgets.QPushButton(f"Go on with {now}")
        self.stay_btn.clicked.connect(lambda: self._done(STAY))
        row.addWidget(self.stay_btn)
        self.go_btn = None
        if button:
            self.go_btn = QtWidgets.QPushButton(button)
            self.go_btn.setObjectName("go")
            self.go_btn.setProperty("accent", True)
            self.go_btn.clicked.connect(lambda: self._done(RESTART if found and found[2] else SET_UP))
            row.addWidget(self.go_btn)
        (self.go_btn or self.stay_btn).setDefault(True)
        lay.addSpacing(4)
        lay.addLayout(row)

    def _done(self, choice):
        self.choice = choice
        self.accept()

    @property
    def always(self):
        return self.every.isChecked() and self.choice != SET_UP and self.result() == QtWidgets.QDialog.Accepted


def ask(found, folder, parent=None):
    """Show the screen; what was chosen, and remembered if that was wanted."""
    d = PythonScreen(found, parent)
    d.exec()
    PY.remember(folder, d.choice if d.always else "")
    return d.choice


def at_start(folder, args):
    """Whether Unveil should go on loading here. False: it was started in another Python, or is being set up."""
    if PY.runs_ai() or PY.os.environ.get(PY.RESTARTED):
        return True
    kept = PY.remembered(folder)
    if kept == STAY:
        return True
    found = PY.best()
    choice = RESTART if kept == RESTART and found and found[2] else ask(found, folder)
    return not carry_out(choice, found, folder, args)


def carry_out(choice, found, folder, args=()):
    """Do what was chosen; True if this Unveil should end."""
    try:
        if choice == RESTART:
            PY.restart(found[0], args)
        elif choice == SET_UP:
            PY.set_up()
        else:
            return False
        return True
    except OSError as e:
        PY.remember(folder, "")                       # (or it would fail like this at every start)
        QtWidgets.QMessageBox.warning(None, "Unveil", f"{Path(str(found[0])).name if found else 'Setup'} couldn't be "
                                                      f"started: {e.strerror or e}\n\nUnveil goes on with {PY.called()}.")
        return False
