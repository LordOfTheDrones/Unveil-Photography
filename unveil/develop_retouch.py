"""Taking things off the photo in the Develop tab: spots, filled areas and sensor dust."""
from __future__ import annotations

import copy
import math
import threading
from pathlib import Path

from PySide6 import QtWidgets

import ir_faces as FA
import ir_redeye as RE

from . import core
from . import shortcuts as SC
from . import dustmap as DM
from .core import R
from .develop_common import NO_SOURCE, SPOT_KINDS


class RetouchPart:
    """Part of DevelopTab (develop_tab.py), which holds the state these methods work on."""

    # ================================================================ spots
    def _lc(self):
        """The photo spots, masks and the auto tools work on: lens-corrected if lens correction is on."""
        lc = self.base_lc
        return lc if lc is not None and self.base is not None and lc.shape == self.base.shape else self.base

    def _base_wh(self):
        h, w = self.base.shape[:2]
        return w, h

    def _to_base(self, ix, iy):
        if self.geom is None:
            return float(ix), float(iy)
        p = R.map_points(self.geom[0], [(ix, iy)], inverse=True)[0]
        return float(p[0]), float(p[1])

    def _from_base(self, pts):
        if self.geom is None or not len(pts):
            return [(float(x), float(y)) for x, y in pts]
        return [(float(x), float(y)) for x, y in R.map_points(self.geom[0], pts)]

    def _set_geom(self):
        """The base -> preview transform for the photo now on screen."""
        self.geom = None
        if self.base is None or self.is_video():
            return
        W, H_ = self._base_wh()
        p = self.params
        if R.place(0, 0, p.get("spots_ref") or (W, H_), W, H_) is None:
            return
        crop = [0, 0, 1, 1] if self.crop_mode else p.get("crop")
        ang = float(p.get("angle", 0) or 0)
        if not R.is_identity(W, H_, ang, crop, self._persp()):
            self.geom = R.geometry(W, H_, ang, crop, self._persp())

    def spot_view(self):
        """[(x, y, r, source x, source y, kind)] on the preview, one per spot (same order)."""
        if self.base is None:
            return []
        W, H_ = self._base_wh()
        ref = self.params.get("spots_ref") or (W, H_)
        out = []
        for sp in self.params.get("spots") or []:
            q = R.place(sp.get("x", 0), sp.get("y", 0), ref, W, H_)
            if q is None:
                out.append((-1e9, -1e9, 0, None, None, "heal"))
                continue
            kind = sp.get("kind", "heal")
            pts = [(q[0], q[1])]
            if kind not in NO_SOURCE + ("fill",) and "sx" in sp:
                qs = R.place(sp["sx"], sp["sy"], ref, W, H_)
                pts.append((qs[0], qs[1]))
            mp = self._from_base(pts)
            sx, sy = mp[1] if len(mp) > 1 else (None, None)
            out.append((mp[0][0], mp[0][1], float(sp.get("r", 10)) * q[2], sx, sy, kind))
        return out

    def dust_view(self):
        if not self.dust_spots:
            return []
        pts = self._from_base([(d[0], d[1]) for d in self.dust_spots])
        return [(x, y, d[2]) for (x, y), d in zip(pts, self.dust_spots)]

    def show_dust_spots(self):
        return self.dustshow_chk.isChecked()

    def spot_radius_px(self):
        return float(self.size_row.value())

    def _ref_scale(self):
        """(ref size, pixels of this photo per stored pixel); starts this photo's spot list if needed."""
        W, H_ = self._base_wh()
        p = self.params
        ref = p.get("spots_ref")
        q = R.place(0, 0, ref, W, H_) if ref else None
        if q is None:
            if p.get("spots") or p.get("skin_area"):
                core.alog("Develop: spots or a skin area made on a photo of another shape were dropped")
            p["spots"], p["skin_area"], p["spots_ref"] = [], [], [W, H_]
            return p["spots_ref"], 1.0
        return ref, q[2]

    def add_spot(self, ix, iy):
        if self.base is None:
            return
        bx, by = self._to_base(ix, iy)
        W, H_ = self._base_wh()
        if not (0 <= bx < W and 0 <= by < H_):
            return
        _, k = self._ref_scale()
        r = self.spot_radius_px()
        kind = SPOT_KINDS.get(self.kind_box.currentText(), "heal")
        if kind == "eye":
            got = RE.find_pupil(self._lc(), bx, by, r)
            if got:
                bx, by, r = got
            self.status.emit("Red eye fixed." if got else SC.fill(
                "No clear edge to that pupil, so the circle's size was used. Drag it, or {paint.smaller} {paint.larger} "
                "to fit it; right-click takes it back."))
        sp = {"x": round((bx - W / 2) / k, 2), "y": round((by - H_ / 2) / k, 2), "r": round(r / k, 2), "kind": kind}
        if kind not in NO_SOURCE:
            self._find_source(sp, bx, by, r, k)
        self.params.setdefault("spots", []).append(sp)
        self.selected_spot = len(self.params["spots"]) - 1
        self._spot_history.append(("add", None))
        core.alog(f"Develop: {kind} spot at {bx:.0f},{by:.0f} r {r:.0f}")
        self._spots_changed()

    def _find_source(self, sp, bx, by, r, k):
        W, H_ = self._base_wh()
        avoid = [(v[0], v[1], v[2]) for v in self._spots_base() if v is not None]
        sx, sy = R.find_source(self._lc(), bx, by, r, avoid)
        sp["sx"], sp["sy"] = round((sx - W / 2) / k, 2), round((sy - H_ / 2) / k, 2)

    def _spots_base(self):
        W, H_ = self._base_wh()
        ref = self.params.get("spots_ref") or (W, H_)
        out = []
        for sp in self.params.get("spots") or []:
            q = R.place(sp.get("x", 0), sp.get("y", 0), ref, W, H_)
            out.append(None if q is None else (q[0], q[1], float(sp.get("r", 10)) * q[2]))
        return out

    def select_spot(self, i):
        self.selected_spot = i
        sp = (self.params.get("spots") or [])[i]
        inv = {v: k for k, v in SPOT_KINDS.items()}
        self.kind_box.setCurrentText(inv.get(sp.get("kind", "heal"), "Heal"))
        self._sync_spot_buttons()
        _, k = self._ref_scale()
        self.size_row.set_value(float(sp.get("r", 10)) * k)
        self.canvas.update()

    def move_spot(self, i, which, x, y):
        spots = self.params.get("spots") or []
        if not (0 <= i < len(spots)):
            return
        bx, by = self._to_base(x, y)
        W, H_ = self._base_wh()
        _, k = self._ref_scale()
        keys = ("x", "y") if which == "spot" else ("sx", "sy")
        self._spot_history.append(("edit", (i, copy.deepcopy(spots[i]))))
        spots[i][keys[0]] = round((bx - W / 2) / k, 2)
        spots[i][keys[1]] = round((by - H_ / 2) / k, 2)
        self._spots_changed()

    def delete_spot(self, i, *_):
        spots = self.params.get("spots") or []
        if 0 <= i < len(spots):
            self._spot_history.append(("delete", (i, spots.pop(i))))
            self.selected_spot = None
            self._spots_changed()

    def undo_spot(self, *_):
        spots = self.params.setdefault("spots", [])
        if not self._spot_history:
            if spots:
                spots.pop()
                self.selected_spot = None
                self._spots_changed()
            return
        what, data = self._spot_history.pop()
        if what == "add" and spots:
            spots.pop()
        elif what == "add_many":
            del spots[-data:]
        elif what == "delete":
            spots.insert(min(data[0], len(spots)), data[1])
        elif what == "edit" and data[0] < len(spots):
            spots[data[0]] = data[1]
        elif what == "clear":
            spots[:] = data
        self.selected_spot = None
        self._spots_changed()

    def clear_spots(self, *_):
        spots = self.params.get("spots") or []
        if not spots:
            return
        self._spot_history.append(("clear", copy.deepcopy(spots)))
        self.params["spots"] = []
        self.selected_spot = None
        self._spots_changed()
        self.status.emit("Spots cleared (Undo last brings them back).")

    def change_spot_size(self, f):
        spots = self.params.get("spots") or []
        if self.selected_spot is not None and self.selected_spot < len(spots):
            sp = spots[self.selected_spot]
            if sp.get("kind") == "fill":
                return
            self._spot_history.append(("edit", (self.selected_spot, copy.deepcopy(sp))))
            sp["r"] = round(max(1.0, float(sp.get("r", 10)) * f), 2)
            _, k = self._ref_scale()
            self.size_row.set_value(sp["r"] * k)
            self._spots_changed()
        else:
            self.size_row.set_value(min(300.0, max(2.0, self.spot_radius_px() * f)))
            core.save_state({"spot_size": self.spot_radius_px()})

    def _size_done(self, v):
        core.save_state({"spot_size": float(v)})
        spots = self.params.get("spots") or []
        if self.selected_spot is not None and self.selected_spot < len(spots) and self.base is not None:
            _, k = self._ref_scale()
            sp = spots[self.selected_spot]
            if sp.get("kind") == "fill":
                return
            self._spot_history.append(("edit", (self.selected_spot, copy.deepcopy(sp))))
            sp["r"] = round(float(v) / k, 2)
            self._spots_changed()
        self.canvas.update()

    def _spot_kind_changed(self, *_):
        self._sync_spot_buttons()
        if self.canvas.tool is self.spot_tool:
            self._spot_hint()
        spots = self.params.get("spots") or []
        if self.selected_spot is None or self.selected_spot >= len(spots) or self.base is None:
            return
        sp = spots[self.selected_spot]
        kind = SPOT_KINDS.get(self.kind_box.currentText(), "heal")
        if kind == sp.get("kind") or sp.get("kind") == "fill":
            return
        self._spot_history.append(("edit", (self.selected_spot, copy.deepcopy(sp))))
        sp["kind"] = kind
        if kind not in NO_SOURCE and "sx" not in sp:
            ref, k = self._ref_scale()
            W, H_ = self._base_wh()
            self._find_source(sp, W / 2 + sp["x"] * k, H_ / 2 + sp["y"] * k, float(sp["r"]) * k, k)
        self._spots_changed()

    def _spots_changed(self):
        self._update_spot_label()
        self.canvas.update()
        self._reprep()
        self._commit_edit()

    def _update_spot_label(self):
        spots = self.params.get("spots") or []
        if not spots:
            self.spots_lbl.setText("No spots removed. Click 'Remove spots', then click each spot on the photo.")
            return
        kinds = {}
        for sp in spots:
            kinds[sp.get("kind", "heal")] = kinds.get(sp.get("kind", "heal"), 0) + 1
        eyes = kinds.pop("eye", 0)
        eyes = f"{eyes} red eye{'s' if eyes != 1 else ''} fixed" if eyes else ""
        if not kinds:
            self.spots_lbl.setText(eyes + ".")
            return
        n = len(spots) if not eyes else sum(kinds.values())
        inv = dict({v: k.lower() for k, v in SPOT_KINDS.items()}, fill="filled")
        self.spots_lbl.setText(f"{n} spot{'s' if n != 1 else ''} removed (" +
                               ", ".join(f"{n} {inv.get(k, k)}" for k, n in kinds.items()) + ")" +
                               (f", {eyes}." if eyes else "."))

    def toggle_spot_tool(self, on=None):
        """on: None when the Remove spots button was clicked."""
        if on is None:
            on = self.spot_btn.isChecked()
            if on and self._eye_kind():
                self._new_kind("Heal")
        if on and (self.base is None or self.is_video()):
            on = False
        if on:
            if self.crop_mode:
                self._leave_crop_mode()
            self._brush_btn_off()
            self.toggle_fill_tool(False)
            self.canvas.set_tool(self.spot_tool)
            self.canvas.setFocus()
            self._spot_hint()
        elif self.canvas.tool is self.spot_tool:
            self.canvas.set_tool(None)
            self.selected_spot = None
        else:
            self.toggle_fill_tool(False)
        self._sync_spot_buttons()

    def toggle_eye_tool(self, *_):
        """The Fix red eyes button: the spot tool, set to red eyes."""
        on = self.eye_btn.isChecked()
        if on:
            self._new_kind("Red eye")
        self.toggle_spot_tool(on)

    def _eye_kind(self):
        return SPOT_KINDS.get(self.kind_box.currentText()) == "eye"

    def _new_kind(self, text):
        """The type of the next spots; the selected spot keeps its own."""
        self.selected_spot = None
        self.kind_box.setCurrentText(text)

    def _sync_spot_buttons(self):
        """Remove spots or Fix red eyes looks pressed, by the type chosen, while the spot tool is on."""
        on = self.canvas.tool is self.spot_tool
        for b, v in ((self.spot_btn, on and not self._eye_kind()), (self.eye_btn, on and self._eye_kind())):
            b.blockSignals(True)
            b.setChecked(v)
            b.blockSignals(False)

    def _spot_hint(self):
        self._tool_hint(SC.fill("Click each red or glowing pupil. Shift+drag pans, {paint.smaller} {paint.larger} size, "
                                 "right-click takes one back, Esc ends." if self._eye_kind() else
                                 "Click each spot to remove it. Shift+drag pans, {paint.smaller} {paint.larger} size, "
                                 "right-click removes, Esc ends."))

    # ---- blemishes
    def find_blemishes(self, *_):
        """Look for faces and heal the small dark spots on their skin, in the background."""
        if self.base is None or self.loading or self.provisional or self.is_video():
            self.status.emit("Open a photo first (and wait until it's loaded).")
            return
        img, base, token = self._lc(), self.base, object()
        self._blem_token = token
        self.blem_btn.setEnabled(False)
        self.status.emit("Looking for faces...")

        def work():
            got = None
            try:
                faces = FA.find(img)
                got = []
                for f in faces:
                    marks = FA.blemishes(img, f)
                    keep_off = [m for g in faces for m in FA.avoid(g)] + marks
                    got.append((float(f[2]), [(*m, *R.find_source(img, *m, [k for k in keep_off if k is not m])) for m in marks]))
            except Exception as e:
                core.alog(f"Develop: finding blemishes failed: {e}", "error", exc=True)
            self.bridge.message.emit("blemishes", (token, base, got))
        threading.Thread(target=work, daemon=True, name="develop-blemishes").start()

    def _blemishes_done(self, token, base, got):
        if token is not getattr(self, "_blem_token", None):
            return
        self.blem_btn.setEnabled(True)
        if self.loading or base is not self.base:
            return                                       # another photo is open or on its way
        if got is None:
            self.status.emit("Looking for blemishes failed. The log says why.")
            return
        faces = f"{len(got)} face{'s' if len(got) != 1 else ''}"
        if not got:
            self.status.emit("No face found. Click spots on the photo to remove them yourself.")
            return
        have = [q for q in self._spots_base() if q is not None]
        _, k = self._ref_scale()
        W, H_ = self._base_wh()
        new = [{"x": round((x - W / 2) / k, 2), "y": round((y - H_ / 2) / k, 2), "r": round(r / k, 2), "kind": "heal",
                "sx": round((sx - W / 2) / k, 2), "sy": round((sy - H_ / 2) / k, 2)}
               for _w, marks in got for x, y, r, sx, sy in marks
               if not any(math.hypot(x - a, y - b) < max(r, c) for a, b, c in have)]
        core.alog(f"Develop: {len(new)} blemishes on {faces}")
        if not new:
            small = all(w < FA.SPOT_FACE for w, _m in got)
            self.status.emit(f"Found {faces}, too small to see blemishes on." if small else
                             f"Found {faces}, but no {'more ' if have else ''}blemishes.")
            return
        self.params.setdefault("spots", []).extend(new)
        self._spot_history.append(("add_many", len(new)))
        if self.tool == "retouch":
            if self._eye_kind():
                self._new_kind("Heal")
            self.toggle_spot_tool(True)                  # shows the circles, and a right-click takes one back
        self.selected_spot = None
        self._spots_changed()
        n = len(new)
        self.status.emit(f"Healed {n} spot{'s' if n != 1 else ''} on {faces}. Right-click a circle to keep that spot, "
                         "or Undo last spot to keep them all.")

    # ---- fill an area
    def toggle_fill_tool(self, on=None):
        on = self.fill_btn.isChecked() if on is None else bool(on)
        if on and (self.base is None or self.is_video()):
            on = False
        if on:
            if self.crop_mode:
                self._leave_crop_mode()
            self._brush_btn_off()
            self.toggle_spot_tool(False)
            self.canvas.set_tool(self.fill_tool)
            self.canvas.setFocus()
            self._tool_hint(SC.fill("Paint over what should go, then let go. {paint.smaller} {paint.larger} size, right-click "
                                     "a circle takes it back, Shift+drag pans, Esc ends."))
        elif self.canvas.tool is self.fill_tool:
            self.canvas.set_tool(None)
        self.fill_btn.blockSignals(True)
        self.fill_btn.setChecked(on)
        self.fill_btn.blockSignals(False)

    def fill_view(self):
        """[(number among the spots, x, y, r)] of the filled areas, on the preview."""
        kinds = [sp.get("kind") for sp in self.params.get("spots") or []]
        return [(i, x, y, r) for i, (x, y, r, *_rest) in enumerate(self.spot_view()) if kinds[i] == "fill"]

    def add_fill(self, view_pts):
        """Fill what this stroke covers; a stroke touching a filled area adds to it."""
        if self.base is None or not view_pts:
            return
        _, k = self._ref_scale()
        W, H_ = self._base_wh()
        r = float(self.fill_size_row.value()) / 100.0 * W / max(k, 1e-9)
        pts = []
        for i, q in enumerate(view_pts):
            q = self._store_pt(*q)
            if not pts or i == len(view_pts) - 1 or math.hypot(q[0] - pts[-1][0], q[1] - pts[-1][1]) >= r * 0.2:
                pts.append(q)
        if all(abs(x) > W / 2 / k + r or abs(y) > H_ / 2 / k + r for x, y in pts):
            self.fill_tool.busy = None
            return                                       # beside the photo
        spots = self.params.setdefault("spots", [])
        at = next((i for i in range(len(spots) - 1, -1, -1) if spots[i].get("kind") == "fill" and any(
            math.hypot(spots[i]["x"] + a - x, spots[i]["y"] + b - y) < r + float(st["r"])
            for st in spots[i]["strokes"] for a, b in st["pts"] for x, y in pts)), None)
        if at is None:
            x, y = pts[len(pts) // 2]
            spots.append({"kind": "fill", "x": x, "y": y, "r": round(r, 2), "strokes": []})
            at = len(spots) - 1
            self._spot_history.append(("add", None))
        else:
            self._spot_history.append(("edit", (at, copy.deepcopy(spots[at]))))
        sp = spots[at]
        sp["strokes"].append({"pts": [[round(x - sp["x"], 1), round(y - sp["y"], 1)] for x, y in pts], "r": round(r, 2)})
        self.selected_spot = None
        core.alog(f"Develop: fill, {len(sp['strokes'])} strokes, r {r:.0f}")
        self.status.emit("Filling the area...")
        self._spots_changed()

    def fill_again(self, *_):
        spots = self.params.get("spots") or []
        at = next((i for i in range(len(spots) - 1, -1, -1) if spots[i].get("kind") == "fill"), None)
        if at is None:
            self.status.emit("Paint over something first.")
            return
        self._spot_history.append(("edit", (at, copy.deepcopy(spots[at]))))
        spots[at]["try"] = int(spots[at].get("try", 0)) + 1
        self.status.emit("Filling the area another way...")
        self._spots_changed()

    # ================================================================ dust
    def _auto_dust_toggled(self, on):
        self.params["auto_dust"] = bool(on)
        if on and not self.dust_spots and self.base is not None:
            self.status.emit("There's no dust map for this camera and photo size yet - use Make dust map.")
        self._update_dust_label()
        self._reprep()

    def _show_dust_toggled(self, on):
        if on and self.canvas.tool is None and self.base is not None and not self.crop_mode:
            self.toggle_spot_tool(True)
        self.canvas.update()

    def _update_dust_label(self):
        if self.base is None or self.is_video():
            self.dustmap_lbl.setText("")
            return
        path = self.src_info.get("path")
        W, H_ = self._base_wh()
        try:
            m = DM.find_map(W, H_, DM.orientation(path), DM.camera_model(path)) if path else None
        except Exception:
            m = None
        if m is None and not self.dust_spots:
            self.dustmap_lbl.setText("No dust map for this camera and photo size yet.")
        else:
            on = " - removed" if self.params.get("auto_dust") else " - tick the box above to remove them"
            self.dustmap_lbl.setText(f"Dust map: {DM.describe(m) if m else 'found'}. "
                                     f"{len(self.dust_spots)} spots fall on this photo{on}.")

    def make_dust_map(self, *_):
        if getattr(self, "_dust_stop", None) is not None:
            self._dust_stop.set()
            return
        start = str(Path(self.src_info["path"]).parent) if self.src_info.get("path") else ""
        exts = " ".join(f"*{e}" for e in sorted(core.PHOTO_EXTS))
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Photos for the dust map (plain sky or wall, f/11 or smaller, same camera)", start,
            f"Photos ({exts});;All files (*)")
        if not files:
            return
        if len(files) < DM.MIN_PHOTOS:
            QtWidgets.QMessageBox.information(self, "Dust map", f"Pick at least {DM.MIN_PHOTOS} photos "
                                              "(10 or more different scenes works best).")
            return
        mp = core.load_settings().get("map")
        mp = mp if mp and Path(mp).is_file() else None
        self._dust_stop = threading.Event()
        stop = self._dust_stop
        core.alog(f"Develop: making a dust map from {len(files)} photos")

        def work():
            try:
                res = DM.build(files, mp, progress=lambda i, n, name: self.bridge.message.emit(
                    "dust_progress", (i, n, name)), stop=stop)
                self.bridge.message.emit("dustmap", (res, None))
            except Exception as e:
                core.alog(f"Dust map failed: {e}", "error", exc=True)
                self.bridge.message.emit("dustmap", ([], e))
        threading.Thread(target=work, daemon=True).start()

    def _dustmap_done(self, res, err):
        self._dust_stop = None
        if err:
            self.status.emit(f"Making the dust map failed: {err}")
            return
        notes = [note for _, note in res] or ["No photos could be read."]
        QtWidgets.QMessageBox.information(self, "Dust map", "\n".join(notes) +
                                          "\n\nTick 'Remove sensor dust automatically' to use it.")
        self.status.emit("Dust map ready.")
        self._refresh_dust()

    def _refresh_dust(self):
        """Look the dust map up again for the photo on screen (after making or deleting one)."""
        if self.base is None or self.is_video():
            return
        base, path = self.base, self.src_info.get("path")

        def work():
            try:
                sp = DM.spots_for(base, path)
            except Exception:
                sp = []
            self.bridge.message.emit("dust_spots", (path, sp))
        threading.Thread(target=work, daemon=True).start()

    def delete_dust_map(self, *_):
        if self.base is None:
            return
        path = self.src_info.get("path")
        W, H_ = self._base_wh()
        m = DM.find_map(W, H_, DM.orientation(path), DM.camera_model(path)) if path else None
        if m is None:
            QtWidgets.QMessageBox.information(self, "Dust map", "There's no dust map for this photo's camera and size.")
            return
        if QtWidgets.QMessageBox.question(self, "Dust map", f"Delete the dust map {DM.describe(m)}?") \
                != QtWidgets.QMessageBox.Yes:
            return
        DM.remove(m)
        self.dust_spots = []
        self._update_dust_label()
        self._reprep()
