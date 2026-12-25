"""The Develop tab's choices for RAW photos: the engine and the white balance."""
from __future__ import annotations

import copy
from pathlib import Path

from . import ai_noise as NR
from . import core
from . import darktable as DT
from . import library as LB
from .core import C, H
from .widgets import choose_wb, photo_hub
from .develop_common import RAW_ENGINES


class RawPart:
    """Part of DevelopTab (develop_tab.py), which holds the state these methods work on."""

    # ================================================================ raw engine
    def _engine(self):
        return RAW_ENGINES.get(self.engine_box.currentText(), "unveil")

    def _dt_active(self):
        p = self.src_info.get("path")
        return bool(p) and self._engine() == "darktable" and H.is_raw(Path(p)) and bool(self.src_info.get("darktable"))

    def darktable(self):
        """The Darktable runner, or None (with a message) if darktable-cli isn't set up."""
        from .settings_tab import find_tool
        cli = DT.find_cli(find_tool("darktable_cli"))
        if not cli:
            return None
        if self._dt is None or self._dt.cli != cli:
            self._dt = DT.Darktable(cli, DT.default_dir())
        return self._dt

    def _engine_changed(self):
        s = core.load_settings()
        s.update(raw_engine=self.engine_box.currentText(), dt_highlights=self.hl_box.currentText())
        core.save_settings(s)
        self.hl_box.setEnabled(self._engine() == "darktable")
        core.alog(f"Develop: RAW engine {self.engine_box.currentText()}, highlights {self.hl_box.currentText()}")
        p = self.src_info.get("path")
        if p and H.is_raw(Path(p)):
            self.load(p, keep_view=True)

    def _redevelop(self):
        p = self.src_info.get("path")
        if p and self._dt_active() and abs(self.params.get("exposure", 0) - self.dt_ev) > 1e-3:
            self.load(p, keep_view=True)

    def _eff_params(self, params):
        """The colouring parameters for the image on screen: exposure Darktable
        already applied isn't applied twice."""
        if self.dt_ev:
            params = copy.deepcopy(params)
            params["exposure"] = float(params.get("exposure", 0)) - self.dt_ev
        return params

    # ================================================================ white balance
    def _raw_wb_value(self):
        return core.RAW_WB_CHOICES.get(self.rawwb_box.currentText(), "as-shot")

    def _soft_gamut(self):
        return self.params.get("gamut") == "soft"

    def _gamut_changed(self, *_):
        self.params["gamut"] = "soft" if self.gamut_chk.isChecked() else "clip"
        core.alog(f"Develop: strong colours -> {self.params['gamut']}")
        self._gamut_reload()
        self.request(True)

    def _sensor_changed(self, *_):
        self.params["mono_raw"] = self.sensor_chk.isChecked()
        core.alog(f"Develop: black and white from the sensor -> {self.params['mono_raw']}")
        self._mark_sections()
        p = self.src_info.get("path")
        if self.params["mono_raw"] and p and (not H.is_raw(Path(p)) or self._dt_active()):
            self.status.emit("This works on RAW files developed by Unveil. For other photos use the Monochrome "
                             "mix or a black and white look.")
        self._gamut_reload()
        self.request(True)

    def _decoding(self):
        """How the RAW file is decoded: (strong colours squeezed in, black and white, noise reduction)."""
        return self._soft_gamut(), bool(self.params.get("mono_raw")), NR.method_of(self.params)

    def _decoded_otherwise(self):
        """Whether the photo on screen was decoded with other settings than chosen now."""
        i = self.src_info
        return "soft_gamut" in i and (bool(i["soft_gamut"]) != self._soft_gamut() or
                                      (bool(self.params.get("mono_raw")) != i.get("mono_wanted", False)) or
                                      self._noise_otherwise())

    def _gamut_reload(self):
        """Develop the RAW file again: strong colours are squeezed in while it is decoded."""
        p = self.src_info.get("path")
        if p and H.is_raw(Path(p)) and not self._dt_active():
            self.load(p, keep_view=True)

    def _raw_wb_changed(self, title="White balance changed", text=""):
        """Develop the RAW file again with the white balance now chosen, and say so on the photo."""
        core.alog(f"Develop: RAW white balance -> {self.rawwb_box.currentText()}")
        p = self.src_info.get("path")
        if p and H.is_raw(Path(p)):
            self._wb_busy(title, text)
            self.load(p, keep_view=True)
        else:
            self.status.emit("RAW white balance applies to NEF/DNG files; for TIFF/JPEG use Pick neutral.")

    def _wb_busy(self, title="White balance changed", text=""):
        self._toast_next = (title, text or f"Now: {self.rawwb_box.currentText()}")
        self.toast.say("Changing the white balance...", "Developing the photo again.", "busy")

    def _warn(self, title, text):
        self.toast.say(title, text, "warn")
        self.status.emit(f"{title}: {text}" if text else title)

    def toggle_pick(self):
        if self.src is None:
            return
        if self.canvas.picking:
            self._end_pick()
            return
        self.canvas.start_pick()
        self.canvas.setFocus()
        self.pick_btn.setText("Click the photo...")

    def _end_pick(self):
        self.canvas.stop_pick()
        self._pick_filter = self._pick_point = self._pick_skin = False
        self.pick_btn.setText("Pick neutral")
        self.point_btn.setText("Pick a colour")
        self.skin_btn.setText("Add skin" if self.params.get("skin") else "Pick skin")
        self.savewb_btn.setText("Save for this filter")

    # ---- your own white balance for a camera and filter
    def _filter_wb_photo(self):
        """(path, camera, tag) of the RAW photo on screen, or None after saying what is missing."""
        p = self.src_info.get("path")
        if self.src is None or self.loading or not p or not H.is_raw(Path(p)):
            self._warn("This needs a RAW file", "Open the camera's own file first (NEF, CR3, DNG...).")
            return None
        tag, camera = LB.tags().get(p), LB.camera_of(p)
        if not tag:
            self._warn("Choose the filter first", "Look panel > Filter: the filter this photo was taken with.")
            return None
        if not camera:
            self._warn("Unknown camera", "This file doesn't say which camera took it.")
            return None
        return p, camera, tag

    def toggle_filter_pick(self):
        if self.canvas.picking:
            was = self._pick_filter
            self._end_pick()
            if was:
                return
        got = self._filter_wb_photo()
        if got is None:
            return
        self._pick_filter = True
        self.canvas.start_pick()
        self.canvas.setFocus()
        self.savewb_btn.setText("Click the photo...")
        self.status.emit(f"Click a grey or white card, or sunlit foliage: it sets the white balance for "
                         f"{LB.FILTERS[got[2]][0]} on the {got[1]}. Zoom in to measure a smaller area.")

    def _picked_filter(self, ix, iy):
        got = self._filter_wb_photo()
        if got is None:
            return
        path, camera, tag = got
        x, y = self._to_base(ix, iy)
        w, h = self._base_wh()
        lens = self.extras.get("lens")
        if lens is not None:
            x, y = lens.unmap_point(x, y, w, h)
        if not (0 <= x < w and 0 <= y < h):
            return
        radius = min(0.015, 40 / max(self.canvas.zoom, 0.01) / max(w, h))
        try:
            g = C.measure_raw_wb(path, x / w, y / h, radius)
            name = LB.filter_wb().add(camera, tag, g, path)
            photo_hub().looksChanged.emit(None)      # new photos with this filter look different now
        except (ValueError, OSError) as e:
            self._warn("White balance not saved", f"{str(e)[:1].upper()}{str(e)[1:]}. Click 'Save for this filter' and "
                       "try another spot.")
            return
        core.alog(f"Develop: white balance for {camera}, {tag} -> {[round(v, 3) for v in g]} from {Path(path).name}")
        choose_wb(self.rawwb_box, name)
        self.reset_wb()                           # a neutral picked before would come on top of it
        self._refresh_wb_lists()
        self._raw_wb_changed("White balance saved and applied", f"{LB.FILTERS[tag][0]} photos from the {camera} "
                             "start with it from now on. Photos you have already edited don't change.")

    def forget_filter_wb(self):
        got = self._filter_wb_photo()
        if got is None:
            return
        _path, camera, tag = got
        what = f"{LB.FILTERS[tag][0]} on the {camera}"
        if LB.filter_wb().current(camera, tag) is None:
            self.status.emit(f"No white balance of your own is saved for {what}.")
            return
        try:
            LB.filter_wb().forget(camera, tag)
        except OSError as e:
            self.status.emit(f"Couldn't change the saved white balance: {e}")
            return
        core.alog(f"Develop: forgot the white balance for {camera}, {tag}")
        photo_hub().looksChanged.emit(None)
        self._refresh_wb_lists()
        text = f"New photos with {what} start with the built-in white balance. This photo hasn't changed."
        self.toast.say("Saved white balance forgotten", text)
        self.status.emit(f"Forgotten: {text}")

    def _show_own_wb(self):
        """Say whether a white balance of your own is saved for this photo's camera and filter."""
        p = self._cur_path()
        tag = LB.tags().get(p) if p else ""
        own = LB.wb_for(p, tag) if tag else None
        own = own if own in LB.filter_wb().names() else None
        self.forgetwb_btn.setEnabled(own is not None)
        self.ownwb_lbl.setText(f"Your own is saved: {own}" if own else "")
        self.ownwb_lbl.setVisible(own is not None)

    def _refresh_wb_lists(self):
        self._show_own_wb()
        choose_wb(self.rawwb_box, self.rawwb_box.currentText())
        clean = getattr(self.main, "clean", None)
        if clean is not None:
            choose_wb(clean.rawwb_box, clean.rawwb_box.currentText())

    def _picked(self, ix, iy):
        measure, point, skin = self._pick_filter, self._pick_point, self._pick_skin
        self._end_pick()
        h, w = self.src.shape[:2]
        if not (0 <= ix < w and 0 <= iy < h):
            return
        if measure:
            self._picked_filter(ix, iy)
            return
        if point:
            self._picked_point(ix, iy)
            return
        if skin:
            self._picked_skin(ix, iy)
            return
        r = max(2, int(3 / max(self.canvas.zoom, 0.05)))
        y0, y1 = max(0, int(iy) - r), min(h, int(iy) + r + 1)
        x0, x1 = max(0, int(ix) - r), min(w, int(ix) + r + 1)
        patch = C.to_float(self.src[y0:y1, x0:x1])
        g = C.pick_neutral(patch, patch.shape[1] // 2, patch.shape[0] // 2, r)
        self.params["wb"] = [float(x) for x in g]
        self.params["temp"] = self.params["tint"] = 0
        core.alog(f"Develop: neutral picked at {int(ix)},{int(iy)} -> gains {[round(x, 3) for x in g]}")
        self.status.emit(f"White balance set from the point you clicked "
                         f"(R x{g[0]:.2f}, G x{g[1]:.2f}, B x{g[2]:.2f}).")
        self.sync_controls()
        self.request(True)

    def reset_wb(self):
        self.params["wb"] = [1.0, 1.0, 1.0]
        self.params["temp"] = self.params["tint"] = 0
        self.sync_controls()
        self.request(True)
