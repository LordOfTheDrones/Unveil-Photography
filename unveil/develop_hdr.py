"""The Develop tab's HDR settings, and its HDR view."""
from __future__ import annotations

import copy
import threading

import cv2
from PySide6 import QtWidgets

import ir_hdr as HD

from . import core
from .core import C
from .develop_common import _tip
from .widgets import button, hint


class HdrPart:
    """Part of DevelopTab (develop_tab.py), which holds the state these methods work on."""

    def _hdr_card(self):
        s = self._section("HDR", "adjust", open_=False, keys=("hdr", "hdr_peak", "hdr_boost"))
        self.hdr_view = None                          # the window that shows the photo in HDR
        self.hdr_chk = QtWidgets.QCheckBox("Brighter than white on HDR screens")
        self.hdr_chk.setToolTip("Phones, tablets and many newer screens can show highlights brighter than white. "
                                "Other screens show the photo exactly as without this.")
        self.hdr_chk.clicked.connect(self._hdr_changed)
        s.row(self.hdr_chk)
        self.hdr_rows = [
            _tip(self._slider(s, "Brightest", "hdr_peak", 0.5, 4.0, "{:.1f} EV", 2.0, step=0.1),
                 "The most the highlights may go above white. 1 EV is twice as bright as white, 2 EV four times"),
            _tip(self._slider(s, "Highlight boost", "hdr_boost", 0, 100, "{:.0f}%", 50.0),
                 "0%: only light above white that the RAW file holds. Higher: everything bright in the photo "
                 "gets brighter too, which JPEG and TIFF photos need")]
        self.hdr_show_chk = QtWidgets.QCheckBox("Show what gets brighter")
        self.hdr_show_chk.setToolTip("Works on any screen. Yellow: a little brighter than white, red: up to the limit")
        self.hdr_show_chk.toggled.connect(lambda on: self._show_only(self.skin_show_chk, on))
        s.row(self.hdr_show_chk)
        self.hdr_btn = button("View in HDR", self.view_hdr, "The photo on the whole screen, in HDR if the screen has "
                              "it switched on")
        s.row(self.hdr_btn)
        s.row(hint("Save as JPEG to keep it: one file for all screens. TIFF and PNG are saved without HDR."))

    def _hdr_changed(self, on):
        self.params["hdr"] = bool(on)
        self._next_what = "HDR"
        self._show_hdr()
        self._mark_sections()
        self.request(True)

    def _show_hdr(self):
        """The controls as the edit has them (sliders are set by sync_controls)."""
        on = bool(self.params.get("hdr"))
        self.hdr_chk.setChecked(on)
        for r in self.hdr_rows:
            r.set_visible(on)
        for w in (self.hdr_show_chk, self.hdr_btn):
            w.setVisible(on)
        if not on:
            self.hdr_show_chk.setChecked(False)

    def _show_only(self, other, on):
        """One of the two boxes that colour the preview was ticked: only one can be read at a time."""
        if on:
            other.setChecked(False)
        self.request(True)

    # ---- the view
    def view_hdr(self):
        if self.src is None or self.loading or self.is_video():
            self.status.emit("Open a photo first.")
            return
        if self.hdr_view is not None or not self.hdr_btn.isEnabled():
            return
        self.hdr_btn.setEnabled(False)
        screen = self.screen()
        size, dpr = screen.size(), screen.devicePixelRatio()
        most_w, most_h = size.width() * dpr, size.height() * dpr
        src, hr, nlf, mask = self.src, self.headroom, self.nlf, self._mask_ctx()
        params = self._eff_params(copy.deepcopy(self.params))
        steps = C.build_steps(params, copy.deepcopy(self.action_steps), hr)
        ctx = dict(self._ctx(steps) if steps else {}, **mask)
        if nlf:
            ctx["nlf"] = nlf

        def work():
            try:
                h, w = src.shape[:2]
                k = min(1.0, most_w / w, most_h / h)
                img = cv2.resize(src, (max(1, round(w * k)), max(1, round(h * k))), interpolation=cv2.INTER_AREA) \
                    if k < 1 else src
                scale = img.shape[1] / w
                final = C.run_steps_banded(C.to_float(img), steps, dict(ctx, scale=scale, full_width=w, full_height=h,
                                                                       origin=(0, 0)))
                gain = HD.stops(final, HD.above_white(img, params, hr, w, scale), params)
                self.bridge.message.emit("hdr_view", (final, gain, None))
            except Exception as e:
                core.alog(f"Develop: HDR view failed: {e}", "error", exc=True)
                self.bridge.message.emit("hdr_view", (None, None, e))
        threading.Thread(target=work, daemon=True, name="hdr-view").start()

    def _open_hdr_view(self, final, gain, err):
        self.hdr_btn.setEnabled(True)
        if self.closing or self.hdr_view is not None:
            return
        if err is None:
            try:
                from .hdr_view import HdrView            # (Qt Quick is only loaded when it is needed)
                self.hdr_view = HdrView(final, gain, self.screen())
            except Exception as e:
                core.alog(f"Develop: HDR view failed: {e}", "error", exc=True)
                err = e
        if err is not None:
            self.status.emit("The HDR view couldn't be opened - details in the log.")
            return
        self.hdr_view.setTransientParent(self.window().windowHandle())
        self.hdr_view.closed.connect(self._hdr_view_closed)
        self.hdr_view.showFullScreen()
        self.hdr_view.requestActivate()

    def _hdr_view_closed(self):
        view, self.hdr_view = self.hdr_view, None
        if view is not None:
            view.deleteLater()
        self.canvas.setFocus()
