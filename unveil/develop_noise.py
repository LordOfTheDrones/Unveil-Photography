"""The Develop tab's noise reduction for RAW files: the choice, and the AI's work in
the background (ai_noise.py does the work itself)."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from ir_files import plain_reason

from . import ai_noise as NR
from . import core, models
from .core import H
from .model_download import ensure
from .widgets import hint


def _left(secs):
    return f"about {secs / 60:.0f} min left" if secs > 90 else f"about {max(5, round(secs / 5) * 5):.0f} s left"


class NoisePart:
    """Part of DevelopTab (develop_tab.py), which holds the state these methods work on."""

    # ================================================================ the choice
    def _noise_row(self, s):
        self._noise_job = None           # the AI's work on the open photo: {"args", "stop", "done", "t0"}
        self._noise_waits = False        # the AI has finished, but its photo can't be shown just now
        self._noise_failed = None        # the photo (its args) the AI couldn't do: not tried again by itself
        self.noise_box = QtWidgets.QComboBox()
        for name, method in NR.METHODS.items():
            self.noise_box.addItem(name, method)
        self.noise_box.setToolTip(
            "Noise reduction of RAW files while Unveil develops them.\n"
            "Standard: quick, and as it was before Unveil 1.20.\n"
            "High quality: keeps more texture, takes a few seconds longer.\n"
            "AI (NIND): the cleanest at high ISO. It is a download, runs on this computer only and takes minutes for "
            "a photo, once: the result is kept. It runs again when the RAW white balance changes.")
        if not NR.PACK.works_here:
            ai = self.noise_box.model().item(self.noise_box.findData("nind"))
            ai.setEnabled(False)
            ai.setToolTip(models.not_here())
        self.noise_box.activated.connect(lambda _: self._noise_picked())
        s.row(self.noise_box, label="RAW noise")
        self.noise_state = hint("")
        self.noise_state.setVisible(False)
        s.row(self.noise_state)

    def _show_noise_method(self):
        self.noise_box.setCurrentIndex(self.noise_box.findData(NR.method_of(self.params)))
        self._show_noise_state()

    def _noise_picked(self):
        method = self.noise_box.currentData()
        if method == "nind" and not ensure(self, NR.PACK, "A 24 megapixel photo takes about two minutes on a "
                                                          "4-core processor, and the result is kept."):
            self._show_noise_method()
            return
        self.params["nr_method"] = method
        self._noise_failed = None
        core.alog(f"Develop: RAW noise reduction -> {method}")
        self._mark_sections()
        p = self.src_info.get("path")
        if p and method != "standard" and (not H.is_raw(Path(p)) or self._dt_active()):
            self.status.emit("This works on RAW files developed by Unveil. For other photos use the noise sliders.")
        if self._decoded_otherwise():
            self._gamut_reload()
        else:
            self._noise_follow()
        self.request(True)

    def _noise_otherwise(self):
        """Whether the photo on screen has another noise reduction than chosen now. (High quality
        stands in for the AI until that has finished.)"""
        have, want = self.src_info.get("nr", "standard"), NR.method_of(self.params)
        return have != want and not (want == "nind" and have == "hq")

    def _noise_wanted(self):
        """What the AI still has to do for the photo on screen (see ai_noise.clean), or None."""
        i = self.src_info
        if self.src is None or NR.method_of(self.params) != "nind" or i.get("nr") != "hq":
            return None
        return i.get("nr_args")

    # ================================================================ its work
    def _noise_follow(self):
        """Start the AI on the photo on screen, stop it, or show what it made: whatever is right now."""
        if self.loading:
            return                                        # (called again once that photo is open)
        args = self._noise_wanted()
        if self._noise_job is not None and self._noise_job["args"] != args:
            self._noise_stop()
        if args is not None and self._noise_job is None:
            if NR.is_done(NR.key_of(*args)):
                if self._in_the_middle():
                    if not self._noise_waits:
                        self._noise_waits = True
                        QtCore.QTimer.singleShot(1000, self._noise_again)
                else:
                    self._gamut_reload()
            elif NR.PACK.ready() and args != self._noise_failed:
                self._noise_start(args)
        self._show_noise_state()

    def _in_the_middle(self):
        """Whether opening the photo again now would throw away what is being done to it."""
        return (self.crop_mode or self._smart_busy or not self.blem_btn.isEnabled()
                or QtWidgets.QApplication.mouseButtons() != QtCore.Qt.NoButton)

    def _noise_again(self):
        self._noise_waits = False
        if not self.closing:
            self._noise_follow()

    def _noise_start(self, args):
        job = self._noise_job = {"args": args, "stop": threading.Event(), "done": 0.0, "t0": time.time()}

        def work():
            err = None
            try:
                NR.clean(*args, progress=lambda x: self.bridge.message.emit("noise_progress", (job, x)), stop=job["stop"])
            except NR.Stopped:
                return
            except Exception as e:
                core.alog(f"Develop: AI noise reduction of {args[0]} failed: {e}", "warning", exc=True)
                err = plain_reason(e, args[0])
            self.bridge.message.emit("noise_done", (job, err))
        threading.Thread(target=work, daemon=True, name="ai-noise").start()

    def _noise_stop(self):
        if self._noise_job is not None:
            self._noise_job["stop"].set()
            self._noise_job = None

    def _noise_progress(self, job, x):
        if job is self._noise_job:
            job["done"] = x
            self._show_noise_state()

    def _noise_done(self, job, err):
        if job is not self._noise_job:
            return
        self._noise_job = None
        name, secs = Path(job["args"][0]).name, time.time() - job["t0"]
        if err:
            self._noise_failed = job["args"]
            self._warn("The AI noise reduction didn't work", f"High quality is used for this photo. ({err})")
        elif not self.loading:
            self._toast_next = ("AI noise reduction finished", "The photo now shows it.")
        self.notice.emit("AI noise reduction " + ("failed" if err else "finished"), name, secs, bool(err))
        self._noise_follow()

    # ================================================================ what others need to know
    def _show_noise_state(self):
        text, job = "", self._noise_job
        if NR.method_of(self.params) == "nind":
            if job is not None:
                text = "The AI is working on this photo"
                if job["done"] > 0.02:
                    text += f": {job['done'] * 100:.0f}%, {_left((time.time() - job['t0']) * (1 / job['done'] - 1))}"
                text += ". Until then you see High quality. Choose another to stop."
            elif self._noise_waits:
                text = "The AI has finished with this photo. You see it " + (
                    "when you leave Crop." if self.crop_mode else "in a moment.")
            elif self._noise_wanted() is not None and not self.loading:
                text = "High quality is used: " + (
                    models.not_here() if not NR.PACK.works_here else
                    "the AI model isn't on this computer. Choose AI (NIND) again to download it." if not NR.PACK.ready()
                    else "the AI didn't work on this photo. Choose AI (NIND) again to retry.")
        self.noise_state.setText(text)
        self.noise_state.setVisible(bool(text))

    def _noise_settled(self, title):
        """Before saving: whether to go on. Asks when the AI hasn't finished with this photo."""
        if self._noise_wanted() is None:
            return True
        why = "The AI noise reduction of this photo isn't finished yet." if self._noise_job else \
            "The AI noise reduction hasn't been done for this photo."
        return QtWidgets.QMessageBox.question(
            self, title, f"{why} Go on now, with High quality noise reduction instead?") == QtWidgets.QMessageBox.Yes

    def _noise_tasks(self):
        job = self._noise_job
        return [(f"AI noise reduction of {Path(job['args'][0]).name} (Develop tab)", True)] if job else []
