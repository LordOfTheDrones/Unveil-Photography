"""The Develop tab's colours: sliders, curves, colour grading, single colours, looks and
Photoshop actions."""
from __future__ import annotations

import copy
import json
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from PySide6 import QtCore, QtWidgets

from . import core
from . import develop_store as DS
from . import library as LB
from . import shortcuts as SC
from .core import C, H
from .grade_widgets import Swatch
from .widgets import choose_wb, np_to_qimage, photo_hub
from .develop_common import (SWAPS, RETOUCH, PER_PHOTO, LOOK_DETAIL, CAMERA, ASPECTS, TONE_CURVES, LOOK_THUMB,
                             PREPARED, CURVE_NAMES, MOST_POINTS, SKIN_BRUSH_SOFT, _get, _set)

Qt = QtCore.Qt


class LookPart:
    """Part of DevelopTab (develop_tab.py), which holds the state these methods work on."""

    # ================================================================ params
    def _slider_moved(self, key, v, quick):
        _set(self.params, key, float(v))
        if key in ("angle", "persp_v", "persp_h"):
            self._angle_changed(quick)
            return
        if key in ("flat_strength", "hot_size", "hot_bright", "hot_blue", "hot_green"):
            self._mark_sections()
            if not quick:
                self._reprep()
            return
        if key == "exposure" and not quick and self._dt_active():
            self.dt_timer.start()
        if key.startswith("mixer."):
            self.params["mono"] = False
            self.mono_chk.blockSignals(True)
            self.mono_chk.setChecked(False)
            self.mono_chk.blockSignals(False)
            self._update_mix_label()
        if key.startswith("ranges."):
            self._update_range_hint()
        if key.startswith("grade."):
            self._sync_wheels()
        self._mark_sections()
        self.request(not quick)

    def _flags_changed(self, *_):
        self.params["mono"] = self.mono_chk.isChecked()
        self.params["auto_levels"] = self.auto_chk.isChecked()
        self.params["auto_color"] = self.autocolor_chk.isChecked()
        self._update_mix_label()
        self.request(True)

    def _mark_sections(self):
        """Show which groups of settings aren't neutral."""
        d = C.default_params()
        for sec, keys in self.section_keys.items():
            sec.set_changed(any(self.params.get(k) != d.get(k) for k in keys))

    def _reset_keys(self, keys):
        d = C.default_params()
        self.params.update({k: copy.deepcopy(d[k]) for k in keys})
        self.sync_controls()
        if any(k in PREPARED for k in keys):
            self._update_dust_label()
            self._reprep()
        if self._decoded_otherwise():
            self._gamut_reload()
        if "exposure" in keys and self._dt_active():
            self.dt_timer.start()
        self.request(True)

    # ---- curves
    def _curve_channel(self, c):
        self.curve.set_channel(c)
        self._curve_marks()

    def _curve_marks(self):
        used = self.params.get("curves") or {}
        for c, b in self.curve_btns.items():
            b.setChecked(c == self.curve.channel)
            b.setText(CURVE_NAMES[c] + (" •" if c in used else ""))

    def _curve_changed(self, quick):
        self.params["curves"] = self.curve.value()
        self._curve_marks()
        self._mark_sections()
        self.request(not quick)

    # ---- colour grading
    def _show_zone(self, zone):
        for z, rows in self.zone_rows.items():
            self.wheels[z].set_current(z == zone)
            for r in rows:
                r.set_visible(z == zone)

    def _sync_wheels(self):
        for z, w in self.wheels.items():
            w.set_value(*self.params["grade"][z])

    def _wheel_moved(self, zone, hue, strength, quick):
        self.params["grade"][zone][:2] = [round(float(hue), 1), round(float(strength), 1)]
        for r, v in zip(self.zone_rows[zone], self.params["grade"][zone]):
            r.set_value(v)
        self._mark_sections()
        self.request(not quick)

    # ---- single colours
    def _points(self):
        return self.params.setdefault("points", [])

    def _fill_points(self, select=None):
        pts, at = self._points(), self.point_box.currentIndex() if select is None else select
        self.point_box.clear()
        for i, p in enumerate(pts):
            self.point_box.addItem(Swatch(p.get("color", (128, 128, 128))), f"Colour {i + 1}")
        if not pts:
            self.point_box.addItem("No colour picked yet")
        self.point_box.setCurrentIndex(min(max(0, at), max(0, len(pts) - 1)))
        self._show_point()

    def _show_point(self):
        pts, i = self._points(), self.point_box.currentIndex()
        p = pts[i] if 0 <= i < len(pts) else None
        self.point_box.setEnabled(p is not None)
        self.point_del.setEnabled(p is not None)
        for key, row in self.point_rows.items():
            row.box.setEnabled(p is not None)
            row.set_value(float((p or {}).get(key, row.default)))

    def _point_moved(self, key, v, quick):
        pts, i = self._points(), self.point_box.currentIndex()
        if 0 <= i < len(pts):
            pts[i][key] = float(v)
            self._mark_sections()
            self.request(not quick)

    def remove_point(self, *_):
        pts, i = self._points(), self.point_box.currentIndex()
        if 0 <= i < len(pts):
            del pts[i]
            self._fill_points(i)
            self._mark_sections()
            self.request(True)

    def toggle_point_pick(self, *_):
        if self.src is None:
            return
        was = self._pick_point
        if self.canvas.picking:
            self._end_pick()
        if was:
            return
        if len(self._points()) >= MOST_POINTS:
            self.status.emit(f"Up to {MOST_POINTS} colours: remove one first.")
            return
        self._pick_point = True
        self.canvas.start_pick()
        self.canvas.setFocus()
        self.point_btn.setText("Click the photo...")

    def _picked_point(self, ix, iy):
        """Add the colour at this place, as it is when the recipe gets to the single colours."""
        an, (h, w) = self.analysis, self.src.shape[:2]
        if an is None:
            return
        p = copy.deepcopy(self._eff_params(self.params))
        p.update(points=[dict(color=[0, 0, 0], hue=1.0)], look_amount=100)
        steps = C.build_steps(p, self.action_steps, self.headroom)
        at = next(i for i, s in enumerate(steps) if s.get("op") == "points")
        # around the click at the photo's own size, or at the size on screen if that's smaller
        n = max(1, int(round(1 / max(self.canvas.zoom, 0.02))))
        m = min(400, C.step_margin(steps[:at], w, 1 / n)) + 6
        x, y = int(ix) // n, int(iy) // n                 # in blocks of n x n pixels
        x0, y0 = max(0, x - m), max(0, y - m)
        part = self.src[y0 * n:(y + m + 1) * n, x0 * n:(x + m + 1) * n]
        part = cv2.resize(part, (max(1, part.shape[1] // n), max(1, part.shape[0] // n)), interpolation=cv2.INTER_AREA)
        ctx = self._ctx(steps)
        ctx.update(self._mask_ctx() or {})
        ctx.update(scale=1 / n, full_width=w, full_height=h, origin=(x0, y0))
        got = C.run_steps(C.to_float(part), steps[:at], ctx)
        spot = got[max(0, y - y0 - 2):y - y0 + 3, max(0, x - x0 - 2):x - x0 + 3].reshape(-1, 3)
        color = [round(float(v) * 255, 1) for v in np.clip(np.median(spot, 0), 0, 1)]
        self._points().append({"color": color, "range": 50.0, "hue": 0.0, "sat": 0.0, "light": 0.0})
        self._fill_points(len(self._points()) - 1)
        self._mark_sections()
        self.status.emit("Colour picked: change it with Hue, Saturation and Lightness.")
        self.request(True)

    # ---- skin that the look leaves alone
    def toggle_skin_pick(self, *_):
        if self.src is None:
            return
        was = self._pick_skin
        if self.canvas.picking:
            self._end_pick()
        if was:
            return
        self._pick_skin = True
        self.canvas.start_pick()
        self.canvas.setFocus()
        self.skin_btn.setText("Click the photo...")
        self.status.emit("Click an evenly lit part of the skin, such as a cheek or forehead.")

    def _picked_skin(self, ix, iy):
        import ir_grade as G
        h, w = self.src.shape[:2]
        n = max(3, int(round(4 / max(self.canvas.zoom, 0.02))))
        x, y = int(ix), int(iy)
        part = self.src[max(0, y - n):y + n + 1, max(0, x - n):x + n + 1]
        if not part.size:
            return
        med = np.median(C.to_float(part).reshape(-1, 3), 0).astype(np.float32).reshape(1, 1, 3)
        pick = [round(float(v[0, 0]), 4) for v in G._ratios(med)]
        pick[2] = round(pick[2] + float(np.log2(self.headroom)), 4)
        self.params["skin"] = G.skin_picks(self.params.get("skin"))[-(G.MAX_SKIN - 1):] + [pick]
        n = len(self.params["skin"])
        self._show_skin()
        self._mark_sections()
        self.status.emit(("Skin picked. " if n == 1 else f"{n} places picked. ") +
                         "Add skin: a place in other light that still has the look's colour. "
                         "Lower Skin range if other things lose their colour too.")
        self.request(True)

    def remove_skin(self, *_):
        if self.params.get("skin"):
            self.params["skin"], self.params["skin_area"] = None, []
            self._show_skin()
            self._mark_sections()
            self.request(True)

    def _show_skin(self):
        on = bool(self.params.get("skin"))
        if not self._pick_skin:
            self.skin_btn.setText("Add skin" if on else "Pick skin")
        self.skin_del.setEnabled(on)
        for r in self.skin_rows:
            r.box.setEnabled(on)
        paint = on and not self.is_video()
        self.skin_paint_btn.setEnabled(paint)
        self.skin_erase_chk.setEnabled(paint)
        self.skin_brush_row.box.setEnabled(paint)
        self.skin_clear_btn.setEnabled(bool(self.params.get("skin_area")))
        self.skin_show_chk.setEnabled(on)
        if not paint:
            self.toggle_skin_paint(False)

    # ---- where the skin is protected
    def toggle_skin_paint(self, on=None):
        on = self.skin_paint_btn.isChecked() if on is None else bool(on)
        on = on and self.base is not None and not self.is_video() and bool(self.params.get("skin"))
        if on:
            if self.canvas.picking:
                self._end_pick()
            self.canvas.set_tool(self.skin_tool)
            self.canvas.setFocus()
            self._tool_hint(SC.fill("Paint over skin to protect only that, or right-drag over clothes to leave them out. "
                                    "{paint.smaller} {paint.larger} size, {develop.undo} undo, Shift+drag pans, Esc ends."))
        elif self.canvas.tool is self.skin_tool:
            self.canvas.set_tool(None)
        self.skin_paint_btn.blockSignals(True)
        self.skin_paint_btn.setChecked(on)
        self.skin_paint_btn.blockSignals(False)

    def add_skin_stroke(self, view_pts, erase):
        """Protect skin where this stroke goes, or (erase) leave that out."""
        if self.base is None or not view_pts or not self.params.get("skin"):
            return
        st = self._stroke(view_pts, erase, self.skin_brush_row.value(), SKIN_BRUSH_SOFT)
        W, H_ = self.params["spots_ref"]
        if all(abs(x) > W / 2 + st["r"] or abs(y) > H_ / 2 + st["r"] for x, y in st["pts"]):
            return                                       # beside the photo
        self.params["skin_area"] = [*(self.params.get("skin_area") or []), st]
        self._show_skin()
        self._mark_sections()
        self.request(True)

    def clear_skin_area(self, *_):
        if self.params.get("skin_area"):
            self.params["skin_area"] = []
            self._show_skin()
            self._mark_sections()
            self.request(True)

    def _range_changed(self, name):
        for n, rows in self.range_rows.items():
            for r in rows:
                r.set_visible(n == name)
        self._update_range_hint()

    def _update_range_hint(self):
        used = [n for n, v in self.params["ranges"].items() if any(v.values())]
        self.range_hint.setText(("Changed ranges: " + ", ".join(used)) if used else
                                "Pick a colour range to shift only those hues (e.g. Cyans towards blue).")

    def _update_mix_label(self):
        m = [[float(x) for x in r] for r in self.params["mixer"]]
        name = next((t for t, mm in SWAPS if [[float(x) for x in r] for r in mm] == m), None)
        if self.params.get("mono"):
            txt = "Current mix: monochrome (see all mixer sliders)"
        elif name:
            txt = f"Current mix: {name}"
        else:
            rows = "  ".join(f"{o}=" + "/".join(f"{x:.0f}" for x in r) for o, r in zip("RGB", m))
            txt = f"Current mix (custom): {rows}"
        self.mix_lbl.setText(txt)
        for b, mm in self.swap_btns:
            b.setChecked(not self.params.get("mono") and [[float(x) for x in r] for r in mm] == m)

    def sync_controls(self):
        """Move every control to the current parameters (after a look or reset)."""
        C.follow_swap(self.params, self.action_steps)
        for key, row in self.sliders.items():
            try:
                row.set_value(float(_get(self.params, key)))
            except Exception:
                pass
        a = self.params.get("aspect") or "Original"
        self.aspect_box.setCurrentText(a if a in ASPECTS else "Original")
        inv = {v: k for k, v in TONE_CURVES.items()}
        self.tone_box.setCurrentText(inv.get(self.params.get("tone_curve", "clip"), "Clip (as before)"))
        for chk, k, d in ((self.lens_chk, "lens_on", False), (self.lens_dist_chk, "lens_dist", True),
                          (self.lens_tca_chk, "lens_tca", False), (self.lens_vig_chk, "lens_vig", True)):
            chk.blockSignals(True)
            chk.setChecked(bool(self.params.get(k, d)))
            chk.blockSignals(False)
        self._fill_lens_box()
        self._fill_flat_box()
        self._fill_adj_list()
        self._update_spot_label()
        self._update_crop_label()
        for chk, k in ((self.mono_chk, "mono"), (self.auto_chk, "auto_levels"), (self.autocolor_chk, "auto_color"),
                       (self.dust_chk, "auto_dust")):
            chk.blockSignals(True)
            chk.setChecked(bool(self.params.get(k)))
            chk.blockSignals(False)
        self.gamut_chk.blockSignals(True)
        self.gamut_chk.setChecked(self._soft_gamut())
        self.gamut_chk.blockSignals(False)
        self.sensor_chk.setChecked(bool(self.params.get("mono_raw")))
        self._show_noise_method()
        self._show_hdr()
        self._update_range_hint()
        self._update_mix_label()
        self.curve.set_curves(self.params.get("curves"))
        self._curve_marks()
        self._sync_wheels()
        self._fill_points()
        self._show_skin()
        self._mark_sections()

    def _follow_swap(self):
        """Temperature and Tint show the colours as seen after the swap that is on now."""
        if C.follow_swap(self.params, self.action_steps):
            for key in ("temp", "tint"):
                self.sliders[key].set_value(float(self.params[key]))

    def _show_changed_range(self):
        used = [n for n in C.RANGES if any(self.params["ranges"][n].values())]
        if used and self.range_box.currentText() not in used:
            self.range_box.setCurrentText(used[0])

    def set_mixer(self, m, name=""):
        core.alog(f"Develop: swap {name}")
        self.params["mixer"] = [[float(x) for x in r] for r in m]
        self.params["mono"] = False
        self.sync_controls()
        self.request(True)

    # ================================================================ looks
    def _user_dir(self):
        d = core.data_dir() / "color_looks"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _user_looks(self):
        out = []
        try:
            for p in sorted(self._user_dir().glob("*.json")):
                try:
                    out.append((C.load_look(p), p))
                except Exception as e:
                    core.alog(f"Bad look file {p}: {e}", "warning")
        except OSError:
            pass
        return out

    def _fill_presets(self, select=None):
        cur = select or self.preset_box.currentText()
        self.preset_box.blockSignals(True)
        self.preset_box.clear()
        fam = self.family
        ordered = sorted(C.BUILTIN_PRESETS, key=lambda p: 0 if p["name"].startswith("Original") else
                         (1 if fam and fam in (p.get("filters") or []) else 2)) if fam else C.BUILTIN_PRESETS
        for p in ordered:
            self.preset_box.addItem(p["name"])
            filters = p.get("filters")
            tip = p.get("about", "") + (f"\nFor: {', '.join(filters)}" if filters else "")
            self.preset_box.setItemData(self.preset_box.count() - 1, tip, Qt.ToolTipRole)
        for lk, _ in self._user_looks():
            self.preset_box.addItem(f"My look: {lk['name']}")
        if cur:
            self.preset_box.setCurrentText(cur)
        self.preset_box.blockSignals(False)
        shown, known = [], self._all_looks()
        for i in range(self.preset_box.count()):
            name = self.preset_box.itemText(i)
            look, path = known[name]
            built_in = next((p for p in ordered if p["name"] == name), {})
            group = "mine" if path is not None else "filter" if fam and (
                fam in (built_in.get("filters") or []) or name.startswith("Original")) else "more"
            shown.append({"name": name, "label": name.replace("My look: ", ""), "about": look.get("about", ""),
                          "group": group})
        self.looks.set_looks(shown)
        self._show_look()
        self._looks_key = None
        self.looks_timer.start()

    def _all_looks(self):
        """{name: (look, its file or None)}: the built-in looks and the user's own."""
        out = {p["name"]: ({"name": p["name"], "about": p.get("about", ""), "params": p.get("params", {}),
                            "steps": p.get("steps", [])}, None) for p in C.BUILTIN_PRESETS}
        for lk, path in self._user_looks():
            out.setdefault(f"My look: {lk['name']}", (lk, path))
        return out

    def _find_preset(self, name):
        for p in C.BUILTIN_PRESETS:                 # (no need to read the user's files for these)
            if p["name"] == name:
                return {"name": name, "about": p.get("about", ""), "params": p.get("params", {}),
                        "steps": p.get("steps", [])}, None
        return self._all_looks().get(name, (None, None))

    def _show_look(self):
        name = self.preset_box.currentText()
        self.looks.set_current(name)
        self.del_look_btn.setEnabled(name.startswith("My look: "))

    def _look_params(self, look, params):
        """(params, steps) of a photo with the settings `params` after this look is applied to it."""
        own = look.get("params") or {}
        keep = {k: copy.deepcopy(params[k]) for k in PER_PHOTO + CAMERA}
        keep.update({k: copy.deepcopy(params[k]) for k in LOOK_DETAIL if k not in own})
        steps = copy.deepcopy(look.get("steps") or [])
        steps = [dict(s, supported=s.get("supported", True), enabled=s.get("enabled", True)) for s in steps]
        out, steps, _lifted = C.lift_to_params(steps, look.get("params"))
        out.update(keep)
        return out, steps

    # ---- trying looks: the thumbnails, and the photo itself while the mouse is on one
    def _look_hovered(self, name):
        self._try_name = name
        if name:
            self.try_timer.start()
        else:
            self.try_timer.stop()
            self._try_look()

    def _try_look(self):
        """Show the photo with the look under the mouse (nothing is changed until it's clicked)."""
        name = self._try_name
        look = self._find_preset(name)[0] if name and name != self.preset_box.currentText() else None
        if look is None or self.src is None or self.loading or self.crop_mode:
            if self._trying is not None:
                self._trying, self.canvas.badge = None, ""
                self.request(True)
            return
        self._trying = (name, *self._look_params(look, self.params))
        self.canvas.badge = f"Preview: {name.replace('My look: ', '')}"
        self.request(True)

    def _render_looks(self):
        """A small picture of the photo in every look, made in the background."""
        if self.src is None or self.analysis is None or self.loading or self.provisional or self.tool != "look" \
                or not self.looks.isVisible():
            return
        base = C.default_params()
        base.update({k: copy.deepcopy(self.params[k]) for k in ("wb", "wb_axes", "temp", "tint", "exposure", "gamut", "tone_curve",
                                                                "tm_contrast", "tm_white_ev", "tm_preserve")})
        key = json.dumps([self.src_ver, base, self.dt_ev, [k["name"] for k in self.looks.looks]], default=str)
        if key == self._looks_key:
            return
        self._looks_key = key
        self._looks_token += 1
        token, an, hr, width = self._looks_token, self.analysis, self.headroom, self.src.shape[1]
        jobs, known = [], self._all_looks()
        for k in sorted(self.looks.looks, key=lambda k: ("filter", "mine", "more").index(k["group"])):
            if k["name"] in known:
                p, steps = self._look_params(known[k["name"]][0], base)
                jobs.append((k["name"], self._eff_params(p), steps))

        def work():
            h, w = an.shape[:2]
            f = min(1.0, LOOK_THUMB / max(w, h))
            small = cv2.resize(an, (max(1, round(w * f)), max(1, round(h * f))), interpolation=cv2.INTER_AREA)
            for name, p, steps in jobs:
                if token != self._looks_token or self.closing:
                    return
                try:
                    st = C.build_steps(p, steps, hr)
                    ctx = C.measure(st, small, width)
                    out = C.run_steps(small.copy(), st, dict(ctx, scale=small.shape[1] / max(width, 1),
                                                             full_width=width, origin=(0, 0))) if st else small
                    self.bridge.message.emit("look_thumb", (token, name, np_to_qimage(
                        (np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8))))
                except Exception as e:
                    core.alog(f"Develop: no thumbnail for the look '{name}': {e}", "warning")
        threading.Thread(target=work, daemon=True, name="look-thumbs").start()

    def _filter_picked(self, _i=0):
        """Tag the photo with another filter: its looks come first, and a RAW photo that hasn't
        been edited yet is developed with that filter's white balance."""
        path = self._cur_path()
        tag = self.filter_box.currentData() or ""
        if not path or tag == getattr(self, "_tag", ""):
            return
        self._commit_edit()
        fresh = not self._undo and not DS.exists(path)
        LB.tags().set([path], tag)
        photo_hub().looksChanged.emit([path])
        self._show_tag(tag)
        lib = getattr(self.main, "library", None)
        if lib is not None:
            lib.tag_changed(path, tag)
        core.alog(f"Develop: {Path(path).name} tagged {tag or 'untagged'}")
        wb = LB.wb_for(path, tag)
        self._update_light_label(self.src_info)
        if wb and wb != self.rawwb_box.currentText() and wb in core.RAW_WB_CHOICES and H.is_raw(Path(path)):
            if fresh:
                choose_wb(self.rawwb_box, wb)
                self._raw_wb_changed()
            else:
                self.status.emit(f"Tagged. Its usual RAW white balance is '{wb}' (Adjust > White balance).")

    def _show_tag(self, tag):
        """The filter card and the order of the looks for a filter tag."""
        self._tag = tag
        self.filter_box.setCurrentIndex(max(0, self.filter_box.findData(tag or "")))
        card = LB.filter_card(tag)
        self.filter_lbl.setText(card)
        self.filter_lbl.setVisible(bool(card))
        self._show_own_wb()
        fam = LB.FILTERS.get(tag, (None, None, None))[2]
        if fam != self.family:
            self.family = fam
            self._fill_presets()

    def apply_preset(self, name):
        look, _ = self._find_preset(name)
        if look is None:
            return
        core.alog(f"Develop: look '{name}'")
        self.try_timer.stop()
        self._trying, self._try_name, self.canvas.badge = None, "", ""
        self.preset_box.setCurrentText(name)
        self.params, steps = self._look_params(look, self.params)
        self.action_steps = steps
        self.action_label = look.get("name", "") if steps else ""
        if not steps:
            self.atn_box.setCurrentIndex(-1)
        self._show_steps()
        self.about_lbl.setText(look.get("about", ""))
        self.sync_controls()
        self._show_changed_range()
        if any(s.get("op") == "ndvi" for s in steps) and self._soft_gamut():
            self.params["gamut"] = "clip"           # NDVI is measured from the plain colours
            self.sync_controls()
            self._gamut_reload()
        if any(s.get("op") == "ndvi" for s in steps) and self.params.get("mono_raw"):
            self.params["mono_raw"] = False
            self.sync_controls()
            self._gamut_reload()
        elif self.src_info.get("mono") and steps:
            self.status.emit("The photo stays black and white: 'Black and white from the sensor' is on "
                             "(Adjust > Channel swap / mixer).")
        self.request(True)

    def reset_look(self):
        """No look (e.g. for a photo coming back from GIMP that already has one)."""
        self._reset_look_params()
        self.request(True)

    def _reset_look_params(self):
        name = C.BUILTIN_PRESETS[0]["name"]
        self.preset_box.setCurrentText(name)
        self.params = dict(C.default_params(), gamut=self.params["gamut"], mono_raw=self.params["mono_raw"],
                           nr_method=self.params["nr_method"])
        self.action_steps, self.action_label = [], ""
        self.about_lbl.setText("")
        self.sync_controls()
        self._show_steps()
        self._show_changed_range()

    def save_look(self):
        name, ok = QtWidgets.QInputDialog.getText(self, "Save look", "Name for this look:")
        if not ok or not name.strip():
            return
        name = name.strip()
        safe = "".join(ch if ch.isalnum() or ch in " -_()" else "_" for ch in name).strip() or "look"
        path = self._user_dir() / f"{safe}.json"
        if path.exists() and QtWidgets.QMessageBox.question(self, "Save look", f"Replace the look '{name}'?") \
                != QtWidgets.QMessageBox.Yes:
            return
        # a look has no spots, crop or masks, and no camera / lens settings
        look = {k: v for k, v in self.params.items() if k not in RETOUCH + CAMERA}
        C.save_look(path, name, look, self.action_steps, about=f"Saved {time.strftime('%Y-%m-%d')}")
        self._fill_presets(select=f"My look: {name}")
        self.status.emit(f"Saved the look '{name}'.")

    def delete_look(self):
        look, path = self._find_preset(self.preset_box.currentText())
        if path is None:
            QtWidgets.QMessageBox.information(self, "Delete look",
                                              "Built-in looks can't be deleted - pick one of your saved looks.")
            return
        if QtWidgets.QMessageBox.question(self, "Delete look", f"Delete your look '{look['name']}'?") \
                == QtWidgets.QMessageBox.Yes:
            try:
                path.unlink()
            except OSError as e:
                QtWidgets.QMessageBox.critical(self, "Delete look", str(e))
            self._fill_presets(select=C.BUILTIN_PRESETS[0]["name"])

    def reset_all(self):
        """Sliders back to neutral. A loaded action set stays; its steps are switched off."""
        core.alog("Develop: reset all")
        self._commit_edit()
        self._next_what = "Reset photo"
        keep = {k: copy.deepcopy(self.params[k]) for k in RETOUCH + ("auto_dust", "gamut")}
        self.params = C.default_params()
        self.params.update(keep)                  # spots and crop have their own Clear / Reset buttons
        for st in self.action_steps:
            if st.get("supported", True):
                st["enabled"] = False
        self._show_steps()
        self.preset_box.setCurrentIndex(0)
        self.about_lbl.setText("")
        self.sync_controls()
        if self._decoded_otherwise():
            self._gamut_reload()
        else:
            self._reprep()                        # without the lens correction, flat field and hotspot
        self.request(True)

    # ================================================================ actions
    def load_atn_dialog(self):
        start = core.HERE / "Actions"
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Photoshop action file",
                                                     str(start if start.is_dir() else core.HERE),
                                                     "Photoshop actions (*.atn *.zip);;All files (*)")
        if f:
            self.load_atn(f)

    def load_atn(self, path, quiet=False):
        try:
            set_name, actions = C.load_atn(path)
        except Exception as e:
            core.alog(f"Could not read {path}: {e}", "warning")
            if not quiet:
                QtWidgets.QMessageBox.critical(self, "Photoshop action", f"Couldn't read this action file:\n{e}")
            return
        core.alog(f"Loaded actions '{set_name}' ({len(actions)}) from {path}")
        self.atn_actions, self.atn_path = actions, str(path)
        self.atn_box.blockSignals(True)
        self.atn_box.clear()
        self.atn_box.addItems([n for n, _ in actions])
        self.atn_box.setEnabled(bool(actions))
        self.atn_box.setCurrentIndex(-1)
        self.atn_box.blockSignals(False)
        if actions and not quiet:
            self.atn_box.setCurrentIndex(0)
            self.choose_action(actions[0][0])
        self._save_state()
        self._show_steps()
        self.status.emit(f"Loaded '{set_name}': {len(actions)} action(s). Pick one from the list.")

    def choose_action(self, name):
        for n, steps in self.atn_actions:
            if n == name:
                self.action_steps = copy.deepcopy(steps)
                self.action_label = name
                break
        keep = {k: copy.deepcopy(self.params[k]) for k in PER_PHOTO}
        total = len(self.action_steps)
        self.params, self.action_steps, lifted = C.lift_to_params(self.action_steps, None)
        self.params.update(keep)
        self.sync_controls()
        self._show_changed_range()
        self.preset_box.setCurrentIndex(-1)
        self.about_lbl.setText(f"Photoshop action: {name}." +
                               (f" {lifted} step(s) are now on the sliders below." if lifted else
                                " Sliders below adjust on top of it."))
        self._show_steps()
        ok = sum(1 for s in self.action_steps if s.get("supported")) + lifted
        skipped = [s for s in self.action_steps if not s.get("supported") and not s.get("harmless")]
        self.status.emit(f"Action '{name}': {ok} of {total} step(s) applied" +
                         (f", {len(skipped)} can't be reproduced (see the list)." if skipped else "."))
        self._save_state()
        self.request(True)

    def clear_action(self):
        self.action_steps, self.action_label = [], ""
        self.atn_box.setCurrentIndex(-1)
        self._show_steps()
        self.request(True)

    def _show_steps(self):
        lw = self.steps_list
        lw.blockSignals(True)
        lw.clear()
        for i, s in enumerate(self.action_steps):
            it = QtWidgets.QListWidgetItem(C.describe_step(s))
            if s.get("supported", True):
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if s.get("enabled", True) else Qt.Unchecked)
            else:
                it.setFlags(it.flags() & ~Qt.ItemIsEnabled)
                it.setText("– " + it.text())
            it.setData(Qt.UserRole, i)
            lw.addItem(it)
        if not self.action_steps:
            msg = "Pick an action from the list above" if self.atn_actions else "No action loaded"
            if self.action_label:
                msg = "All of this look's steps are on the sliders"
            it = QtWidgets.QListWidgetItem(msg)
            it.setFlags(Qt.NoItemFlags)
            lw.addItem(it)
        lw.blockSignals(False)

    def _step_toggled(self, item):
        i = item.data(Qt.UserRole)
        if i is None or i >= len(self.action_steps):
            return
        self.action_steps[i]["enabled"] = item.checkState() == Qt.Checked
        self.request(True)

    def _state_path(self):
        return self._user_dir().parent / "color_state.json"

    def _save_state(self):
        try:
            self._state_path().write_text(json.dumps({"atn": self.atn_path}), encoding="utf-8")
        except Exception:
            pass

    def restore_state(self):
        try:
            d = json.loads(self._state_path().read_text(encoding="utf-8"))
        except Exception:
            return
        f = d.get("atn")
        if f and Path(f).exists():
            self.load_atn(f, quiet=True)
