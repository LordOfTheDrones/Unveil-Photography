"""Settings tab: where outside programs are, and where Unveil keeps its data."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from updater.panel import VersionsPanel

from . import core, models, programs
from .model_download import ModelList
from .self_test_panel import SelfTestPanel
from .widgets import Bridge, Section, button, hint, path_row

Qt = QtCore.Qt

def _ffmpeg_places():
    from .video import ffmpeg_candidates
    return ffmpeg_candidates()


TOOLS = {
    # its name in Settings, the commands it may have, and where else it can be
    "darktable_cli": ("Darktable (darktable-cli)", ["darktable-cli"], lambda: [programs.find("darktable")]),
    "gimp": ("GIMP", ["gimp", "gimp-3.0", "gimp-2.10"], lambda: [programs.find("gimp")]),
    "ffmpeg": ("ffmpeg (videos)", ["ffmpeg"], _ffmpeg_places),
}


def apply_ffmpeg():
    """Tell the video code (Develop, Batch Develop, video cleaning) where ffmpeg is."""
    p = find_tool("ffmpeg")
    if p:
        os.environ["UNVEIL_FFMPEG"] = p
    else:
        os.environ.pop("UNVEIL_FFMPEG", None)
    return p


def apply_gpu():
    """Turn the graphics card on or off as the user chose (off unless chosen)."""
    try:
        import ir_gpu
        ir_gpu.set_enabled(bool(core.load_state().get("use_gpu", False)))
    except Exception:
        pass


def find_tool(key):
    """The saved path of an outside program, or a guess from the usual places."""
    saved = core.load_state().get("tools", {}).get(key)
    if saved and Path(saved).exists():
        return saved
    _label, names, places = TOOLS[key]
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    for p in places():
        if p and Path(p).exists():
            return p
    return ""


def open_folder(path):
    path = str(path)
    if os.name == "nt":
        os.startfile(path)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


class SettingsTab(QtWidgets.QWidget):
    status = QtCore.Signal(str)

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.bridge = Bridge()
        self.bridge.message.connect(lambda kind, v: kind == "tools" and (self.dt_lbl.setText(v[0]),
                                                                         self.gimp_lbl.setText(v[1])))
        page = QtWidgets.QHBoxLayout(self)        # one column of readable width, in the middle
        page.setContentsMargins(0, 0, 0, 0)
        col = QtWidgets.QWidget()
        col.setObjectName("panel")
        col.setAttribute(Qt.WA_StyledBackground, True)
        col.setMaximumWidth(980)
        page.addStretch(1)
        page.addWidget(col, 100)
        page.addStretch(1)
        lay = QtWidgets.QVBoxLayout(col)
        lay.setContentsMargins(28, 14, 28, 20)
        lay.setSpacing(0)

        s = self.updates = Section("Updates", key="settings:updates")
        self.versions = VersionsPanel(core.data_dir(), core.alog)
        self.versions.status.connect(self.status)
        self.versions.chosen.connect(self._change_version)
        s.row(self.versions)
        lay.addWidget(s)

        s = Section("Outside programs", key="settings:tools")
        self.edits = {}
        for key, (label, _n, _p) in TOOLS.items():
            e = QtWidgets.QLineEdit(find_tool(key))
            e.setPlaceholderText("Not found - click Browse")
            e.editingFinished.connect(self._save)
            self.edits[key] = e
            s.row(path_row(e, f"Where is {label}?", folder=False, parent=self,
                           filters="Programs (*.exe);;All files (*)" if os.name == "nt" else ""), label=label)
        s.row(hint("Darktable is used without its window (darktable-cli) to develop RAW photos in the "
                   "Develop tab ('Develop RAW with'), with its own private settings - your Darktable library "
                   "isn't touched. GIMP is where photos are sent for further editing. ffmpeg writes videos "
                   "(H.264 MP4) with their sound; without it videos are saved silently. To install it: "
                   "winget install \"FFmpeg (Essentials Build)\" in a terminal, then restart Unveil."))
        self.dt_lbl = hint("", wrap=False)
        s.row(self.dt_lbl, button("Check", self._check_tools), None, label="Status")
        self.gimp_lbl = hint("", wrap=False)
        s.row(self.gimp_lbl, button("Install GIMP plugin", self._install_plugin), None, label="GIMP plugin")
        s.row(hint("The plugin adds File > Send back to Unveil in GIMP: it saves a flattened copy next to the "
                   "file (<name>_gimp.tif, never over it) and opens that in Unveil's Develop tab. Restart GIMP "
                   "after installing."))
        lay.addWidget(s)
        QtCore.QTimer.singleShot(1500, self._check_tools)

        s = Section("Keyboard shortcuts", key="settings:keys")
        s.row(button("Show and change shortcuts...", self.show_shortcuts, "Every shortcut in Unveil, and your own keys"),
              None)
        lay.addWidget(s)

        s = Section("MIDI controller", key="settings:midi")
        s.row(button("Set up a MIDI controller...", self.show_midi,
                     "Move Develop's sliders with real knobs and faders, and give buttons something to do"), None)
        lay.addWidget(s)

        s = Section("Speed", key="settings:speed")
        import ir_gpu
        ok, what = ir_gpu.available()
        self.gpu_chk = QtWidgets.QCheckBox("Use the graphics card where it's quicker")
        self.gpu_chk.setChecked(bool(core.load_state().get("use_gpu", False)) and ok)
        self.gpu_chk.setEnabled(ok)
        self.gpu_chk.toggled.connect(self._gpu_toggled)
        s.row(self.gpu_chk, None)
        self.gpu_lbl = hint((f"Graphics card: {what}." if ok else f"Not available here: {what}.") +
                            " Used for the step it does faster than the processor: the edge-aware "
                            "smoothing behind Develop's detail and mask tools. Everything else, noise "
                            "reduction included, stays on the processor, which measured as fast or faster "
                            "for it. If the card or its driver ever fails, Unveil goes back to the "
                            "processor and notes it in the log. Results can differ from the processor's by "
                            "a hair.")
        s.row(self.gpu_lbl)
        lay.addWidget(s)

        s = Section("Data", key="settings:data")
        d = core.data_dir()
        s.row(QtWidgets.QLabel(str(d)), button("Open", lambda: open_folder(d)), None, label="Data folder")
        logs = d / "logs"
        s.row(QtWidgets.QLabel(str(logs)), button("Open", lambda: open_folder(logs)), None, label="Logs")
        s.row(hint("Settings, the cleaning queue, saved looks and the per-camera blur models live here. "
                   "They are shared with the old IR Hotpixel Cleaner window."))
        prof = core.data_dir() / "lensfun"
        try:
            from . import lenses as LN
            prof_txt = LN.status()
        except Exception as e:
            prof_txt = f"camera profiles not available: {e}"
        self.prof_lbl = hint(prof_txt + ". Lens and noise profiles come from darktable's install; put newer "
                             "lensfun XML files in this folder to add or update lenses.")
        s.row(button("Open folder", lambda: (prof.mkdir(parents=True, exist_ok=True), open_folder(prof))), None,
              label="Camera profiles")
        s.row(button("My lenses...", lambda: self.main.library.my_lenses(),
                     "Your own lenses, which cameras don't recognise: their numbers, a correction profile and what was learned"), None,
              label="Your own lenses")
        s.row(self.prof_lbl)
        lay.addWidget(s)

        s = Section("Self-test", key="settings:selftest")
        self.self_test = SelfTestPanel()
        self.self_test.status.connect(self.status)
        s.row(self.self_test)
        lay.addWidget(s)

        from .notify import NotifySection
        s = Section("Notifications", key="settings:notify")
        self.notify_box = NotifySection(lambda: getattr(self.main, "notifier", None))
        s.row(self.notify_box)
        lay.addWidget(s)

        from .maplearn_panel import MapLearnSection
        self.maplearn = MapLearnSection(self)
        self.maplearn.status.connect(self.status)
        lay.addWidget(self.maplearn)

        s = Section("Blur check", key="settings:blur")
        from .core import F
        det, kind = F.face_detector()
        models_dir = F.face_model_dirs()[0]
        if det is not None:
            face_txt = f"Face check on ({'YuNet' if kind == 'yunet' else 'Haar cascade'}: {Path(F._FACE['path']).name})"
        else:
            face_txt = "Face check off - no face model file found"
        self.face_lbl = QtWidgets.QLabel(face_txt)
        s.row(self.face_lbl, button("Open Models folder", lambda: (models_dir.mkdir(exist_ok=True),
                                                                    open_folder(models_dir))), None)
        s.row(hint("The face check finds photos where the focus missed a person's face. It needs one model file "
                   "from OpenCV in the Models folder (then restart Unveil): face_detection_yunet_2023mar.onnx "
                   "from github.com/opencv/opencv_zoo (models/face_detection_yunet), or "
                   "haarcascade_frontalface_default.xml from github.com/opencv/opencv (data/haarcascades). "
                   "Bursts, spot check and training work without it."))
        lay.addWidget(s)

        s = Section("AI models", key="settings:models")
        self.model_list = ModelList()
        s.row(self.model_list)
        if not models.supported():
            self.python_btn = button("Turn on the AI features...", self._other_python,
                                     "Restart Unveil in a Python they work with, or see how to get one")
            s.row(hint(f"{models.PY.FEATURES} don't work with {models.PY.called()}, so they are switched off."))
            s.row(self.python_btn, None)
        s.row(hint("All of these are optional: you don't have to install or use them, and the rest of Unveil works "
                   "without them. They run on this computer, and your photos aren't sent anywhere."))
        s.setVisible(bool(models.PACKS))
        lay.addWidget(s)

        s = Section("Cameras", key="settings:cameras", open_=False)
        s.row(hint("How strict the blur check is for each camera is set in Review > Camera models. The "
                   "hot-pixel map is chosen in the Clean tab."))
        lay.addWidget(s)

        about = hint(f"{core.APP_NAME} {core.VERSION}  -  Qt {QtCore.qVersion()}, "
                     f"Python {sys.version.split()[0]}", wrap=False)
        lay.addWidget(about)
        lay.addStretch(1)

    def show_shortcuts(self, *_):
        from .shortcut_panel import ShortcutDialog
        ShortcutDialog(self.window()).exec()

    def _change_version(self, what):
        """Another version of Unveil, or settings from before a change: done once the window has closed (boot.py)."""
        self.main.start_next = what
        self.main.close()

    def _other_python(self, *_):
        """The screen from start-up again (python_screen.py)."""
        from . import python_screen as PS
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)       # (a second: it asks each Python)
        try:
            found = models.PY.best()
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        choice = PS.ask(found, core.data_dir(), self.window())
        if choice != PS.STAY:
            self.main.start_next = (choice, found)
            self.main.close()

    def show_midi(self, *_):
        from .midi_panel import MidiDialog
        MidiDialog(self.main.midi, self.window()).exec()

    def busy_tasks(self):
        return self.maplearn.busy_tasks() + self.self_test.busy_tasks() + \
            ([("Downloading another version of Unveil", False)] if self.versions.busy() else [])

    def _check_tools(self):
        """Ask both programs for their version (in the background)."""
        import threading
        from . import darktable as DT
        from . import gimp as G
        dt, gp = self.edits["darktable_cli"].text().strip(), self.edits["gimp"].text().strip()
        ff = self.edits["ffmpeg"].text().strip()
        self.dt_lbl.setText("Checking...")

        known = dict(core.load_state().get("tool_versions", {}))

        def ver(exe, ask):
            """A program's version, asked once per program file (it can take seconds)."""
            try:
                stamp = f"{Path(exe).stat().st_mtime:.0f}"
            except OSError:
                return ""
            k = known.get(exe)
            if k and k[0] == stamp and k[1]:
                return k[1]
            v = ask(exe)
            known[exe] = [stamp, v]
            core.save_state({"tool_versions": known})
            return v

        def work():
            dv = ver(dt, DT.version) if dt and Path(dt).exists() else "darktable-cli not found"
            gv = ver(gp, G.version) if gp and Path(gp).exists() else ""
            self._gimp_ver = gv
            plug = ("installed" if G.plugin_installed(gv) else "not installed") if gv else "GIMP not found"
            fv = ver(ff, _ffmpeg_version) if ff and Path(ff).exists() else "not found"
            self.bridge.message.emit("tools", (f"{dv}   |   GIMP {gv or 'not found'}   |   ffmpeg {fv}", plug))
        threading.Thread(target=work, daemon=True).start()

    def _install_plugin(self):
        from . import gimp as G
        gp = self.edits["gimp"].text().strip()
        ver = getattr(self, "_gimp_ver", "") or (G.version(gp) if gp else "")
        if not ver:
            QtWidgets.QMessageBox.information(self, "GIMP", "Set where GIMP is first (above).")
            return
        try:
            f = G.install_plugin(ver)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "GIMP", f"Couldn't install the plugin: {e}")
            return
        self.gimp_lbl.setText("installed")
        self.status.emit(f"GIMP plugin installed in {f.parent} - restart GIMP to see File > Send back to Unveil.")

    def _gpu_toggled(self, on):
        core.save_state({"use_gpu": bool(on)})
        apply_gpu()
        core.alog(f"Graphics card {'on' if on else 'off'}")

    def _save(self):
        tools = dict(core.load_state().get("tools", {}))
        for k, e in self.edits.items():
            tools[k] = e.text().strip()
        core.save_state({"tools": tools})
        apply_ffmpeg()


def _ffmpeg_version(exe):
    try:
        out = subprocess.run([exe, "-hide_banner", "-version"], capture_output=True, text=True, timeout=20,
                             creationflags=0x08000000 if os.name == "nt" else 0).stdout
        return out.split()[2] if out.startswith("ffmpeg version") else "found"
    except Exception:
        return "found (didn't answer)"
