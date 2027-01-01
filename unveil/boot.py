"""Start-up: a small splash window with a progress bar, shown as soon as Qt is up,
while the heavy parts (numpy, OpenCV, the cleaning and colour engines, the tabs)
load. Nothing here imports those parts at module level, so the splash appears
before they start loading."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

from PySide6 import QtCore, QtGui, QtNetwork, QtWidgets
from PySide6.QtCore import Qt

from updater import versions

HERE = Path(__file__).resolve().parent.parent          # the program folder
APP_NAME = "Unveil"

# What start-up does, in order, with a rough share of the time each takes
# (measured on the laptop; only used to move the bar evenly).
STEPS = [
    ("numpy", "Loading numpy and OpenCV", 18),
    ("engine", "Loading the hot-pixel and noise engine", 10),
    ("color", "Loading the colour and develop engine", 14),
    ("tools", "Loading the focus and retouch tools", 6),
    ("settings", "Reading your settings", 4),
    ("Clean", "Building the Clean tab", 6),
    ("Library", "Building the Library tab", 8),
    ("Review", "Building the Review tab", 6),
    ("Develop", "Building the Develop tab", 12),
    ("Combine", "Building the Combine tab", 4),
    ("Settings", "Building the Settings tab", 3),
    ("gimp", "Checking the GIMP link", 3),
    ("window", "Opening the window", 2),
]


def version():
    """VERSION from core.py without importing it (that would load everything)."""
    try:
        m = re.search(r'^VERSION = "([^"]+)"', (HERE / "unveil" / "core.py").read_text(encoding="utf-8"), re.M)
        return m.group(1) if m else ""
    except OSError:
        return ""


def _server_name():
    """One Unveil per user: a second start hands its photo/folder to the first."""
    import getpass
    try:
        user = getpass.getuser()
    except Exception:
        user = "user"
    return "Unveil-" + re.sub(r"[^A-Za-z0-9_.-]", "_", user)


def forward_to_running(paths):
    """If Unveil is already running, give it these paths and return True. (Full paths: the running
    Unveil was started in another folder.)"""
    sock = QtNetwork.QLocalSocket()
    sock.connectToServer(_server_name())
    if not sock.waitForConnected(1000):
        return False
    sock.write(json.dumps({"paths": [os.path.abspath(str(p)) for p in paths]}).encode("utf-8"))
    sock.flush()
    sock.waitForBytesWritten(2000)
    sock.disconnectFromServer()
    return True


class Splash(QtWidgets.QWidget):
    """A frameless start-up window: icon, name, version, what's loading, progress bar."""

    def __init__(self, steps=STEPS):
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.steps = list(steps)
        self.weights = {k: w for k, _, w in self.steps}
        self.texts = {k: t for k, t, _ in self.steps}
        self.total = sum(self.weights.values()) or 1
        self.done = 0
        self.current = None
        self.started = time.time()
        self.log = []                                   # (step, seconds) for the app log
        self.closed = False
        self._final = None
        self.setFixedSize(480, 230)
        self.setObjectName("splash")
        self.setStyleSheet(
            "#splash { background: #1e1f22; border: 1px solid #34363b; border-radius: 10px; }"
            "QLabel { color: #d8dadf; background: transparent; }"
            "#title { font-size: 22pt; font-weight: 600; color: #f0f1f3; }"
            "#sub { color: #8b9099; }"
            "#what { color: #b9bcc3; }"
            "QProgressBar { background: #323339; border: none; border-radius: 4px; height: 8px; }"
            "QProgressBar::chunk { background: #d4ac35; border-radius: 4px; }")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 22)
        top = QtWidgets.QHBoxLayout()
        icon = QtWidgets.QLabel()
        for name in ("unveil.png", "icon.png"):
            p = HERE / name
            if p.exists():
                pm = QtGui.QPixmap(str(p))
                if not pm.isNull():
                    icon.setPixmap(pm.scaled(72, 72, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                    break
        top.addWidget(icon)
        names = QtWidgets.QVBoxLayout()
        title = QtWidgets.QLabel(APP_NAME)
        title.setObjectName("title")
        v = version()
        what = versions.title()
        sub = QtWidgets.QLabel(("Version " + v + "  ·  " if v else "") + (what or "infrared photo cleaner and developer"))
        sub.setFixedWidth(330)
        sub.setWordWrap(True)
        sub.setObjectName("sub")
        names.addWidget(title)
        names.addWidget(sub)
        top.addLayout(names, 1)
        lay.addLayout(top)
        lay.addStretch(1)
        self.what = QtWidgets.QLabel("Starting...")
        self.what.setObjectName("what")
        lay.addWidget(self.what)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        lay.addWidget(self.bar)
        scr = QtGui.QGuiApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            self.move(g.center() - self.rect().center())

    def step(self, key, text=None):
        """Mark the previous step done and show this one as loading."""
        now = time.time()
        if self.current is not None:
            self.done += self.weights.get(self.current, 0)
            self.log.append((self.current, now - self._t))
        self.current, self._t = key, now
        self.what.setText((text or self.texts.get(key) or str(key)) + "...")
        self.bar.setValue(int(1000 * min(self.done, self.total) / self.total))
        self._pump()

    def _pump(self):
        if self.isVisible():
            self.repaint()
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.ExcludeUserInputEvents)

    def finish(self, window=None):
        if self.current is not None:
            self.log.append((self.current, time.time() - self._t))
            self.current = None
        self.bar.setValue(1000)
        self._pump()
        self._final = self.summary()
        self.closed = True
        self.close()
        self.deleteLater()

    def summary(self):
        if self._final:
            return self._final
        return ", ".join(f"{k} {s:.1f}s" for k, s in self.log) + f"; total {time.time() - self.started:.1f}s"


def change_version(what, folder):
    """Chosen in Settings > Updates: another version, or settings from before. Starts Unveil again."""
    from .core import alog
    steps = []
    splash = Splash([(i, "", 1) for i in range(4)])
    splash.show()

    def say(text):
        alog(f"Updates: {text}")
        splash.step(len(steps), text)
        steps.append(text)
    wrong = versions.carry_out(what, folder, say)
    splash.finish()
    if wrong:
        alog(f"Updates: {wrong}", "warning")
        QtWidgets.QMessageBox.warning(None, APP_NAME, wrong)


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    QtWidgets.QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(argv)
    if forward_to_running(argv[1:]):          # already running: hand over and quit (no splash, no second log)
        return 0
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setDesktopFileName("unveil")          # Linux: matches unveil.desktop (taskbar icon, Wayland app id)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Unveil.App")
        except Exception:
            pass
    from ir_datadir import app_data_dir
    from .python_screen import at_start, carry_out
    if not at_start(app_data_dir(), argv[1:]):         # the AI features need another Python, and the user wants that
        return 0
    splash = Splash()
    splash.show()
    splash.step("numpy")
    try:
        import numpy  # noqa: F401
        import cv2  # noqa: F401
        splash.step("engine")
        import ir_hotpixel_fix  # noqa: F401
        splash.step("color")
        import ir_color  # noqa: F401
        splash.step("tools")
        import ir_focus  # noqa: F401
        import ir_retouch  # noqa: F401
        splash.step("settings")
        from . import core
        core.setup_logging()
        now = versions.installed()
        core.alog(f"Version: {versions.called(now['version'], now['kind'], now['name'])}, commit {now['sha'][:10] or 'not known'}")
        from .app import MainWindow
        from .widgets import apply_theme
        apply_theme(app)
        try:
            w = MainWindow(progress=splash.step)
        except Exception as e:                # perhaps a damaged settings file: try once without them
            core.alog(f"The window couldn't be built: {e}", "error", exc=True)
            moved = core.start_afresh()
            try:
                w = MainWindow(progress=splash.step)
            except Exception:
                core.put_back(moved)          # it wasn't the settings
                raise
        splash.step("window")
        w.show()
        splash.finish(w)
        w.raise_()                            # the splash had the focus: hand it to the window
        w.activateWindow()
        core.alog(f"Start-up: {splash.summary()}")
    except BaseException:
        if not splash.closed:
            splash.close()
        raise
    if argv[1:]:                              # a photo or folder given (e.g. from GIMP or "Open with")
        w.handle_paths(argv[1:])
    w.open_work.start()                       # offers what was open if Unveil crashed
    code = app.exec()
    if w.start_next:                          # chosen in Settings: go on in another Python
        w.server.close()                      # (or the new Unveil would hand over to this one)
        if w.start_next[0] in ("change", "undo", "settings"):
            change_version(w.start_next, app_data_dir())
        else:
            carry_out(*w.start_next, app_data_dir())
    return code
