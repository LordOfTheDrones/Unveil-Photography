"""Local adjustments and their masks in the Develop tab."""
from __future__ import annotations

import copy
import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import core
from . import shortcuts as SC, smart_masks as SM
from .core import R
from .develop_common import RANGE_CHANNELS, ADJ_SLIDERS

Qt = QtCore.Qt


class MasksPart:
    """Part of DevelopTab (develop_tab.py), which holds the state these methods work on."""

    # ================================================================ local adjustments
    def _adjs(self):
        return self.params.setdefault("local", [])

    def _cur_adj(self):
        a = self._adjs()
        return a[self.selected_adj] if self.selected_adj is not None and 0 <= self.selected_adj < len(a) else None

    def _fill_adj_list(self):
        self.adj_list.blockSignals(True)
        self.adj_list.clear()
        for a in self._adjs():
            it = QtWidgets.QListWidgetItem(a.get("name", "Adjustment"))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEditable)
            it.setCheckState(Qt.Checked if a.get("on", True) else Qt.Unchecked)
            self.adj_list.addItem(it)
        if self.selected_adj is not None and self.selected_adj < len(self._adjs()):
            self.adj_list.setCurrentRow(self.selected_adj)
        else:
            self.selected_adj = None
        self.adj_list.blockSignals(False)
        self._show_adj()

    def _show_adj(self):
        a = self._cur_adj()
        enabled = a is not None
        for row in self.adj_rows.values():
            for wdg in row.widgets():
                wdg.setEnabled(enabled)
        for wdg in (self.inv_chk, self.range_ch_box, self.show_mask_chk):
            wdg.setEnabled(enabled)
        if a is None:
            self.adj_lbl.setText("Add an adjustment, then draw its shape on the photo and move its sliders. "
                                 "Several can be combined." if not self._adjs() else "Pick an adjustment above.")
            return
        rng = a.get("range") or {}
        hue = rng.get("channel") == "hue"
        inv = {v: k for k, v in RANGE_CHANNELS.items()}
        self.range_ch_box.setCurrentText(inv.get(rng.get("channel", "none"), "No colour range"))
        k = 1 / 3.6 if hue else 100.0
        self.adj_rows["range.lo"].set_value(float(rng.get("lo", 0)) * k)
        self.adj_rows["range.hi"].set_value(float(rng.get("hi", 360 if hue else 1)) * k)
        self.adj_rows["range.feather"].set_value(float(rng.get("feather", 36 if hue else 0.1)) * k)
        self.adj_rows["opacity"].set_value(float(a.get("opacity", 100)))
        self.adj_rows["mask_blur"].set_value(float(a.get("mask_blur", 0)))
        for _, key, *_ in ADJ_SLIDERS:
            self.adj_rows[key].set_value(float(a.get(key, 0)))
        self.inv_chk.blockSignals(True)
        self.inv_chk.setChecked(bool(a.get("invert")))
        self.inv_chk.blockSignals(False)
        n = len([sh for sh in a.get("shapes") or [] if sh.get("type") not in ("brush", "smart")])
        smart, note = self.smart_text(a)
        bs = sum(len(sh.get("strokes") or []) for sh in a.get("shapes") or [] if sh.get("type") == "brush")
        first = ", ".join(smart).capitalize() + (f", {n} shape{'s' if n != 1 else ''}" if n else "") if smart else \
            f"{n} shape{'s' if n != 1 else ''}"
        self.adj_lbl.setText((note + " " if note else "") + first + (f", {bs} brush stroke{'s' if bs != 1 else ''}" if bs else "") + (", colour range" if rng.get("channel", "none") != "none" else "")
                             + (" - whole photo" if not n and not bs and not smart and rng.get("channel", "none") == "none" else "")
                             + ". Double-click the name to rename. Shift+drag pans while editing.")

    def _adj_selected(self, row):
        self.selected_adj = row if row >= 0 else None
        if self.canvas.tool is self.object_tool:       # it was picking for the adjustment left
            self.canvas.set_tool(None)
        self._show_adj()
        self.canvas.update()
        if self.show_mask_chk.isChecked():
            self.request(True)

    def _adj_item_changed(self, item):
        i = self.adj_list.row(item)
        a = self._adjs()
        if 0 <= i < len(a):
            a[i]["on"] = item.checkState() == Qt.Checked
            a[i]["name"] = item.text().strip() or a[i].get("name", "Adjustment")
            self.request(True)

    def _new_adjustment(self, name):
        """An adjustment that changes nothing yet, added to the list and selected."""
        a = {"name": f"{name} {len(self._adjs()) + 1}", "on": True, "shapes": [],
             "range": {"channel": "none", "lo": 0.0, "hi": 1.0, "feather": 0.1},
             "invert": False, "opacity": 100, "mask_blur": 0}
        self._adjs().append(a)
        self.selected_adj = len(self._adjs()) - 1
        return a

    def add_adjustment(self, shape=None):
        if self.base is None or self.is_video():
            return
        self._ref_scale()
        a = self._new_adjustment({"gradient": "Gradient", "ellipse": "Ellipse", "brush": "Brush"}.get(shape, "Range"))
        if shape is None:
            a["range"] = {"channel": "lum", "lo": 0.6, "hi": 1.0, "feather": 0.1}
        self._fill_adj_list()
        if shape == "brush":
            self.toggle_brush_tool(True)
        elif shape:
            self._start_shape(shape)
        self.request(True)

    def add_shape_menu(self, *_):
        if self._cur_adj() is None:
            return
        m = QtWidgets.QMenu(self)
        m.addAction("Gradient", lambda: self._start_shape("gradient"))
        m.addAction("Ellipse", lambda: self._start_shape("ellipse"))
        m.addAction("Brush strokes", lambda: self.toggle_brush_tool(True))
        m.addSeparator()
        a = self._cur_adj()
        for kind, name in SM.NAMES.items():
            m.addAction(name, lambda k=kind: self.add_smart(k, a)).setEnabled(SM.PACK.works_here)
        m.exec(QtGui.QCursor.pos())

    # ---- brush masks
    def toggle_brush_tool(self, on=None):
        on = self.paint_btn.isChecked() if on is None else bool(on)
        if on and (self.base is None or self.is_video() or self._cur_adj() is None):
            if on and self._cur_adj() is None and self.base is not None:
                self.status.emit("Pick or add an adjustment first (+ Brush makes a new one).")
            on = False
        self.paint_btn.blockSignals(True)
        self.paint_btn.setChecked(on)
        self.paint_btn.blockSignals(False)
        if on:
            if self.crop_mode:
                self._leave_crop_mode()
            self.toggle_spot_tool(False)
            self.mask_tool.adding = None
            self.canvas.set_tool(self.brush_tool)
            self.canvas.setFocus()
            self._tool_hint(SC.fill("Paint on the photo: left-drag paints, right-drag erases, {paint.smaller} {paint.larger} "
                                     "size, {paint.erase} erase, {develop.undo} undo, Shift+drag pans, Esc ends."))
        elif self.canvas.tool is self.brush_tool:
            self.canvas.set_tool(None)

    def _brush_shape(self, create=False):
        a = self._cur_adj()
        if a is None:
            return None
        for sh in a.setdefault("shapes", []):
            if sh.get("type") == "brush":
                return sh
        if not create:
            return None
        sh = {"type": "brush", "strokes": []}
        a["shapes"].append(sh)
        return sh

    def brush_radius_view(self, row=None):
        """Brush radius in preview (image) pixels."""
        row = row or self.brush_size_row
        if self.base is None:
            return 10.0
        W, H_ = self._base_wh()
        r_base = float(row.value()) / 100.0 * W
        (x0, y0), (x1, y1) = self._from_base([(W / 2, H_ / 2), (W / 2 + r_base, H_ / 2)])
        return max(1.0, math.hypot(x1 - x0, y1 - y0))

    def brush_softness(self):
        return float(self.brush_soft_row.value()) / 100.0

    def brush_erase(self):
        return self.erase_chk.isChecked()

    def brush_toggle_erase(self):
        self.erase_chk.setChecked(not self.erase_chk.isChecked())
        self.canvas.update()

    def brush_size_change(self, f):
        self.brush_size_row.set_value(min(25.0, max(0.2, float(self.brush_size_row.value()) * f)))
        core.save_state({"brush_size": float(self.brush_size_row.value())})
        self.canvas.update()

    def brush_stroke_done(self, view_pts, erase):
        if self.base is None or not view_pts:
            return
        stroke = self._stroke(view_pts, erase, self.brush_size_row.value(), self.brush_softness(),
                              float(self.brush_flow_row.value()) / 100.0)
        sh = self._brush_shape(create=True)
        if sh is None:
            return
        sh["strokes"].append(stroke)
        self._show_adj()
        self.request(True)

    def _stroke(self, view_pts, erase, size, softness, strength=1.0):
        """A brush stroke on the preview as it is stored. size: radius in % of the photo's width."""
        _, k = self._ref_scale()
        W, _H = self._base_wh()
        r_store = float(size) / 100.0 * W / max(k, 1e-9)
        pts = []
        for x, y in view_pts:
            q = self._store_pt(x, y)
            if not pts or math.hypot(q[0] - pts[-1][0], q[1] - pts[-1][1]) >= r_store * 0.2:
                pts.append([round(q[0], 1), round(q[1], 1)])
        last = self._store_pt(*view_pts[-1])
        if len(view_pts) > 1 and (pts[-1][0], pts[-1][1]) != (round(last[0], 1), round(last[1], 1)):
            pts.append([round(last[0], 1), round(last[1], 1)])
        return {"pts": pts, "r": round(r_store, 2), "feather": round(softness, 3), "strength": round(strength, 3),
                "erase": bool(erase)}

    def brush_undo(self, *_):
        sh = self._brush_shape()
        if sh and sh.get("strokes"):
            sh["strokes"].pop()
            if not sh["strokes"]:
                self._cur_adj()["shapes"].remove(sh)
            self._show_adj()
            self.request(True)

    def brush_clear(self, *_):
        sh = self._brush_shape()
        if sh:
            self._cur_adj()["shapes"].remove(sh)
            self._show_adj()
            self.request(True)

    def _start_shape(self, kind):
        if self.crop_mode:
            self._leave_crop_mode()
        self.toggle_spot_tool(False)
        self._brush_btn_off()
        self.mask_tool.adding = kind
        self.canvas.set_tool(self.mask_tool)
        self.canvas.setFocus()
        self.status.emit("Drag on the photo: " + ("from where the change is full to where it ends." if kind == "gradient"
                                                  else "from the centre outwards.") + " Esc when done.")

    def toggle_mask_tool(self, *_):
        if self.canvas.tool is self.mask_tool:
            self.canvas.set_tool(None)
            return
        if self.canvas.tool is self.object_tool:
            self.canvas.set_tool(None)
            return
        if self._cur_adj() is None:
            self.status.emit("Pick or add an adjustment first.")
            return
        if not any(sh.get("type") in ("gradient", "ellipse") for sh in self.mask_shapes()) and self.edit_object():
            return
        if self.crop_mode:
            self._leave_crop_mode()
        self.toggle_spot_tool(False)
        self._brush_btn_off()
        self.mask_tool.adding = None
        self.canvas.set_tool(self.mask_tool)
        self.canvas.setFocus()

    def _brush_btn_off(self):
        self.paint_btn.blockSignals(True)
        self.paint_btn.setChecked(False)
        self.paint_btn.blockSignals(False)

    def delete_adjustment(self, *_):
        a = self._adjs()
        if self.selected_adj is None or self.selected_adj >= len(a):
            return
        a.pop(self.selected_adj)
        self.selected_adj = None
        if self.canvas.tool in (self.mask_tool, self.object_tool):
            self.canvas.set_tool(None)
        self._fill_adj_list()
        self.request(True)

    def _adj_set(self, key, value):
        a = self._cur_adj()
        if a is None:
            return
        a[key] = value
        self.request(True)

    def _range_ch_changed(self, *_):
        a = self._cur_adj()
        if a is None:
            return
        ch = RANGE_CHANNELS.get(self.range_ch_box.currentText(), "none")
        old = (a.get("range") or {}).get("channel")
        if ch == "hue" and old != "hue":
            a["range"] = {"channel": "hue", "lo": 180.0, "hi": 260.0, "feather": 30.0}
        elif ch != "hue" and old == "hue":
            a["range"] = {"channel": ch, "lo": 0.5, "hi": 1.0, "feather": 0.1}
        else:
            a.setdefault("range", {})["channel"] = ch
        self._show_adj()
        self.request(True)

    def _adj_slider(self, key, v, quick):
        a = self._cur_adj()
        if a is None:
            return
        if key.startswith("range."):
            rng = a.setdefault("range", {"channel": "none"})
            k = 3.6 if rng.get("channel") == "hue" else 0.01
            rng[key[6:]] = float(v) * k
        else:
            a[key] = float(v)
            if key not in ("opacity", "mask_blur"):
                self._mask_seen()
        self.request(not quick)

    # mask tool callbacks (shapes stored in photo pixels from the centre, like spots)
    def mask_shapes(self):
        a = self._cur_adj()
        return list(a.get("shapes") or []) if a else []

    def _store_pt(self, x, y):
        bx, by = self._to_base(x, y)
        W, H_ = self._base_wh()
        _, k = self._ref_scale()
        return round((bx - W / 2) / k, 2), round((by - H_ / 2) / k, 2)

    def _view_pt(self, dx, dy):
        W, H_ = self._base_wh()
        q = R.place(dx, dy, self.params.get("spots_ref") or (W, H_), W, H_)
        if q is None:
            return -1e9, -1e9
        return self._from_base([(q[0], q[1])])[0]

    def shape_to_view(self, sh):
        if self.base is None or sh.get("type") == "brush":
            return dict(sh)
        if sh.get("type") == "gradient":
            x1, y1 = self._view_pt(sh["x1"], sh["y1"])
            x2, y2 = self._view_pt(sh["x2"], sh["y2"])
            return {"type": "gradient", "x1": x1, "y1": y1, "x2": x2, "y2": y2}
        a = math.radians(float(sh.get("angle", 0)))
        cx, cy = self._view_pt(sh["x"], sh["y"])
        ex, ey = self._view_pt(sh["x"] + math.cos(a) * sh["rx"], sh["y"] + math.sin(a) * sh["rx"])
        fx, fy = self._view_pt(sh["x"] - math.sin(a) * sh["ry"], sh["y"] + math.cos(a) * sh["ry"])
        return {"type": "ellipse", "x": cx, "y": cy, "rx": math.hypot(ex - cx, ey - cy),
                "ry": math.hypot(fx - cx, fy - cy), "angle": math.degrees(math.atan2(ey - cy, ex - cx)),
                "feather": float(sh.get("feather", 0.3)), "invert": sh.get("invert", False)}

    def _view_to_store(self, v):
        if v["type"] == "gradient":
            x1, y1 = self._store_pt(v["x1"], v["y1"])
            x2, y2 = self._store_pt(v["x2"], v["y2"])
            return {"type": "gradient", "x1": x1, "y1": y1, "x2": x2, "y2": y2}
        a = math.radians(v.get("angle", 0))
        cx, cy = self._store_pt(v["x"], v["y"])
        ex, ey = self._store_pt(v["x"] + math.cos(a) * v["rx"], v["y"] + math.sin(a) * v["rx"])
        fx, fy = self._store_pt(v["x"] - math.sin(a) * v["ry"], v["y"] + math.cos(a) * v["ry"])
        return {"type": "ellipse", "x": cx, "y": cy, "rx": round(math.hypot(ex - cx, ey - cy), 2),
                "ry": round(math.hypot(fx - cx, fy - cy), 2), "angle": round(math.degrees(math.atan2(ey - cy, ex - cx)), 2),
                "feather": round(float(v.get("feather", 0.3)), 3), "invert": bool(v.get("invert", False))}

    def shape_added(self, v):
        a = self._cur_adj()
        if a is None:
            return
        a.setdefault("shapes", []).append(self._view_to_store(v))
        self._show_adj()
        self.request(True)

    def shape_preview(self, i, v):
        self._shape_preview = (i, v)
        self.canvas.update()

    def preview_shape(self, i):
        return self._shape_preview[1] if self._shape_preview and self._shape_preview[0] == i else None

    def shape_commit(self, i):
        a = self._cur_adj()
        if a is None or not self._shape_preview:
            return
        j, v = self._shape_preview
        self._shape_preview = None
        if 0 <= j < len(a.get("shapes") or []):
            a["shapes"][j] = self._view_to_store(v)
        self.request(True)

    def shape_delete(self, i):
        a = self._cur_adj()
        if a and 0 <= i < len(a.get("shapes") or []):
            a["shapes"].pop(i)
            self._show_adj()
            self.request(True)

    def _mask_ctx(self):
        if self.base is None:
            return {}
        W, H_ = self._base_wh()
        return {"base_wh": (W, H_), "ref": self.params.get("spots_ref") or (W, H_),
                "geom_inv": np.linalg.inv(self.geom[0]).tolist() if self.geom is not None else None}

    def _mask_shown(self):
        a = self._cur_adj()
        return copy.deepcopy(a) if (a is not None and self.show_mask_chk.isChecked()) else None
