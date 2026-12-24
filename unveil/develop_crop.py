"""Cropping and straightening in the Develop tab."""
from __future__ import annotations

import threading

from . import core
from .core import R
from .develop_common import ASPECTS


class CropPart:
    """Part of DevelopTab (develop_tab.py), which holds the state these methods work on."""

    # ================================================================ crop
    def toggle_crop(self, on=None):
        on = self.crop_btn.isChecked() if on is None else bool(on)
        if on and (self.base is None or self.is_video()):
            on = False
        if not on:
            self._leave_crop_mode()
            return
        self.crop_btn.blockSignals(True)
        self.crop_btn.setChecked(True)
        self.crop_btn.blockSignals(False)
        self.toggle_spot_tool(False)
        W, H_ = self._base_wh()
        self._ref_scale()
        p = self.params
        ang = float(p.get("angle", 0) or 0)
        ar = self.crop_aspect()
        self._crop_edit = list(p["crop"]) if p.get("crop") else (
            R.auto_crop(W, H_, ang, ar, self._persp()) if (abs(ang) > 1e-3 or self._persp() or
                                                           (ar and abs(ar - W / H_) > 1e-3)) else [0, 0, 1, 1])
        self.crop_mode = True
        self._brush_btn_off()
        self.canvas.set_tool(self.crop_tool)
        self.canvas.setFocus()
        self._tool_hint("Drag the box's corners or edges, or drag inside it. Done (or Esc) shows the result.")
        self._reprep()

    def _leave_crop_mode(self, reprep=True):
        self.crop_btn.blockSignals(True)
        self.crop_btn.setChecked(False)
        self.crop_btn.blockSignals(False)
        was = self.crop_mode
        self.crop_mode = False
        self._crop_edit = None
        if self.canvas.tool is self.crop_tool:
            self.canvas.set_tool(None)
        if was and reprep:
            self._reprep()

    def crop_rect(self):
        return self._crop_edit or [0, 0, 1, 1]

    def crop_aspect(self):
        a = ASPECTS.get(self.aspect_box.currentText(), "orig")
        if a == "orig":
            if self.base is None:
                return None
            W, H_ = self._base_wh()
            return W / H_
        return a

    def set_crop(self, rect, final=False):
        self._crop_edit = list(rect)
        if final and self.base is not None:
            W, H_ = self._base_wh()
            ang = float(self.params.get("angle", 0) or 0)
            rect = R.fit_crop(W, H_, ang, rect, self._persp())
            self._crop_edit = rect
            full = [round(v, 5) for v in rect] == [0, 0, 1, 1] and abs(ang) < 1e-3 and not self._persp()
            self.params["crop"] = None if full else [round(float(v), 6) for v in rect]
            self._update_crop_label()
            self.autosave_timer.start()
            self._commit_edit()
        self.canvas.update()

    def _aspect_changed(self, *_):
        self.params["aspect"] = self.aspect_box.currentText()
        if self.base is None:
            return
        ar = self.crop_aspect()
        W, H_ = self._base_wh()
        ang = float(self.params.get("angle", 0) or 0)
        self._ref_scale()
        if ar is not None:
            if abs(ar - W / H_) < 1e-3 and abs(ang) < 1e-3 and not self._persp() and not self.crop_mode:
                self.params["crop"] = None
            else:
                self.params["crop"] = [round(float(v), 6) for v in R.auto_crop(W, H_, ang, ar, self._persp())]
        if self.crop_mode:
            self._crop_edit = list(self.params["crop"] or [0, 0, 1, 1])
            self.canvas.update()
            self._update_crop_label()
            self.autosave_timer.start()
            self._commit_edit()
        else:
            self._reprep()

    def _angle_changed(self, quick):
        if self.base is None:
            return
        W, H_ = self._base_wh()
        self._ref_scale()
        ang = float(self.params.get("angle", 0) or 0)
        if self.params.get("crop"):
            self.params["crop"] = [round(float(v), 6) for v in R.fit_crop(W, H_, ang, self.params["crop"],
                                                                           self._persp())]
        if self.crop_mode:
            ar = self.crop_aspect()
            self._crop_edit = list(self.params["crop"]) if self.params.get("crop") else (
                R.auto_crop(W, H_, ang, ar, self._persp()) if (abs(ang) > 1e-3 or self._persp()) else [0, 0, 1, 1])
        self._update_crop_label()
        if quick:
            self.prep_timer.start()
        else:
            self._reprep()

    def _measure(self, text, work, done):
        """Run work() in the background, then done(its result) here if the photo is still open.
        Only the newest one counts."""
        self._measuring = token = object()
        base = self.base
        self.status.emit(text)

        def run():
            got = None
            try:
                got = work()
            except Exception as e:
                core.alog(f"Develop: measuring the photo failed: {e}", "warning", exc=True)
            self.bridge.message.emit("measured", (token, base, done, got))
        threading.Thread(target=run, daemon=True, name="develop-measure").start()

    def _measured(self, token, base, done, got):
        if token is self._measuring and base is self.base and not self.loading:
            done(got)

    def auto_straighten(self, *_):
        if self.base is None or self.is_video():
            return
        lc = self._lc()
        self._measure("Looking for a horizon or upright lines...", lambda: R.auto_straighten(lc), self._straightened)

    def _straightened(self, a):
        if a is None:
            self.status.emit("Couldn't find a clear horizon or upright lines to level by.")
            return
        self.params["angle"] = float(a)
        self.sliders["angle"].set_value(float(a))
        self.status.emit(f"Turned {a:+.2f}° to level the photo.")
        core.alog(f"Develop: auto straighten {a:+.2f}")
        self._angle_changed(False)

    def reset_crop(self, *_):
        self.params.update(angle=0.0, crop=None, aspect="Original", persp_v=0.0, persp_h=0.0)
        for k in ("angle", "persp_v", "persp_h"):
            self.sliders[k].set_value(0.0)
        self.aspect_box.setCurrentText("Original")
        if self.crop_mode:
            self._crop_edit = [0, 0, 1, 1]
        self._update_crop_label()
        self._reprep()

    def _update_crop_label(self):
        if self.base is None:
            self.crop_lbl.setText("")
            return
        W, H_ = self._base_wh()
        p = self.params
        ang = float(p.get("angle", 0) or 0)
        crop = self._crop_edit if self.crop_mode else p.get("crop")
        if R.place(0, 0, p.get("spots_ref") or (W, H_), W, H_) is None:
            self.crop_lbl.setText("The crop was made on a photo of another shape and isn't used here.")
        elif R.is_identity(W, H_, ang, crop, self._persp()):
            self.crop_lbl.setText(f"Not cropped ({W} x {H_}).")
        else:
            _, ow, oh = R.geometry(W, H_, ang, crop, self._persp())
            self.crop_lbl.setText(f"Result {ow} x {oh} from {W} x {H_}" + (f", turned {ang:+.2f}°" if abs(ang) > 1e-3 else ""))
