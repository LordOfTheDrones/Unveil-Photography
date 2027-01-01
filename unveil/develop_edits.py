"""A photo's edit in the Develop tab: remembered, undone, kept as versions, copied and pasted."""
from __future__ import annotations

import copy
import os
import time
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import core
from . import develop_store as DS
from . import edit_file as EF
from . import edit_history as EH
from . import library as LB
from . import shortcuts as SC, smart_masks as SM
from .core import C, H
from .develop_panels import PasteDialog
from .widgets import choose_wb, photo_hub, COLORS
from .develop_common import UNDO_STEPS, PREPARED

Qt = QtCore.Qt


class EditsPart:
    """Part of DevelopTab (develop_tab.py), which holds the state these methods work on."""

    # ================================================================ per-photo settings
    def _snapshot(self):
        return {"params": copy.deepcopy(self.params), "steps": copy.deepcopy(self.action_steps),
                "action_label": self.action_label, "look": self.preset_box.currentText(),
                "raw_wb": self.rawwb_box.currentText(), "engine": self.engine_box.currentText(),
                "highlights": self.hl_box.currentText(), "trim": copy.deepcopy(self.trim()), "kept": self.kept}

    def _apply_snapshot(self, d, path=None, reprep=True):
        """Put a saved edit back into the controls (no reload, no preview). path: the
        photo or video the edit belongs to (its own saved video cut comes back too)."""
        if (d.get("kept") or {}).get("params"):    # an older Unveil had no use for these: perhaps this one has
            d = EF.incoming(EF.outgoing(d), EF.PC)
        self.params = C.merge_params(copy.deepcopy(d.get("params") or {}))
        self.action_steps = copy.deepcopy(d.get("steps") or [])
        self.action_label = d.get("action_label", "")
        self.kept = copy.deepcopy(d.get("kept"))
        if path is not None:
            if d.get("trim"):
                self._trims[str(Path(path))] = list(d["trim"])
            else:
                self._trims.pop(str(Path(path)), None)
        look = d.get("look")
        if look and self.preset_box.findText(look) >= 0:
            self.preset_box.setCurrentText(look)
            found, _ = self._find_preset(look)
            self.about_lbl.setText((found or {}).get("about", ""))
        elif look == "":                        # a Photoshop action instead of a look
            self.preset_box.setCurrentIndex(-1)
            self.about_lbl.setText("")
        choose_wb(self.rawwb_box, d.get("raw_wb") or "")
        for box, key in ((self.engine_box, "engine"), (self.hl_box, "highlights")):
            v = d.get(key)
            if v and box.findText(v) >= 0:
                box.setCurrentText(v)
        self.hl_box.setEnabled(self._engine() == "darktable")
        self.sync_controls()
        self._show_steps()
        self._show_changed_range()
        self.selected_spot = None
        self._spot_history = []
        if reprep and self.base is not None and not self.loading:
            self._reprep()                      # pasted spots / crop

    # ---- undo: every finished change to the photo's edit is one step
    def _undo_due(self):
        if QtWidgets.QApplication.mouseButtons() & Qt.LeftButton:
            self.undo_timer.start()             # still dragging: one step when it's let go
        else:
            self._commit_edit()

    def _commit_edit(self, what=""):
        self.undo_timer.stop()
        if self._suspend_autosave or self.loading or self.provisional or self.src is None or self._committed is None:
            return
        snap = self._snapshot()
        if not EH.equal(snap, self._committed):
            self._new_step(EH.Step(snap, what or self._next_what or EH.describe(self._committed, snap, {
                k: (row.label.text().strip(), row.fmt) for k, row in self.sliders.items()})))
        self._next_what = ""

    def _new_step(self, step):
        self._undo.append(self._committed)
        del self._undo[:-UNDO_STEPS]
        self._redo.clear()
        self._committed = step
        self._history_unsaved = True
        self._undo_buttons()

    def _undo_buttons(self):
        self.undo_btn.setEnabled(bool(self._undo))
        self.redo_btn.setEnabled(bool(self._redo))
        self._fill_history()

    # ---- the steps and saved versions, kept with the photo's settings
    def _steps(self):
        return [*self._undo, self._committed, *reversed(self._redo)] if self._committed is not None else []

    def _open_history(self, saved):
        """The steps and versions of a photo just opened. saved: its remembered settings."""
        h = EH.read(self._settings_path)
        self._versions, steps, at = h["versions"], h["steps"], h["at"]
        now = self._snapshot()
        self._undo, self._redo, self._next_what = [], [], ""
        if steps and (EH.same_edit(steps[at], now) or EH.same_edit(steps[at], {k: (saved or {}).get(k) for k in now})):
            self._undo, self._redo = steps[:at], steps[:at:-1]
            self._committed = EH.Step(now, steps[at].what, steps[at].when)
        else:                                   # changed outside Develop, such as by a paste in the Library
            self._undo = steps[:at + 1]
            self._committed = EH.Step(now, "Photo opened" if not saved else
                                      "Recovered after a crash" if saved.get("recovered") else
                                      "Changed in the Library" if steps else "Edit so far")
        self._history_unsaved = False
        self._undo_buttons()

    def _save_history(self):
        if not self._history_unsaved or not self._settings_path:
            return
        try:
            EH.write(self._settings_path, self._versions, self._steps(), len(self._undo))
            self._history_unsaved = False
        except OSError as e:
            self.remember_lbl.setText(f"Couldn't remember the steps for {Path(self._settings_path).name}: {e}")
            core.alog(f"Develop: couldn't remember the steps: {e}", "warning")

    def _fill_history(self):
        if self.tool != "history" or not hasattr(self, "history_list"):
            return
        steps, at = self._steps(), len(self._undo)
        w = self.history_list
        w.clear()
        for i in range(len(steps) - 1, -1, -1):
            it = QtWidgets.QListWidgetItem(steps[i].what)
            it.setData(Qt.UserRole, i)
            it.setToolTip(f"{steps[i].what}\n{steps[i].when}" + ("\nUndone" if i > at else ""))
            if i > at:
                it.setForeground(QtGui.QColor(COLORS["faint"]))
            w.addItem(it)
        if steps:
            w.setCurrentRow(len(steps) - 1 - at)
            w.scrollToItem(w.currentItem())
        self.clear_steps_btn.setEnabled(len(steps) > 1)
        w, row = self.version_list, self.version_list.currentRow()
        w.clear()
        for v in self._versions:
            it = QtWidgets.QListWidgetItem(v["name"])
            it.setToolTip(f"{v['name']}\n{DS.describe(v['settings'])}\nSaved {v['when']}")
            w.addItem(it)
        w.setCurrentRow(min(max(row, 0), len(self._versions) - 1))
        for x in (w, *self.version_btns):
            x.setVisible(bool(self._versions))
        if self._versions:                      # as tall as the versions, up to six
            w.setFixedHeight(min(len(self._versions), 6) * w.sizeHintForRow(0) + 10)
        self._version_buttons()

    def _version_buttons(self, *_):
        for b in self.version_btns:
            b.setEnabled(0 <= self.version_list.currentRow() < len(self._versions))

    def _ready_for_history(self):
        if self.src is None or self.loading or self.provisional:
            self.status.emit("Open a photo first." if self.src is None and not self.loading else
                             "The photo is still opening.")
            return False
        self._look_hovered("")
        self._commit_edit()
        return True

    def go_to_step(self, i):
        steps = self._steps()
        if i == len(self._undo) or not self._ready_for_history():
            return
        if len(self._steps()) != len(steps):    # a change just made became a step: the list was out of date
            return
        self._undo, self._redo = steps[:i], steps[:i:-1]
        self._show_step(steps[i])

    def clear_steps(self):
        if not self._ready_for_history() or len(self._steps()) < 2:
            return
        if QtWidgets.QMessageBox.question(self, "Clear steps", "Forget the steps of this photo? You can't undo past "
                                          "this point. Its edit and saved versions stay.") != QtWidgets.QMessageBox.Yes:
            return
        self._undo, self._redo = [], []
        self._committed = EH.Step(self._committed, "Edit so far")
        self._history_changed()

    def _history_changed(self):
        self._history_unsaved = True
        self._undo_buttons()
        self._save_history()

    def _picked_version(self):
        i = self.version_list.currentRow()
        return self._versions[i] if 0 <= i < len(self._versions) else None

    def save_version(self):
        if not self._ready_for_history():
            return
        path = self._settings_path
        name, ok = QtWidgets.QInputDialog.getText(self, "Save version", "Name for this version:",
                                                  text=EH.free_name(self._versions))
        if not ok or path != self._settings_path:
            return
        name = EH.free_name(self._versions, name)
        self._versions.append({"name": name, "when": EH.now(), "settings": self._snapshot()})
        self._history_changed()
        self.version_list.setCurrentRow(len(self._versions) - 1)
        self.status.emit(f"Saved as '{name}'. Change the photo as you like: the version stays.")

    def use_version(self):
        v = self._picked_version()
        if v is None or not self._ready_for_history():
            return
        if EH.same_edit(v["settings"], self._committed):
            self.status.emit(f"The photo has the edit of '{v['name']}' already.")
            return
        step = EH.Step(v["settings"], f"Version: {v['name']}")
        self._new_step(step)
        self._show_step(step)
        self.status.emit(f"Now showing '{v['name']}'." + SC.fill(" {develop.undo} goes back."))

    def update_version(self):
        v = self._picked_version()
        if v is None or not self._ready_for_history():
            return
        if QtWidgets.QMessageBox.question(self, "Update version", f"Replace '{v['name']}' with the photo's edit as it is "
                                          "now?") != QtWidgets.QMessageBox.Yes:
            return
        v.update(settings=self._snapshot(), when=EH.now())
        self._history_changed()

    def rename_version(self):
        v = self._picked_version()
        if v is None:
            return
        name, ok = QtWidgets.QInputDialog.getText(self, "Rename version", "Name for this version:", text=v["name"])
        if ok and name.strip() and v in self._versions:
            v["name"] = EH.free_name([x for x in self._versions if x is not v], name)
            self._history_changed()

    def delete_version(self):
        v = self._picked_version()
        if v is None or QtWidgets.QMessageBox.question(
                self, "Delete version", f"Delete the version '{v['name']}'? The photo's edit stays as it is now."
                ) != QtWidgets.QMessageBox.Yes:
            return
        self._versions = [x for x in self._versions if x is not v]
        self._history_changed()

    def undo(self):
        self._commit_edit()
        self._go_to(self._undo, self._redo)

    def redo(self):
        self._commit_edit()
        self._go_to(self._redo, self._undo)

    def _raw_settings(self):
        return (self.rawwb_box.currentText(), self.engine_box.currentText(), self.hl_box.currentText(),
                *self._decoding())

    def _go_to(self, take, give):
        if not take or self.loading or self.src is None:
            return
        self._look_hovered("")
        give.append(self._committed)
        self._show_step(take.pop())

    def _show_step(self, step):
        """Give the photo the edit of one of its steps."""
        before, was, adj = self._raw_settings(), self.params, self.selected_adj
        self._apply_snapshot(step, self._cur_path(), reprep=False)
        self._committed = EH.Step(self._snapshot(), step.what, step.when)
        self._history_unsaved = True
        self.autosave_timer.start()
        self.selected_adj = adj
        self._fill_adj_list()
        if self._cur_adj() is None and self.canvas.tool in (self.mask_tool, self.brush_tool, self.object_tool):
            self._brush_btn_off()
            self.canvas.set_tool(None)
        if self.crop_mode:
            self._crop_edit = list(self.params.get("crop") or [0, 0, 1, 1])
        if self.is_video():
            self._show_trim()
        self._undo_buttons()
        p = self.src_info.get("path")
        if H.is_raw(Path(p)) and before != self._raw_settings():
            if before[0] != self.rawwb_box.currentText():
                self._wb_busy()
            self.load(p, keep_view=True)
            return
        if any(was.get(k) != self.params.get(k) for k in PREPARED):
            self._update_dust_label()
            self._reprep()
        if self._dt_active() and abs(float(self.params.get("exposure", 0)) - self.dt_ev) > 1e-3:
            self.dt_timer.start()
        self.request(True)

    def _autosave(self):
        if self._suspend_autosave or not self._settings_path or self.provisional or self.src is None:
            return
        self._save_history()
        snap = self._snapshot()
        if self._baseline is not None and DS.same(snap, self._baseline):
            return
        try:
            DS.put(self._settings_path, snap)
            self._baseline = snap
            self._remember_error = None
            photo_hub().looksChanged.emit([self._settings_path])
            self.remember_lbl.setText(f"Settings for {Path(self._settings_path).name} remembered.")
            self.film.set_edited(self.src_info.get("original") or self._settings_path, True)
        except OSError as e:
            self._remember_error = (Path(self._settings_path).name, str(e))
            self.remember_lbl.setText(f"Couldn't remember the settings for {Path(self._settings_path).name}: {e}")
            core.alog(f"Develop: couldn't remember settings: {e}", "warning")

    def view_large(self):
        """The photo on the whole screen, as edited so far; Left / Right for the others."""
        from . import compare as CP
        path = self._cur_path()
        if not path or self.provisional:
            return
        self.flush_settings()
        more = self.film.entries()
        k = os.path.normcase(os.path.abspath(str(path)))
        one = next((e for e in more if k in (e["key"], e["twin"])), {"path": str(path)})
        self.viewer = CP.open_viewer(self, [one], more, None, self._from_viewer, True)

    def _from_viewer(self, path):
        if str(path) != str(self._cur_path()):
            self.load(path)
        self.canvas.setFocus()

    def flush_settings(self):
        """Save the current photo's edit now (before switching photos, saving, closing)."""
        self.autosave_timer.stop()
        self._commit_edit()
        self._autosave()

    # ---- for restoring after a crash (restore_window.py)
    def saving_name(self):
        return Path(self._saving).name if self._saving else ""

    def open_work(self):
        """The open photo, and its edit if that isn't saved yet."""
        if self.loading and not self._keep_view:
            return {"path": self._loading_path, "loading": True}
        if self.src is None or not self._settings_path:
            return None
        d = {"path": str(self.src_info.get("original") or self._settings_path)}
        if self.loading:                            # read again with other settings
            d["loading"] = True
        if (self.autosave_timer.isActive() or self._remember_error) and not self._suspend_autosave \
                and not self.provisional:
            snap = self._snapshot()
            if self._baseline is None or not DS.same(snap, self._baseline):
                d.update(edit=snap, edit_of=self._settings_path, edit_at=time.time())
        return d

    def restore_work(self, d):
        self.load(d["path"])

    def busy_tasks(self):
        out = []
        if self.loading:
            out.append((f"Developing {getattr(self, '_loading_name', 'a photo')} (Develop tab)", True))
        if self._saving:
            out.append((f"Saving {Path(self._saving).name} (Develop tab)", True))
        if self._dust_stop is not None:
            out.append(("Making a dust map (Develop tab)", True))
        out += self._noise_tasks()
        self.flush_settings()
        if self._remember_error:
            name, err = self._remember_error
            out.append((f"Your edit of {name} couldn't be saved ({err}) - it will be lost", False))
        return out

    def copy_settings(self):
        if self.src is None:
            self.status.emit("Open a photo first.")
            return
        self.hold_settings(self._snapshot(), self._cur_path())
        self.status.emit("Settings copied - open another photo and click Paste settings, or select photos in the "
                         "Library and click Paste edit.")

    def hold_settings(self, settings, path):
        """Keep an edit ready for pasting, here and in the Library."""
        self._clip_settings = dict(copy.deepcopy(settings), trim=None)    # (a video's cut is its own)
        self._clip_path, self._clip_name = str(path), Path(str(path)).name
        self.paste_btn.setEnabled(True)
        self.part_btn.setEnabled(True)

    def _clip_here(self):
        """The copied edit for the open photo: a smart mask of another photo is found again."""
        same = self._clip_path and self._cur_path() and os.path.normcase(os.path.abspath(str(self._clip_path))) == \
            os.path.normcase(os.path.abspath(str(self._cur_path())))
        s = self._clip_settings
        return s if same else dict(s, params=SM.for_another_photo(s.get("params")))

    def paste_settings(self):
        if not self._clip_settings or self.src is None:
            self.status.emit("Copy settings from a photo first.")
            return
        self._take_settings(self._clip_here(), what=f"Pasted from {self._clip_name}")
        core.alog(f"Develop: pasted settings onto {self.src_info.get('path')}")
        self.autosave_timer.start()

    def paste_part(self):
        if not self._clip_settings or self.src is None:
            self.status.emit("Copy settings from a photo first.")
            return
        from . import edit_copy as EC
        d = PasteDialog(self, self._clip_name, self._clip_settings)
        if d.exec() != QtWidgets.QDialog.Accepted or self.src is None:
            return
        new, left = EC.merge(self._snapshot(), self._clip_here(), d.parts())
        self._take_settings(new, what=f"Pasted part of {self._clip_name}")
        self.autosave_timer.start()
        core.alog(f"Develop: pasted {', '.join(d.parts())} onto {self.src_info.get('path')}")
        self.status.emit("Pasted." if not left else "Pasted, except the " + " and ".join(
                         p[1].lower() for p in EC.PARTS if p[0] in left) +
                         ": placed for a photo of another size.")

    def _take_settings(self, settings, path=None, what=""):
        """Give the open photo another edit, as one step that can be undone."""
        self._commit_edit()
        before = self._raw_settings()
        self.selected_adj = None
        self._apply_snapshot(settings, path)
        self._fill_adj_list()
        if self.canvas.tool in (self.mask_tool, self.brush_tool, self.object_tool):
            self._brush_btn_off()
            self.canvas.set_tool(None)
        if self.crop_mode:
            self._crop_edit = list(self.params.get("crop") or [0, 0, 1, 1])
        self._commit_edit(what)
        p = self.src_info.get("path")
        if p and H.is_raw(Path(p)) and before != self._raw_settings():
            self.load(p, keep_view=True)           # RAW white balance / engine changed: develop again
        else:
            self.request(True)

    def photos_renamed(self, moved):
        """The Library gave photos other names, {old path: new path}: the open one keeps its edit."""
        now = {os.path.normcase(os.path.abspath(a)): b for a, b in moved.items()}
        new = lambda p: now.get(os.path.normcase(os.path.abspath(str(p)))) if p else None
        self.film.thumbs.renamed(moved)
        self._trims = {new(p) or p: t for p, t in self._trims.items()}
        if new(self._clip_path):
            self._clip_path = new(self._clip_path)
            self._clip_name = Path(self._clip_path).name
        with self._pf_lock:                             # a photo decoded ahead goes by its old name
            self._pf = self._pf_next = None
        path, before = new(self.src_info.get("path")), self.src_info.get("original")
        if new(self._settings_path):
            self._settings_path = new(self._settings_path)
        if path:
            was, name = self.src_info["name"], Path(path).name
            self.src_info = dict(self.src_info, path=path, name=name)
            if getattr(self, "_info_base", None):
                self._info_base = (name, *self._info_base[1:])
            text = self.info_lbl.text()
            if text.startswith(was):
                self.info_lbl.setText(name + text[len(was):])
            self.remember_lbl.setText("Changes to this photo are remembered.")
        if new(before):
            self.src_info = dict(self.src_info, original=new(before))
        cur = self.src_info.get("original") or self.src_info.get("path")
        if cur and self.film.folder in {Path(b).parent for b in moved.values()}:
            self.film.show_photo(cur)

    def settings_written(self, done):
        """The Library changed edits ({photo: its edit now, or None}): show them here too."""
        norm = lambda p: os.path.normcase(os.path.abspath(str(p)))
        for p, s in done.items():
            self.film.set_edited(p, s is not None)
        if self.loading:                           # it may have read the old edit
            self._late_settings.update(done)
            return
        if self.src is None or not self._settings_path:
            return
        for p, s in done.items():
            if norm(p) != norm(self._settings_path):
                continue
            if s is None:
                from . import edit_copy as EC
                s = EC.fresh(p, LB.tags().get(p))
            if not DS.same({k: s.get(k) for k in self._snapshot()}, self._snapshot()):
                self._take_settings(s, p, "Changed in the Library")
            self.autosave_timer.stop()             # it is saved already
            self._baseline = self._snapshot()
            self.remember_lbl.setText(f"{Path(p).name} was given another edit in the Library.")
