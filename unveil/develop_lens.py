"""Tone curves, lens correction, the infrared hotspot and flat fields in the Develop tab."""
from __future__ import annotations

import copy
import threading
from pathlib import Path

from PySide6 import QtWidgets

from . import core
from . import hotspot_log as HL
from . import lenses as LN
from . import library as LB
from .core import C, R
from .develop_common import TONE_CURVES, lens_key
from .hotspot_window import HotspotDialog, LearnDialog, save_report

AUTO = "\x01automatic"             # in the flat field list: the one that fits the photo


class LensPart:
    """Part of DevelopTab (develop_tab.py), which holds the state these methods work on."""

    # ================================================================ tone
    def _tone_changed(self, *_):
        self.params["tone_curve"] = TONE_CURVES.get(self.tone_box.currentText(), "clip")
        if self.params["tone_curve"] != "clip" and self.headroom <= 1.0 and self.base is not None:
            self.status.emit("This photo isn't RAW, so nothing above white was kept - the curve only softens "
                             "the brightest tones.")
        self.request(True)

    # ================================================================ lens and flat field
    def _persp(self):
        return C.persp_of(self.params, LN.focal35(self.meta))

    def my_lenses(self, *_):
        """Unveil's list of the user's own lenses."""
        from .lens_window import MyLensesDialog
        d = MyLensesDialog(self, self.main)
        d.exec()
        d.deleteLater()
        self._fill_lens_box()
        if self.meta.get("lens_by_hand") and self.params.get("lens_on"):
            self._reprep()

    def _fill_lens_box(self):
        self.lens_box.blockSignals(True)
        self.lens_box.clear()
        try:
            cam, cands = LN.lens_choices(self.meta) if self.meta else (None, [])
            d = LN.db()
        except Exception:
            cam, cands, d = None, [], None
        best = cands[0]["model"] if cands else None
        self.lens_box.addItem(f"Automatic: {best}" if best else "Automatic (no profile for this lens)"
                              if (self.meta or {}).get("lens_by_hand") else "Automatic (lens not recognised)", "")
        names = [ln["model"] for ln in cands]
        if d:
            others = [ln["model"] for ln in d.lenses_for(cam) if ln["model"] not in names]
            names += others
        for n in names:
            self.lens_box.addItem(n, n)
        cur = self.params.get("lens_name") or ""
        i = self.lens_box.findData(cur) if cur else 0
        if cur and i < 0:
            self.lens_box.addItem(cur, cur)
            i = self.lens_box.count() - 1
        self.lens_box.setCurrentIndex(max(0, i))
        self.lens_box.blockSignals(False)

    def _fill_flat_box(self):
        self.flat_box.blockSignals(True)
        self.flat_box.clear()
        self.flat_box.addItem("None", "")
        self.flat_box.addItem("Automatic", AUTO)
        try:
            for name, info in LN.flats():
                bits = [x for x in (info.get("camera"), info.get("lens"), LN.filter_name(info.get("filter")),
                                    f"{info['focal']:.0f} mm" if info.get("focal") else "",
                                    f"f/{info['fnumber']:g}" if info.get("fnumber") else "") if x]
                self.flat_box.addItem(f"{name} ({', '.join(bits)})" if bits else name, name)
        except Exception:
            pass
        i = self.flat_box.findData(AUTO if self.params.get("flat_auto") else self.params.get("flat") or "")
        self.flat_box.setCurrentIndex(max(0, i))
        self.flat_box.blockSignals(False)

    def _lens_changed(self, *_):
        self.params.update(lens_on=self.lens_chk.isChecked(), lens_name=self.lens_box.currentData() or "",
                           lens_dist=self.lens_dist_chk.isChecked(), lens_tca=self.lens_tca_chk.isChecked(),
                           lens_vig=self.lens_vig_chk.isChecked())
        if self.lens_chk.isChecked() and not LN.db() and not LN.lens_choices(self.meta)[1]:
            self.status.emit("No lens database found - install darktable (it brings lensfun's), or put lensfun "
                             "XML files in the data folder's 'lensfun' folder.")
        self._reprep()

    def _flat_changed(self, *_):
        d = self.flat_box.currentData() or ""
        self.params.update(flat="" if d == AUTO else d, flat_auto=d == AUTO)
        self._mark_sections()
        self._update_lens_label()
        self._reprep()

    def flats_changed(self):
        """Flat fields were made or deleted."""
        self._fill_flat_box()
        self._refit_flat()

    def _refit_flat(self, paths=None):
        """Another flat field may fit the open photo now: its filter tag has changed, or there are more to
        choose from. paths: only if it is one of these."""
        path = self.src_info.get("path")
        if path and paths and str(path) in {str(p) for p in paths}:
            meta = LN.meta_for(path)                               # (another lens may have been set for it)
            if any(meta.get(k) != self.meta.get(k) for k in ("lens", "focal", "fnumber", "lens_by_hand")) and self.meta:
                self.meta = meta
                self._fill_lens_box()
                if self.params.get("lens_on"):
                    self._reprep()
                    return
        if not self.params.get("flat_auto") or self.base is None or self.loading or not path:
            return
        if paths is not None and str(path) not in {str(p) for p in paths}:
            return
        if lens_key(self.params, self.dust_spots, LN.flat_now(self.params, self.meta, path)) != self._lc_key:
            self._reprep()

    def learn_lens(self, *_):
        self.check_hotspot(window=LearnDialog)

    def check_hotspot(self, *_, window=HotspotDialog):
        path = self.src_info.get("path")
        d = window(self, tag=getattr(self, "_tag", "") or "", start=str(Path(path).parent) if path else "")
        d.exec()
        if d.made:
            self.flats_changed()
        d.deleteLater()

    def _set_hotspot(self, **kw):
        for k, v in kw.items():
            self.params[k] = float(v)
            self.sliders[k].set_value(float(v))
        self._mark_sections()
        self._reprep()

    def clear_hotspot(self, *_):
        self._set_hotspot(hot_size=100, hot_bright=0, hot_blue=0, hot_green=0)

    def find_hotspot(self, *_):
        if self.base is None or self.loading or self.provisional or self.is_video():
            self.status.emit("Open a photo first (and wait until it's loaded).")
            return
        base, p, meta, token = self.base, copy.deepcopy(self.params), dict(self.meta), object()
        path = self.src_info.get("path")
        self._hot_token = token
        self.hot_btn.setEnabled(False)
        self.status.emit("Looking for a hotspot...")

        def work():
            import ir_lens as L
            got = None
            try:
                img = base
                if p.get("flat") or p.get("flat_auto"):
                    flat = LN.prepare_extras(p, meta, path).get("flat")
                    img = L.apply_flat(img, flat, float(p.get("flat_strength", 100)) / 100)
                elif path:                                       # this lens's own hotspot, if it is known
                    flat = LN.flat_for(meta, path)[0]
                    much = L.fit_flat(img, flat) if flat is not None else None
                    if much is not None and much >= 40:
                        got = {"flat": much}
                got = got or L.find_hotspot(img)
                if path:
                    HL.found(path, meta, got)
            except Exception as e:
                core.alog(f"Develop: finding the hotspot failed: {e}", "error", exc=True)
            self.bridge.message.emit("hotspot", (token, base, got))
        threading.Thread(target=work, daemon=True).start()

    def _hotspot_done(self, token, base, got):
        if token is not getattr(self, "_hot_token", None):
            return
        self.hot_btn.setEnabled(True)
        if self.loading or base is not self.base:
            return                                       # another photo is open or on its way
        core.alog(f"Develop: hotspot {got}")
        if not got:
            self.status.emit("No clear hotspot found. It takes smooth areas around the middle (sky, snow, a wall); "
                             "otherwise set it with the sliders.")
            return
        if got.get("flat"):
            self._use_flat()
            return
        self._set_hotspot(hot_size=got["size"], hot_blue=got["blue"], hot_green=got["green"])
        self.status.emit("Hotspot colour removed. " + ("Adjust Brightness if the middle is still too light."
                         if got["even"] else "The photo was hard to measure, so check the result and adjust Colour."))

    def _use_flat(self):
        """Find hotspot knows this lens: its flat field instead of a guess by hand."""
        self.params.update(flat="", flat_auto=True)
        self._fill_flat_box()
        self._update_lens_label()
        self._set_hotspot(hot_size=100, hot_bright=0, hot_blue=0, hot_green=0, flat_strength=100)
        self.status.emit("Hotspot and dark corners removed with this lens's own flat field.")

    def save_hotspot_report(self, *_):
        path = self.src_info.get("path")
        said = save_report(self, str(Path(path).parent) if path else "")
        if said:
            self.status.emit(said)

    def make_flat(self, *_):
        start = str(Path(self.src_info["path"]).parent) if self.src_info.get("path") else ""
        exts = " ".join(f"*{e}" for e in sorted(core.PHOTO_EXTS))
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Photos of an evenly lit target (same lens, filter, focal length, aperture)", start,
            f"Photos ({exts});;All files (*)")
        if not files:
            return
        m = LN.meta_for(files[0])
        tagged = {LB.tags().get(f) for f in files} - {""}
        if len(tagged) > 1:
            self.status.emit("These photos are tagged with different filters. Make a flat field for one filter at a time, "
                             "or use Check for a hotspot, which makes them all.")
            return
        tag = next(iter(tagged), getattr(self, "_tag", "") or "")
        guess = " ".join(str(x) for x in (m.get("camera"), LN.filter_name(tag),
                                           f"{m['focal']:.0f}mm" if m.get("focal") else "",
                                           f"f{m['fnumber']:g}" if m.get("fnumber") else "") if x)
        name, ok = QtWidgets.QInputDialog.getText(self, "Flat field", "Name for this flat field:", text=guess.strip())
        if not ok or not name.strip():
            return
        base = self.base
        self.status.emit(f"Making the flat field from {len(files)} photos...")

        def work():
            try:
                info = LN.make_flat(name.strip(), files, tag=tag)
                self.bridge.message.emit("flat_done", (info, None, base))
            except Exception as e:
                core.alog(f"Flat field failed: {e}", "error", exc=True)
                self.bridge.message.emit("flat_done", (None, e, base))
        threading.Thread(target=work, daemon=True).start()

    def _flat_done(self, info, err, base):
        if err:
            self.status.emit(f"Making the flat field failed: {err}")
            return
        if base is not self.base or self.loading:          # another photo is open now: leave its edit alone
            self._fill_flat_box()
            self.status.emit(f"Flat field '{info['name']}' made. Choose it under Infrared hotspot to use it.")
            return
        self.params.update(flat=info["name"], flat_auto=False)
        self._fill_flat_box()
        self.status.emit(f"Flat field '{info['name']}' made from {info['photos']} photos (corners at "
                         f"{info['corner'] * 100:.0f}% of the centre) and switched on for this photo.")
        self._reprep()

    def delete_flat(self, *_):
        name = self.flat_box.currentData()
        if not name or name == AUTO:
            self.status.emit("Choose the flat field to delete in the list first.")
            return
        if QtWidgets.QMessageBox.question(self, "Flat field", f"Delete the flat field '{name}'?") \
                != QtWidgets.QMessageBox.Yes:
            return
        LN.delete_flat(name)
        self.params["flat"] = ""
        self._fill_flat_box()
        self._reprep()

    def _update_lens_label(self):
        ex = self.extras or {}
        auto = bool(self.params.get("flat_auto")) and self.base is not None
        words = ex.get("flat_note") or ""
        self.flat_lbl.setText("" if not auto else "Choosing..." if not words else
                              f"In use: {words}." if ex.get("flat") is not None else f"No flat field used: {words}.")
        self.flat_lbl.setVisible(bool(self.flat_lbl.text()))
        bits = []
        if self.params.get("lens_on"):
            bits.append(ex.get("lens_note") or "")
        if self.params.get("flat"):
            bits.append(f"Flat field: {self.params['flat']}" + ("" if ex.get("flat") is not None else " (not found)"))
        if not bits:
            m = self.meta or {}
            cam = m.get("camera") or "camera unknown"
            lens = m.get("lens") or (("%g-%gmm" % m["lens_range"][:2]) if m.get("lens_range") else "lens not recorded")
            bits.append(f"{cam}, {lens}")
        self.lens_lbl.setText(" ".join(b for b in bits if b))
        n = self.nlf
        m = self.meta or {}
        if n:
            iso = f" ISO {m['iso']:.0f}" if m.get("iso") else ""
            self.noise_lbl.setText(f"Noise model: {n.get('source')} ({m.get('camera') or 'photo'}{iso}). "
                                   f"Strength 50 = about this photo's own noise.")
        else:
            self.noise_lbl.setText("Noise model: not measured (fixed strength).")

    def auto_upright(self, mode="vertical"):
        if self.base is None or self.is_video():
            return
        lc, focal = self._lc(), LN.focal35(self.meta)
        self._measure("Looking for straight lines...", lambda: R.auto_perspective(lc, mode, focal),
                      lambda res: self._uprighted(mode, res))

    def _uprighted(self, mode, res):
        if not res:
            self.status.emit("Couldn't find enough straight lines to set the perspective by.")
            return
        a, pv, ph = res
        self.params.update(angle=float(a), persp_v=float(pv), persp_h=float(ph) if mode == "full" else 0.0)
        for k in ("angle", "persp_v", "persp_h"):
            self.sliders[k].set_value(float(self.params[k]))
        self.params["crop"] = None
        self.status.emit(f"Upright: tilted {pv:+.1f}° vertically" + (f", {ph:+.1f}° horizontally" if mode == "full" else "")
                         + f", turned {a:+.2f}°.")
        core.alog(f"Develop: auto upright {mode}: {res}")
        self._angle_changed(False)
