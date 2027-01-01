"""Smart masks in the Develop tab: Sky, Subject, Background and Object. The finding is done
in a background thread by smart_masks.Finder; the answers come back through the tab's Bridge."""
from __future__ import annotations

import copy
import threading

from PySide6 import QtCore, QtGui

import ir_smart as S

from . import core, smart_masks as SM
from .model_download import ensure
from .widgets import icon

FINDING = {"parts": "Finding the parts of the photo...", "sky": "Finding the sky...", "clouds": "Finding the clouds...",
           "plants": "Finding the plants...", "ground": "Finding the ground...", "walls": "Finding the walls...",
           "poles": "Finding poles and wires...", "water": "Finding the water...", "people": "Finding people...",
           "clearsky": "Finding the clear sky...", "subject": "Finding the subject...",
           "background": "Finding the background...", "object": "Finding the object..."}
NOT_FOUND = {**{k: f"No {n} found in this photo." for k, n in (
    ("clearsky", "clear sky was"), ("clouds", "clouds were"), ("plants", "plants were"), ("ground", "ground was"), ("walls", "walls were"),
    ("poles", "poles or wires were"), ("water", "water was"), ("people", "people were"))},
             "sky": "No sky was found in this photo.", "subject": "Nothing in this photo stands out as its subject.",
             "background": "Nothing in this photo stands out as its subject."}
PART_COLOURS = {"sky": (0.35, 0.62, 1), "clearsky": (0.15, 0.35, 0.95), "clouds": (0.95, 0.95, 0.95), "plants": (0.2, 0.8, 0.25),
                "ground": (0.8, 0.58, 0.3), "walls": (0.92, 0.28, 0.28), "poles": (1, 0.95, 0.1), "water": (0.1, 0.8, 0.85),
                "people": (0.95, 0.2, 0.95)}
LEAST = 0.002                                 # a smaller share of the photo than this isn't a find


class SmartPart:
    """Part of DevelopTab (develop_tab.py), which holds the state these methods work on."""

    def _smart_setup(self):
        self._smart_lock = threading.Lock()
        self._smart_jobs = []                 # what the thread still has to find
        self._smart_busy = False
        self._smart_finder = None             # (photo it is for, Finder), used only by the thread
        self._smart_failed = set()            # what couldn't be found on this photo: not tried again and again
        self._object = None                   # {"box", "points", "adj"} while an object is being picked
        self._doubts_shown_for = False        # "Show doubtful places" was turned on by itself
        self._all_shown_for = False           # "Show all masks" was turned on by itself
        self._mask_shown_for = None           # the adjustment "Show mask" was turned on for by itself

    # ---- the buttons
    def add_smart(self, kind, into=None):
        """A new adjustment on the sky, subject, background or an object (into: an adjustment that
        gets it as another shape instead)."""
        if self.base is None or self.is_video() or self.loading or self.provisional:
            return
        if not ensure(self, SM.PACK) or self.base is None:
            return
        self._smart_failed.clear()
        self._find_waiting()                  # (those a download was missing for)
        if kind == "object":
            self._object = {"box": None, "points": [], "adj": into, "new": True}
            self._start_object_tool()
            return
        self.status.emit(FINDING[kind])
        self._smart_submit({"for": "new", "kind": kind, "adj": into})

    def find_parts(self, *_):
        """A mask for every part of the photo that doesn't have one yet."""
        if self.base is None or self.is_video() or self.loading or self.provisional:
            return
        if not ensure(self, SM.PACK) or self.base is None:
            return
        self._smart_failed.clear()
        self.status.emit(FINDING["parts"])
        self.parts_btn.setEnabled(False)
        self._smart_submit({"for": "parts", "kind": "parts"})

    def _parts_done(self, got):
        have = {s.get("kind") for a in self._adjs() for s in a.get("shapes") or [] if s.get("type") == "smart"}
        new = [g for g in got if g[0] not in have]
        for kind, found, _share in new:
            a = self._new_adjustment(SM.NAMES[kind])
            a["name"] = SM.NAMES[kind]
            a["shapes"].append(dict(SM.new_shape(kind), **found))
            a["soften"] = SM.SOFT.get(kind, SM.SOFT_USUAL)
        if not new:
            self.status.emit("Every part that was found has a mask already." if got else "No parts were found in this photo.")
            return
        self.show_all_chk.blockSignals(True)
        self.show_all_chk.setChecked(True)
        self.show_all_chk.blockSignals(False)
        self._all_shown_for = True
        self.selected_adj = len(self._adjs()) - len(new)
        self._fill_adj_list()
        self.show_doubts(True)
        odd = [a["name"] for a in self._adjs()[-len(new):] if SM.doubtful(a)]
        self.status.emit(f"{len(new)} part{'s' if len(new) != 1 else ''} found. " + (
            f"Check {', '.join(odd)}: {'this mask' if len(odd) == 1 else 'these masks'} may be wrong." if odd else
            "Pick one in the list and give it a look, a preset or a colour."))
        self.request(True)

    def _start_object_tool(self):
        if self.crop_mode:
            self._leave_crop_mode()
        self.toggle_spot_tool(False)
        self._brush_btn_off()
        self.mask_tool.adding = None
        self.canvas.set_tool(self.object_tool)
        self.canvas.setFocus()
        self._tool_hint("Drag a box around the object, or click it. Then click to add a part, right-click to "
                                "leave one out. Shift+drag pans, Esc ends.")

    @staticmethod
    def _object_shape(a):
        """The object picked last in an adjustment, or None."""
        return next((s for s in reversed((a or {}).get("shapes") or [])
                     if s.get("type") == "smart" and s.get("kind") == "object"), None)

    def edit_object(self):
        """Go on picking the object of the selected adjustment; False if it has none."""
        a = self._cur_adj()
        sh = self._object_shape(a)
        if sh is None or not ensure(self, SM.PACK):
            return False
        self._object = {"box": sh.get("box"), "points": [list(p) for p in sh.get("points") or []], "adj": a, "new": False}
        self._start_object_tool()
        return True

    # ---- the object tool's callbacks (view positions)
    def _photo_share(self, x, y):
        bx, by = self._to_base(x, y)
        W, H_ = self._base_wh()
        return round(min(max((bx + 0.5) / W, 0.0), 1.0), 5), round(min(max((by + 0.5) / H_, 0.0), 1.0), 5)

    def object_box(self, x0, y0, x1, y1):
        """A box starts over: it says what the object is by itself."""
        if self._object is None or self.base is None:
            return
        pts = [self._photo_share(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        if max(xs) - min(xs) < 0.003 or max(ys) - min(ys) < 0.003:
            return
        self._object.update(box=[min(xs), min(ys), max(xs), max(ys)], points=[])
        self._find_object()

    def object_point(self, x, y, on):
        if self._object is None or self.base is None:
            return
        if not on and self._object["box"] is None and not self._object["points"]:
            self.status.emit("Pick the object first: drag a box around it, or click it.")
            return
        self._object["points"].append([*self._photo_share(x, y), 1 if on else 0])
        self._find_object()

    def _find_object(self):
        self.status.emit(FINDING["object"])
        o = self._object
        self._smart_submit({"for": "object", "kind": "object", "box": o["box"], "points": [list(p) for p in o["points"]],
                            "object": o})
        self.canvas.update()

    def object_points_view(self):
        """[(x, y, on)] of the clicks so far, on the preview."""
        if self._object is None or self.base is None:
            return []
        W, H_ = self._base_wh()
        pts = self._object["points"]
        return [(x, y, p[2]) for (x, y), p in zip(self._from_base([(p[0] * W - 0.5, p[1] * H_ - 0.5) for p in pts]), pts)]

    # ---- finding, in the background
    def _smart_submit(self, job):
        job.update(photo=self._settings_path, img=self.base_lc)
        with self._smart_lock:
            if job["for"] == "object":        # only the newest clicks matter
                self._smart_jobs = [j for j in self._smart_jobs if j["for"] != "object"]
            self._smart_jobs.append(job)
            if self._smart_busy:
                return
            self._smart_busy = True
        threading.Thread(target=self._smart_loop, daemon=True, name="develop-smart").start()

    def _smart_loop(self):
        while True:
            with self._smart_lock:
                if not self._smart_jobs or self.closing:
                    self._smart_busy = False
                    return
                job = self._smart_jobs.pop(0)
            if job["photo"] != self._settings_path:
                continue                      # another photo has been opened
            img = job.pop("img")
            try:
                if self._smart_finder is None or self._smart_finder[0] is not img:
                    self._smart_finder = (img, SM.Finder(img))
                f = self._smart_finder[1]
                if job["for"] == "parts":
                    got = [(k, {"mask": name, "size": list(f.size), **f.doubt(k)}, share) for k, name, share in f.parts()]
                    self.bridge.message.emit("smart", (job, got, 1.0, None))
                    continue
                name, share = f.find(job["kind"], job.get("box"), job.get("points") or ())
                self.bridge.message.emit("smart", (job, {"mask": name, "size": list(f.size), **f.doubt(job["kind"])}, share, None))
            except Exception as e:
                core.alog(f"Develop: finding the {job['kind']} failed: {e}", "warning", exc=True)
                self.bridge.message.emit("smart", (job, None, 0.0, str(e)))

    def _smart_done(self, job, found, share, error):
        kind, key = job["kind"], SM.key(job)
        if job["for"] == "parts":
            self.parts_btn.setEnabled(SM.PACK.works_here)
        if job["photo"] != self._settings_path or self.base is None or self.loading:
            self._smart_failed.discard(key)   # (while loading, the settings may be the next photo's already)
            return
        if error:
            self._smart_failed.add(key)
            self.status.emit(f"{'The ' + kind if kind in SM.ONE else SM.NAMES.get(kind, 'The parts')} couldn't be found: {error}")
            self._show_adj()
            return
        if job["for"] == "fill":
            self._fill_waiting(key, found)
            return
        if job["for"] == "object":
            self._object_done(job, found, share)
            return
        if job["for"] == "parts":
            self._parts_done(found)
            return
        if share < (SM.LEAST["poles"] if kind == "poles" else LEAST):
            self.status.emit(NOT_FOUND[kind])
            return
        sh = dict(SM.new_shape(kind), **found)
        self._smart_place(sh, job.get("adj"))
        why = SM.why({"shapes": [sh]})
        self.status.emit(f"{SM.NAMES[kind]} found. " + (why or "Move the sliders to change it."))

    def _smart_place(self, shape, into):
        """Put a found mask in its adjustment, or in a new one. The adjustment, or None if it's gone."""
        a = into
        if a is None:
            a = self._new_adjustment(SM.NAMES[shape["kind"]])
            if shape["kind"] in S.PARTS:
                a["soften"] = SM.SOFT.get(shape["kind"], SM.SOFT_USUAL)
        elif not any(x is a for x in self._adjs()):
            return None                       # deleted, or undone, meanwhile
        a.setdefault("shapes", []).append(shape)
        self.selected_adj = next(i for i, x in enumerate(self._adjs()) if x is a)
        self._show_mask_for(a)
        self.show_doubts(True)
        self._fill_adj_list()
        self.request(True)
        return a

    def _object_done(self, job, found, share):
        o = job["object"]
        if o is not self._object:             # another object was begun meanwhile
            return
        if share < LEAST / 20:
            self.status.emit("Nothing was found there. Try a box around the object.")
            return
        now = {"box": job["box"], "points": job["points"], **found}
        a = o["adj"]
        if o["new"]:
            o["adj"] = self._smart_place(dict(SM.new_shape("object"), **now), a)
            o["new"] = False
            if o["adj"] is None:
                self._object = None
        else:
            sh = self._object_shape(a)
            if sh is None or not any(x is a for x in self._adjs()):
                self._object = None
                return
            SM.took(sh, now)
            self._show_adj()
            self.request(True)
        self.show_tool_hint(True)
        if SM.doubtful(o["adj"]):
            self.status.emit("This object may not be right. Click on what is missing, right-click what is too much.")

    # ---- masks that are still to be found: pasted from another photo
    def _find_waiting(self):
        if self.is_video() or self.loading or self.provisional or self.base is None:
            return
        for sh in SM.waiting(self.params):
            key = SM.key(sh)
            if key in self._smart_failed:
                continue
            self._smart_failed.add(key)       # (once; forgotten when another photo is opened)
            if SM.PACK.ready():
                self.status.emit(FINDING.get(sh.get("kind"), "Finding the mask..."))
                self._smart_submit({"for": "fill", "kind": sh.get("kind"), "box": sh.get("box"),
                                    "points": sh.get("points")})
            else:
                self.status.emit("This edit has a smart mask that needs a download: see Masks." if SM.PACK.works_here else
                                 "This edit has a smart mask that isn't used here: see Masks.")

    def _fill_waiting(self, key, found):
        """The edit doesn't change by this, so the steps and versions get the mask as well."""
        for settings in (self.params, *(s.get("params") for s in self._steps()),
                         *(v["settings"].get("params") for v in self._versions)):
            for sh in SM.waiting(settings):
                if SM.key(sh) == key:
                    SM.took(sh, found)
        self._history_unsaved = True
        self._smart_failed.discard(key)
        odd = [a.get("name", "Mask") for a in self._adjs() if any(SM.key(s) == key for s in SM.doubtful(a))]
        self.status.emit(f"Check {', '.join(odd)}: the mask found on this photo may be wrong." if odd else "")
        self._show_adj()
        self.request(True)

    # ---- masks that may be wrong
    def show_doubts(self, on):
        """Tick "Show doubtful places", when there are any."""
        self.doubts_chk.blockSignals(True)
        self.doubts_chk.setChecked(bool(on and SM.places(self._adjs())))
        self.doubts_chk.blockSignals(False)
        self._doubts_shown_for = self.doubts_chk.isChecked()

    def _doubts_shown(self):
        on = self.doubts_chk.isChecked() and self.tool == "masks"
        return copy.deepcopy(SM.places(self._adjs())) if on else None

    def _mark_doubtful(self, a=None):
        """The warning signs in the list, and what is said about the selected mask."""
        self.adj_list.blockSignals(True)
        for i, x in enumerate(self._adjs()):
            it = self.adj_list.item(i)
            if it is not None:
                why = SM.why(x)
                it.setIcon(icon("warn", 16, on="warn", usual="warn") if why else QtGui.QIcon())
                it.setToolTip(why)
                it.setData(QtCore.Qt.AccessibleDescriptionRole, why)
        self.adj_list.blockSignals(False)
        why = SM.why(a)
        self.doubt_lbl.setText(why + " The stripes on the photo show where. Correct it with Add shape > Brush strokes."
                               if why and any(s.get("doubts") for s in SM.doubtful(a)) else why)
        self.doubt_box.setVisible(bool(why))
        self.doubts_chk.setEnabled(bool(SM.places(self._adjs())))

    def mask_is_right(self, *_):
        a = self._cur_adj()
        if a is not None:
            SM.say_right(a)
            self._show_adj()
            self.request(True)

    # ---- "Show mask" is on until the first change, to show what was found
    def _show_mask_for(self, a):
        if not self.show_mask_chk.isChecked():
            self._mask_shown_for = a
            self.show_mask_chk.blockSignals(True)
            self.show_mask_chk.setChecked(True)
            self.show_mask_chk.blockSignals(False)

    def _mask_seen(self):
        if self._doubts_shown_for:
            self.show_doubts(False)
        if self._all_shown_for:
            self._all_shown_for = False
            self.show_all_chk.blockSignals(True)
            self.show_all_chk.setChecked(False)
            self.show_all_chk.blockSignals(False)
        if self._mask_shown_for is not None:
            self._mask_shown_for = None
            self.show_mask_chk.blockSignals(True)
            self.show_mask_chk.setChecked(False)
            self.show_mask_chk.blockSignals(False)

    def smart_text(self, a):
        """What the panel says about an adjustment's smart masks: (names, a note or "")."""
        smart = [s for s in a.get("shapes") or [] if s.get("type") == "smart"]
        note = ""
        if S.missing(a):
            note = "Being found on this photo." if SM.PACK.ready() else \
                "The mask needs a download before it works here: click Find all parts of the photo."
            if not SM.PACK.works_here:
                note = f"The mask isn't used here. {SM.models.not_here()}"
            if SM.PACK.ready() and any(SM.key(s) in self._smart_failed for s in S.missing(a)) and not self._smart_busy:
                note = "The mask couldn't be found on this photo."
        return [SM.NAMES.get(s.get("kind"), "Mask").lower() for s in smart], note
