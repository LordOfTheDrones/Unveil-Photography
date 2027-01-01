"""Local adjustments and their masks in the Develop tab."""
from __future__ import annotations

import copy
import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import core
from . import mask_presets as MP, on_photo as OP, shortcuts as SC, smart_masks as SM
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
        for wdg in (self.inv_chk, self.range_ch_box, self.show_mask_chk, self.mask_look_btn, self.mask_preset_btn):
            wdg.setEnabled(enabled)
        self._show_mask_look(a)
        self._mark_doubtful(a)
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
        for key in ("soften", "grow"):
            self.adj_rows[key].set_value(float(a.get(key, 0)))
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
        a = OP.new_adjustment(self._adjs(), name)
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
        return OP.brush_shape(a, create)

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
        self._ref_scale()
        return self.places().stroke(view_pts, erase, size, softness, strength)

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
        OP.set_channel(a, ch)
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
            if key == "color_hue" and not a.get("color"):        # a colour picked without any strength: show it
                a["color"] = 50.0
                self.adj_rows["color"].set_value(50.0)
            if key not in ("opacity", "mask_blur", "soften", "grow"):
                self._mask_seen()
        self.request(not quick)

    # ---- a look of its own
    def _show_mask_look(self, a):
        name = ((a or {}).get("look") or {}).get("name", "")
        self.mask_look_btn.setText(name.replace("My look: ", "").replace("&", "&&") or "Same as the photo")
        self.mask_look_btn.setToolTip((name + "\n\n" if name else "") + "Give this mask a look of its own. Point at a look to try "
                                      "it, click it to use it")
        self.mask_look_del.setEnabled(bool(name))
        self.adj_rows["look_amount"].set_value(float((a or {}).get("look_amount", 100)))
        for wdg in self.adj_rows["look_amount"].widgets():
            wdg.setEnabled(bool(name))
        self.mask_looks.set_current(name)
        if a is None and self.mask_looks.isVisibleTo(self):
            self.mask_look_btn.setChecked(False)
            self.mask_looks.hide()

    def toggle_mask_looks(self, *_):
        on = self.mask_look_btn.isChecked() and self._cur_adj() is not None
        self.mask_look_btn.setChecked(on)
        self.mask_looks.setVisible(on)
        if on:
            self._looks_key = None
            self.looks_timer.start()

    def _with_mask_look(self, name):
        """The look as a mask keeps it, or None when there is no such look."""
        look = self._find_preset(name)[0]
        return None if look is None else {"name": name, "params": copy.deepcopy(look.get("params") or {}),
                                          "steps": copy.deepcopy(look.get("steps") or [])}

    def set_mask_look(self, name):
        a = self._cur_adj()
        look = self._with_mask_look(name)
        if a is None or look is None:
            return
        core.alog(f"Develop: look '{name}' for the mask '{a.get('name')}'")
        self._stop_trying()
        a["look"] = look
        a.setdefault("look_amount", 100)
        self._mask_seen()
        self._show_mask_look(a)
        self.request(True)

    def clear_mask_look(self, *_):
        a = self._cur_adj()
        if a is not None and a.get("look"):
            a["look"] = None
            self._show_mask_look(a)
            self.request(True)

    def _mask_look_hovered(self, name):
        """Try a look in the selected mask, as the Look tool does on the whole photo."""
        self._look_hovered(name)

    def _trying_in_mask(self, name):
        """(params, steps) of the photo with this look in the selected mask, or None."""
        look = self._with_mask_look(name) if self._cur_adj() is not None else None
        if look is None:
            return None
        params = copy.deepcopy(self.params)
        params["local"][self.selected_adj]["look"] = look
        return params, self.action_steps

    # ---- presets for the sliders
    def _mask_kinds(self):
        return [s.get("kind") for s in (self._cur_adj() or {}).get("shapes") or [] if s.get("type") == "smart"]

    def mask_preset_menu(self, *_):
        if self._cur_adj() is None:
            return
        m = self._preset_menu()
        m.exec(self.mask_preset_btn.mapToGlobal(QtCore.QPoint(0, self.mask_preset_btn.height())))

    def _preset_menu(self):
        m = QtWidgets.QMenu(self)
        mine = list(MP.own())
        for n in mine:
            m.addAction(n, lambda n=n: self.use_mask_preset(n, True))
        if mine:
            m.addSeparator()
        first, more = MP.order(self._mask_kinds())
        for n in first:
            m.addAction(n, lambda n=n: self.use_mask_preset(n))
        sub = m.addMenu("More presets")
        for n in more:
            sub.addAction(n, lambda n=n: self.use_mask_preset(n))
        if mine:
            sub = m.addMenu("Delete a preset")
            for n in mine:
                sub.addAction(n, lambda n=n: MP.delete(n))
        return m

    def use_mask_preset(self, name, mine=False):
        a = self._cur_adj()
        if a is not None and MP.apply(a, name, mine):
            self._mask_seen()
            self._show_adj()
            self.request(True)

    def save_mask_preset(self, *_):
        a = self._cur_adj()
        if a is None:
            self.status.emit("Pick or add an adjustment first.")
            return
        name, ok = QtWidgets.QInputDialog.getText(self, "Save preset", "Name for this preset:")
        name = name.strip()
        if not ok or not name:
            return
        if name in MP.own() and QtWidgets.QMessageBox.question(self, "Save preset", f"Replace the preset '{name}'?") \
                != QtWidgets.QMessageBox.Yes:
            return
        MP.save(name, a)
        self.status.emit(f"Preset '{name}' saved.")

    # mask tool callbacks (shapes stored in photo pixels from the centre, like spots)
    def mask_shapes(self):
        a = self._cur_adj()
        return list(a.get("shapes") or []) if a else []

    def _store_pt(self, x, y):
        self._ref_scale()
        return self.places().store(x, y)

    def shape_to_view(self, sh):
        if self.base is None or sh.get("type") == "brush":
            return dict(sh)
        return self.places().shape_to_view(sh)

    def _view_to_store(self, v):
        self._ref_scale()
        return self.places().shape_to_store(v)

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

    def _all_shown(self):
        on = self.show_all_chk.isChecked() and self.tool == "masks"
        return [(i, copy.deepcopy(a)) for i, a in enumerate(self._adjs()) if a.get("on", True)] if on else None
