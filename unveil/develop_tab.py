"""Develop tab: open a photo, colour it (filter looks, white balance, channel
swap/mixer, Photoshop actions, tone, colour ranges, effects) with a live
full-resolution preview, and save the result. All image work is in ir_color.py,
shared with the old Color tab, so a look renders the same in both programs.

RAW photos can be developed by Unveil itself (fast) or by Darktable
(darktable-cli, no window): Unveil hands it a hot-pixel-cleaned DNG and Darktable
does exposure and highlight recovery at the raw stage; the colouring then runs
on its 16-bit result. See darktable.py.

The tab is one class in several files: this one opens, draws and saves photos and holds the
state; each develop_*.py part adds the methods for one group of tools."""
from __future__ import annotations

import copy
import json
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from PySide6 import QtCore, QtWidgets

from . import ai_noise as NR
from . import core
from . import darktable as DT
from . import develop_store as DS
from . import export_opts as EO
from . import library as LB
from . import shortcuts as SC
from . import video as V
from . import develop_tools as DTL
from . import dustmap as DM
from . import lenses as LN
from . import batch as BT, smart_masks as SM
from .core import C, F, H, R
from .widgets import Bridge, choose_wb, key_text, np_to_qimage, photo_hub
from .develop_adjust import AdjustPart
from .develop_common import (SAVE_FORMATS, RETOUCH, PER_PHOTO, PREPARED, lens_key, REPEATS, FillBrush, SkinBrush, analysis_of,
                             RAW_ENGINES, DT_BASE_EV, _tiff_orientation, spots_in_result)
from .develop_crop import CropPart
from .develop_edits import EditsPart
from .develop_hdr import HdrPart
from .develop_layout import LayoutPart
from .develop_lens import LensPart
from .develop_look import LookPart
from .develop_masks import MasksPart
from .develop_noise import NoisePart
from .develop_raw import RawPart
from .develop_retouch import RetouchPart
from .develop_smart import PART_COLOURS, SmartPart
from .develop_video import VideoPart
import ir_hdr as HD
from ir_files import plain_reason

Qt = QtCore.Qt


class DevelopTab(LayoutPart, AdjustPart, LookPart, EditsPart, RawPart, VideoPart, RetouchPart, CropPart,
                 LensPart, MasksPart, SmartPart, HdrPart, NoisePart, QtWidgets.QWidget):
    status = QtCore.Signal(str)
    notice = QtCore.Signal(str, str, float, bool)   # long work finished: title, text, seconds, warning

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.params = C.default_params()
        self.action_steps, self.action_label = [], ""
        self.kept = None                 # settings of an edit from a file that have no use here (edit_file.py)
        self.atn_actions, self.atn_path = [], ""
        self._pick_point = False         # the next click picks a single colour to change
        self._pick_skin = False          # the next click picks skin that the look leaves alone
        self._pick_filter = False        # the next click measures a filter's white balance
        self.src = None                  # the photo as the preview and colouring see it (spots fixed, cropped)
        self.base = None                 # the developed photo before spots and crop
        self.dust_spots = []             # the dust map's spots on this photo (base pixels)
        self.geom = None                 # (matrix, w, h) base -> src when straightened/cropped
        self.crop_mode = False           # showing the whole turned photo with the crop box
        self._crop_edit = None
        self._hint = ""                  # how the tool in use works, while the status bar shows it
        self._measuring = None           # the newest measurement on its way (see _measure)
        self.selected_spot = None
        self._spot_history = []
        self.prep_token = 0
        self._hist_key = None
        self._dust_stop = None           # set while a dust map is being made
        self.headroom = 1.0              # how far above white the photo on screen reaches (RAW: 4)
        self.base_lc = None              # the developed photo after dust / flat field / lens, before spots
        self._lc_key = None              # the camera settings base_lc (and the noise model) were made with
        self._prep_lock = threading.Lock()
        self._prep_next = None           # the newest spots / crop job waiting (older ones are dropped)
        self._prep_busy = False
        self.meta = {}                   # camera, ISO, lens... of the photo on screen (ir_meta)
        self.nlf = None                  # its noise model (ir_noise)
        self.extras = {}                 # lens correction / flat field in use (unveil.lenses)
        self.selected_adj = None         # the local adjustment being edited
        self.src_info = {}
        self.analysis = None
        self.levels = {}
        self.ctx_cache = (None, None)
        self.ctx_lock = threading.Lock()
        self.loading = False
        self.provisional = False
        self.load_token = 0
        self._opened_with = {}             # the settings the newest photo was opened with
        self._pf_lock = threading.Lock()
        self._pf = None                    # a RAW photo decoded ahead (see prefetch)
        self._pf_next = None
        self._pcache = {}
        self._quick_q = 2                # while dragging: preview drawn at 1/q resolution (2-4, adapts)
        self.src_ver = 0                 # bumped whenever the photo being shown changes
        self.dt_ev = 0.0                 # exposure Darktable already applied to self.src
        self.family = None               # filter family of the photo (from its Library tag)
        self._dt = None
        self._settings_path = None       # the photo whose settings are being remembered
        self._baseline = None            # its settings as last saved (or as opened)
        self._suspend_autosave = True    # while a different photo is loading
        self._clip_settings = None       # Copy settings / Paste settings (shared with the Library)
        self._clip_name, self._clip_path = "", None
        self._late_settings = {}         # edits the Library changed while a photo was opening
        self._saving = None              # file being written by Save as / Send to GIMP
        self._remember_error = None      # a photo whose edit couldn't be remembered
        self.sliders = {}
        self.tool = "look"               # which panel is shown
        self._undo, self._redo = [], []  # snapshots of this photo's edit
        self._committed = None           # the edit as of the last undo step
        self._next_what = ""             # what to call the next step, when it isn't one slider
        self._versions = []              # this photo's saved versions
        self._history_unsaved = False
        self._trying = None              # (look name, params, steps) while the mouse is on a look
        self._try_name = ""
        self._looks_key, self._looks_token = None, 0
        self._film_wanted = None         # photo asked for while another was loading
        self.ahead_timer = QtCore.QTimer(self)
        self.ahead_timer.setSingleShot(True)
        self.ahead_timer.setInterval(400)
        self.ahead_timer.timeout.connect(self._read_ahead)
        self._before_cache = (None, None)
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        photo_hub().skinChanged.connect(self._fill_history)
        photo_hub().looksChanged.connect(self._refit_flat)
        self.req = None
        self.req_lock = threading.Lock()
        self.req_event = threading.Event()
        self.closing = False
        self.full_timer = QtCore.QTimer(self)
        self.full_timer.setSingleShot(True)
        self.full_timer.setInterval(200)
        self.full_timer.timeout.connect(lambda: self.request(True))
        self.autosave_timer = QtCore.QTimer(self)
        self.autosave_timer.setSingleShot(True)
        self.autosave_timer.setInterval(1500)
        self.autosave_timer.timeout.connect(self._autosave)
        self.prep_timer = QtCore.QTimer(self)
        self.prep_timer.setSingleShot(True)
        self.prep_timer.setInterval(250)
        self.prep_timer.timeout.connect(self._reprep)
        self.undo_timer = QtCore.QTimer(self)
        self.undo_timer.setSingleShot(True)
        self.undo_timer.setInterval(350)
        self.undo_timer.timeout.connect(self._undo_due)
        self.looks_timer = QtCore.QTimer(self)
        self.looks_timer.setSingleShot(True)
        self.looks_timer.setInterval(400)
        self.looks_timer.timeout.connect(self._render_looks)
        self.try_timer = QtCore.QTimer(self)
        self.try_timer.setSingleShot(True)
        self.try_timer.setInterval(180)
        self.try_timer.timeout.connect(self._try_look)
        self.spot_tool = DTL.SpotTool(self)
        self.fill_tool = DTL.FillTool(self, FillBrush(self))
        self.crop_tool = DTL.CropTool(self)
        self.mask_tool = DTL.MaskTool(self)
        self.brush_tool = DTL.BrushTool(self)
        self.skin_tool = DTL.BrushTool(SkinBrush(self))
        self.object_tool = DTL.ObjectTool(self)
        self._smart_setup()
        self._shape_preview = None
        self._held_key = None                   # the key that shows the original while it is down
        self._build()
        threading.Thread(target=self._render_loop, daemon=True, name="develop-render").start()
        QtCore.QTimer.singleShot(0, self.restore_state)

    # ================================================================ files
    def accepts(self, path):
        p = Path(path)
        return p.is_file() and (p.suffix.lower() in core.PHOTO_EXTS or V.is_video(p))

    def is_video(self):
        return self.src_info.get("kind") == "video" and self.src is not None

    @staticmethod
    def _cleaned_video(path):
        """The hot-pixel-cleaned copy of an original video, if the Clean tab made one."""
        out = core.load_settings().get("output")
        if not out or H.is_inside(path, out):
            return None
        try:
            copies = [Path(c) for c in LB.cleaned_outputs_of(path, LB.cleaned_index(Path(path).parent, out))]
        except Exception:
            return None
        copies = [c for c in copies if c.is_file() and V.is_video(c)]
        return copies[0] if copies else None

    def open_dialog(self):
        start = str(Path(self.src_info["path"]).parent) if self.src_info.get("path") else \
            (core.load_settings().get("output") or "")
        exts = " ".join(f"*{e}" for e in sorted(core.PHOTO_EXTS))
        vexts = " ".join(f"*{e}" for e in sorted(V.VIDEO_EXTS))
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Open photo or video", start,
                                                     f"Photos and videos ({exts} {vexts});;Photos ({exts});;"
                                                     f"Videos ({vexts});;All files (*)")
        if f:
            self.load(f)

    # ================================================================ decoding ahead
    def _predict_raw(self, path):
        """(engine, raw white balance) that load() will use for this photo, worked out
        without touching the controls: its saved edit, else its filter tag, else the
        current choice."""
        wb_txt, eng = self.rawwb_box.currentText(), self.engine_box.currentText()
        rs = DS.get(path)
        if rs:
            if rs.get("raw_wb") in core.RAW_WB_CHOICES:
                wb_txt = rs["raw_wb"]
            if rs.get("engine") in RAW_ENGINES:
                eng = rs["engine"]
        else:
            wb_name = LB.wb_for(path, LB.tags().get(path))
            if wb_name and wb_name in core.RAW_WB_CHOICES:
                wb_txt = wb_name
        return RAW_ENGINES.get(eng, "unveil"), core.RAW_WB_CHOICES.get(wb_txt, "as-shot")

    @staticmethod
    def _predict_gamut(path):
        """Whether load() will keep strong colours' gradients: the saved edit's choice, else by tag."""
        rs = DS.get(path)
        return ((rs.get("params") or {}).get("gamut", "clip") if rs else LB.gamut_for(LB.tags().get(path))) == "soft"

    def _predict_decoding(self, path):
        rs = DS.get(path)
        p = (rs or {}).get("params") or {}
        return self._predict_gamut(path), bool(p.get("mono_raw")), NR.method_of(p)

    @staticmethod
    def _pf_key(path, mp, raw_wb, hr, how=(False, False, "standard")):
        try:
            st = Path(path).stat()
            ms = Path(mp).stat().st_mtime if mp else 0
        except OSError:
            return None
        return (str(Path(path)), st.st_size, int(st.st_mtime), str(mp), ms, str(raw_wb), float(hr), *how)

    def prefetch(self, path):
        """Start decoding a RAW photo in the background (the Library calls this when a
        photo is selected), so a double-click opens it in about a second. Only one is
        kept; a newer request replaces it."""
        try:
            path = Path(path)
            if not H.is_raw(path) or not path.is_file() or self.loading:
                return
            if str(path) == str(self.src_info.get("path")):
                return
            eng, raw_wb = self._predict_raw(path)
            if eng != "unveil":
                return
            mp = core.load_settings().get("map")
            mp = mp if mp and Path(mp).is_file() else None
            how = self._predict_decoding(path)
            key = self._pf_key(path, mp, raw_wb, C.RAW_HEADROOM, how)
            if key is None:
                return
            with self._pf_lock:
                pf = self._pf
                if pf is not None and pf["key"] == key:
                    return
                if pf is not None and not pf["event"].is_set():
                    self._pf_next = (path, mp, raw_wb, how, key)    # after the one being decoded
                    return
                self._pf = {"key": key, "event": threading.Event(), "result": None}
                job = self._pf
            threading.Thread(target=self._pf_run, args=(job, path, mp, raw_wb, how), daemon=True).start()
        except Exception as e:
            core.alog(f"Develop: no decoding ahead for {path}: {e}", "warning")

    def _pf_run(self, job, path, mp, raw_wb, how=(False, False, "standard")):
        while True:
            t0 = time.time()
            try:
                job["result"] = NR.load(path, mp, raw_wb, C.RAW_HEADROOM, *how, wait=False)
                job["secs"] = time.time() - t0
                core.alog(f"Develop: decoded {Path(path).name} ahead in {job['secs']:.1f}s")
            except Exception as e:
                core.alog(f"Develop: decoding {Path(path).name} ahead failed: {e}", "warning")
            finally:
                job["event"].set()
            with self._pf_lock:
                nxt, self._pf_next = self._pf_next, None
                if nxt is None:
                    return
                path, mp, raw_wb, how, key = nxt
                job = {"key": key, "event": threading.Event(), "result": None}
                self._pf = job                       # the older one is dropped (memory)

    def _take_prefetch(self, key):
        """The decoded photo for key if it was decoded ahead (waits if it's still being
        decoded), else None. It's handed over once."""
        with self._pf_lock:
            pf = self._pf
            if pf is None or key is None or pf["key"] != key:
                return None
        pf["event"].wait()
        with self._pf_lock:
            if self._pf is pf:
                self._pf = None
        res = pf.get("result")
        if res is None:
            return None
        img, info = res
        return img, dict(info)

    def load(self, path, keep_view=False, fresh=False):
        path = Path(path)
        if not path.exists():
            self.status.emit(f"{path.name} isn't there any more: {path.parent}")
            return
        if not self.accepts(path):
            QtWidgets.QMessageBox.information(self, "Develop", f"{path.name} isn't a photo or video this tab can "
                                                               "open (TIFF, DNG, NEF and other RAW, JPEG, HEIC, HIF, PNG, "
                                                               "AVI, MOV, MP4).")
            return
        if self.loading:
            if not keep_view:
                self._film_wanted = (str(path), fresh)       # opened when the one being read is done
            return
        self._film_wanted = None
        self._look_hovered("")
        is_vid = V.is_video(path)
        swapped = None
        if is_vid and not keep_view:
            cleaned = self._cleaned_video(path)
            if cleaned is not None:              # develop the hot-pixel-cleaned copy, not the original
                swapped, path = path, cleaned
        if not keep_view:
            self._commit_edit()                       # the last change to the photo being left is a step too
        self.loading = True
        self._loading_name, self._loading_path = path.name, str(swapped or path)
        self._keep_view = keep_view
        self.status.emit(f"Loading {path.name}..." +
                         (" (RAW: cleaning hot pixels and rendering)" if H.is_raw(path) else ""))
        core.alog(f"Develop: loading {path}")
        mp = core.load_settings().get("map")
        mp = mp if mp and Path(mp).is_file() else None
        restored = None
        if not keep_view:
            self._toast_next = None
            self.toast.hide()
            self.flush_settings()                     # the photo being left keeps its edit
            self._noise_stop()
            self._suspend_autosave = True
            restored = self._apply_saved(path)
            if fresh and not restored:                # e.g. back from GIMP: its look is already baked in
                self._reset_look_params()
        if not keep_view:
            tag = LB.tags().get(path)
            wb_name = LB.wb_for(path, tag)
            if wb_name and wb_name in core.RAW_WB_CHOICES and H.is_raw(path) and not restored:
                choose_wb(self.rawwb_box, wb_name)
            self._show_tag(tag)
            self.light_lbl.setVisible(False)
            if not restored:                          # the look stays; spots, crop and masks were the last photo's
                neutral = C.default_params()
                self.params.update({k: neutral[k] for k in RETOUCH})
                self.params["gamut"] = LB.gamut_for(tag)
                self.params["mono_raw"], self.params["nr_method"] = False, "standard"
                self.kept = None
                self.sync_controls()
        raw_wb = self._raw_wb_value()
        how = self._decoding()
        use_dt = self._engine() == "darktable" and H.is_raw(path)
        dt = self.darktable() if use_dt else None
        if use_dt and dt is None:
            self.status.emit("Darktable isn't set up (Settings > Outside programs) - developing with Unveil.")
            use_dt = False
        dt_ev = float(self.params.get("exposure", 0)) if (use_dt and keep_view) else 0.0
        hl = DT.HIGHLIGHT_MODES.get(self.hl_box.currentText(), 5)
        self._restored = restored
        if self.crop_mode:
            self._leave_crop_mode(reprep=False)
        prep_params = self._opened_with = copy.deepcopy(self.params)
        if not keep_view:
            self.canvas.set_message(f"Loading {path.name}...")
            self.film.show_photo(swapped or path)
        self.load_token += 1
        token = self.load_token
        if H.is_raw(path) and not keep_view:
            threading.Thread(target=self._quick_preview, args=(path, token), daemon=True).start()
        if use_dt:
            self.status.emit(f"Developing {path.name} with Darktable...")

        def work():
            t0 = time.time()
            try:
                if is_vid:
                    meta = V.info(path)
                    pos = int(meta["frames"] * 0.1)          # a little way in: past fades and focusing
                    img = V.read_frame(path, pos)
                    an = V.analysis_strip(path)
                    info = {"path": str(path), "name": path.name, "kind": "video", "video": meta, "frame": pos,
                            "original": str(swapped) if swapped else None}
                    self.bridge.message.emit("loaded", (token, img, info, an, time.time() - t0))
                    return
                hr = C.RAW_HEADROOM if H.is_raw(path) else 1.0

                def decode(mp):
                    if use_dt:
                        img, info = dt.develop(path, mp, raw_wb, exposure=DT_BASE_EV + dt_ev - float(np.log2(hr)),
                                               highlights=hl)
                        info.update(path=str(path), name=path.name, kind="raw", dt_ev=dt_ev, headroom=hr,
                                    raw_wb=raw_wb if raw_wb != "as-shot" else None)
                        return img, info
                    got = self._take_prefetch(self._pf_key(path, mp, raw_wb, hr, how)) if H.is_raw(path) else None
                    img, info = got or NR.load(path, mp, raw_wb, hr, *how, wait=False)
                    info["nr_args"] = (str(path), mp, raw_wb, hr, *how[:2])       # for the AI noise reduction
                    return img, info

                try:
                    img, info = decode(mp)
                except H.MapDamaged as e:                # the photo itself is fine: open it without the map
                    img, info = decode(None)
                    info["map_problem"] = str(e)
                core.alog(f"Develop: {path.name} decoded in {time.time() - t0:.1f}s")
                info["mono_wanted"] = how[1]
                meta = LN.meta_for(path)
                try:
                    dust = DM.spots_for(img, path)
                except Exception as e:
                    core.alog(f"Develop: dust map not used for {path}: {e}", "warning")
                    dust = []
                extras = LN.prepare_extras(prep_params, meta, path)
                stages = {}
                work = C.prepare(img, prep_params, dust if prep_params.get("auto_dust") else [], extras, stages)
                info["_base"], info["_dust"] = img, dust
                info["_base_lc"] = stages.get("lens", img)
                info["_lc_key"] = lens_key(prep_params, dust, LN.flat_now(prep_params, meta, path))
                info["_meta"], info["_extras"] = meta, extras
                info["_nlf"] = LN.noise_model(stages.get("lens", img), meta)   # before spots and crop
                self.bridge.message.emit("loaded", (token, work, info, analysis_of(work), time.time() - t0))
            except Exception as e:
                core.alog(f"Develop: could not load {path}: {e}", "warning", exc=True)
                self.bridge.message.emit("load_error", (token, path, e))
        threading.Thread(target=work, daemon=True).start()

    def _apply_saved(self, path):
        """Put the photo's remembered edit into the controls, and return it (None: it has none).
        One that can't be used is set aside: a damaged file mustn't keep a photo from opening."""
        saved = DS.get(path)
        if not saved:
            return None
        before = self._snapshot()
        try:
            self._apply_snapshot(saved, path)
            return saved
        except Exception as e:
            core.alog(f"Develop: the settings saved for {path} can't be used: {e}", "warning", exc=True)
            DS.set_aside(path)
            self._apply_snapshot(before)
            return None

    def _load_failed(self, token, path, err):
        """A photo couldn't be opened: say why, and leave nothing half open."""
        if token != self.load_token:
            return
        self.loading = False
        self._toast_next = None
        self.toast.hide()
        why = f"Couldn't open {Path(path).name}: {plain_reason(err, path)}"
        if self._keep_view and self.src is not None:       # read again with other settings: it stays as it was
            self._suspend_autosave = False
        else:
            self._close_photo()
            self.canvas.set_message(why)
        wanted, self._film_wanted = self._film_wanted, None
        if wanted is not None:
            QtCore.QTimer.singleShot(0, lambda: self.load(wanted[0], fresh=wanted[1]))
        self.status.emit(why)

    def _close_photo(self):
        """No photo open, as when Unveil starts. The look of the last one stays for the next."""
        if self._baseline is not None and self._settings_path:
            self._apply_snapshot(self._baseline, self._cur_path())    # not what the photo that failed had
        self.provisional = False
        self.src = self.base = self.base_lc = self.geom = self.analysis = None
        self.src_info, self.meta, self.extras, self.dust_spots = {}, {}, {}, []
        self._settings_path = self._baseline = self._committed = None
        self._undo, self._redo, self._versions = [], [], []
        self._history_unsaved = False
        self._suspend_autosave = True                      # until the next photo is open
        self.prep_token += 1
        self.src_ver += 1
        self.levels = {}
        with self.ctx_lock:
            self.ctx_cache = (None, None)
        self.remember_lbl.setText("")
        self._set_info("")
        self._undo_buttons()
        for b in (self.save_btn, self.pick_btn):
            b.setEnabled(True)

    def _quick_preview(self, path, token):
        """The JPEG the camera stored inside the RAW file, shown (and coloured)
        until the real development is ready a few seconds later."""
        try:
            b = F.raw_preview_bytes(path)
            if not b:
                return
            bgr = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)
            if bgr is None:
                return
            rot = {3: cv2.ROTATE_180, 6: cv2.ROTATE_90_CLOCKWISE, 8: cv2.ROTATE_90_COUNTERCLOCKWISE}.get(
                _tiff_orientation(path))
            if rot is not None:
                bgr = cv2.rotate(bgr, rot)
            img = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            h, w = img.shape[:2]
            s = min(1.0, 900 / max(w, h))
            an = C.to_float(cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA))
            self.bridge.message.emit("provisional", (token, img, an, Path(path).name))
        except Exception as e:
            core.alog(f"Develop: no quick preview for {path}: {e}", "warning")

    def _provisional(self, token, img, an, name):
        if token != self.load_token or not self.loading:
            return                                   # the real photo is already here
        self.provisional = True
        self.src, self.analysis = img, an
        self.base, self.geom, self.dust_spots = None, None, []     # no spot editing on the camera preview
        self.base_lc, self._lc_key = None, None
        self.headroom, self.nlf = 1.0, None
        self.src_ver += 1
        self.levels = {}
        with self.ctx_lock:
            self.ctx_cache = (None, None)
        h, w = img.shape[:2]
        self._set_info(f"{name}  -  camera preview, developing the RAW file...")
        for b in (self.save_btn, self.pick_btn):
            b.setEnabled(False)
        self.canvas.set_photo_size(w, h)
        self.request(True)

    def _loaded(self, token, img, info, an, secs):
        if token != self.load_token:
            return
        was_provisional, self.provisional = self.provisional, False
        for b in (self.save_btn, self.pick_btn):
            b.setEnabled(True)
        old_size = self.canvas.size_img
        self.loading = False
        self.base = info.pop("_base", None)
        self.base_lc = info.pop("_base_lc", None)
        self._lc_key = info.pop("_lc_key", None)
        self.dust_spots = info.pop("_dust", None) or []
        self.meta = info.pop("_meta", None) or {}
        self.extras = info.pop("_extras", None) or {}
        self.nlf = info.pop("_nlf", None)
        self.headroom = float(info.get("headroom", 1.0) or 1.0)
        self.selected_adj = None
        self._update_light_label(info)
        if self.base is None:                       # a video frame
            self.base = img
        if self.base_lc is None:
            self.base_lc = self.base
        self.prep_token += 1                        # anything prepared for the last photo is stale
        self.selected_spot = None
        self._spot_history = []
        self.src, self.src_info, self.analysis = img, info, an
        self._set_geom()
        self._update_spot_label()
        self._update_dust_label()
        self._update_crop_label()
        self._fill_lens_box()
        self._fill_adj_list()
        self._update_lens_label()
        self.dt_ev = float(info.get("dt_ev", 0.0)) if info.get("darktable") else 0.0
        new_photo = str(info.get("path")) != str(self._settings_path)
        if new_photo:                                                # a different photo: start remembering it
            self._settings_path = str(info.get("path"))
            self._smart_failed.clear()
            self._smart_finder = self._object = None
            self.parts_btn.setEnabled(SM.PACK.works_here)
            self._mask_seen()
            if self.canvas.tool is self.object_tool:
                self.canvas.set_tool(None)
            rs = getattr(self, "_restored", None)
            self._baseline = self._snapshot() if not rs else {k: rs.get(k) for k in self._snapshot()}
            self.remember_lbl.setText(f"Opened with your saved settings ({DS.describe(rs)})." if rs else
                                      "Changes to this photo are remembered.")
            self._open_history(rs)
        self._suspend_autosave = False
        if self._late_settings:
            late, self._late_settings = self._late_settings, {}
            QtCore.QTimer.singleShot(0, lambda: self.settings_written(late))
        self.src_ver += 1
        self.levels = {}
        with self.ctx_lock:
            self.ctx_cache = (None, None)
        h, w = img.shape[:2]
        bits = 16 if img.dtype == np.uint16 else 8
        rep = f", {info['repaired']} hot pixels fixed" if info.get("repaired") else ""
        if self.geom is not None:
            bh, bw = self.base.shape[:2]
            rep += f", cropped from {bw} x {bh}"
        if info.get("rotated_from"):
            rep += ", turned upright"
        if info.get("cut_off"):
            rep += ", the file is cut off"
        if info.get("darktable"):
            rep += ", hot pixels fixed, developed by Darktable"
        if info.get("kind") == "video":
            m = info["video"]
            secs_len = int(round(m["seconds"]))
            self._set_info(f"{info['name']}  -  {w} x {h} video, {m['fps']:.0f} fps, "
                                  f"{secs_len // 60}:{secs_len % 60:02d}" +
                                  ("  (cleaned copy)" if info.get("original") else ""))
            self.vid_slider.blockSignals(True)
            self.vid_slider.setRange(0, max(0, m["frames"] - 1))
            self.vid_slider.setValue(info["frame"])
            self.vid_slider.blockSignals(False)
            self._vid_label(info["frame"])
            self._show_trim()
        else:
            self._info_base = (info['name'], bits, rep.replace(f", cropped from {self.base.shape[1]} x {self.base.shape[0]}", ""))
            self._set_info(f"{info['name']}  -  {w} x {h}, {bits}-bit{rep}")
        self._video_mode(info.get("kind") == "video")
        self._show_own_wb()
        if self._toast_next is not None:
            self.toast.say(*self._toast_next)
            self._toast_next = None
        wbtxt = f" with RAW white balance '{self.rawwb_box.currentText()}'" if info.get("raw_wb") else ""
        if info.get("original"):
            wbtxt = f" (the hot-pixel-cleaned copy of {Path(info['original']).name})"
        if any(self.params.get(k) != self._opened_with.get(k) for k in PREPARED):
            self._reprep()                          # a slider was moved while the photo was opening
        if info.get("map_problem"):
            self.status.emit(f"Hot pixels weren't removed: {info['map_problem']}.")
        elif info.get("cut_off"):
            self.status.emit(f"{info['name']} is cut off: part of the photo is missing. Copy it again if you can.")
        else:
            self.status.emit(f"Loaded {info['name']}{wbtxt} in {secs:.1f} s.")
        core.alog(f"Develop: loaded {info['name']} {w}x{h} {bits}-bit in {secs:.1f}s")
        core.save_state({"develop_last": str(info.get("path", ""))})
        keep = getattr(self, "_keep_view", False) or \
            (was_provisional and old_size == (w, h) and not self.canvas.fit_mode)
        self.canvas.set_photo_size(w, h, keep=keep)
        self._keep_view = False
        self.request(True)
        if self._dt_active() and abs(float(self.params.get("exposure", 0)) - self.dt_ev) > 1e-3:
            self.dt_timer.start()                 # exposure moved while Darktable was rendering
        if self._decoded_otherwise():
            self._gamut_reload()                  # changed while the file was being decoded
        else:
            self._noise_follow()
        wanted, self._film_wanted = self._film_wanted, None
        if wanted is not None:
            QtCore.QTimer.singleShot(0, lambda: self.load(wanted[0], fresh=wanted[1]))
        elif new_photo:
            self.ahead_timer.start()
            if self.tool == "crop" and not self.crop_mode and not self.is_video():
                self.toggle_crop(True)
        if self.isVisible() and not isinstance(QtWidgets.QApplication.focusWidget(), QtWidgets.QLineEdit):
            self.canvas.setFocus()

    def _read_ahead(self):
        """The photo is shown and nothing else is going on: decode the one that probably comes next."""
        path = self.film.neighbour()
        if path and self.isVisible() and not self.loading and not self.closing:
            self.prefetch(path)

    def _open_from_film(self, path):
        self.film.show_photo(path)                # marked at once, also while another is being read
        self.load(path)

    def batch_more(self):
        lib = getattr(self.main, "library", None)
        if lib is None:
            return
        if self.src is None:
            QtWidgets.QMessageBox.information(self, "Apply to more photos", "Open a photo first.")
            return
        sel = self._others_selected(lib)
        if sel:
            lib.batch_dialog(sel, mode=BT.CURRENT_ALL)
            return
        self._pick_in_library(lib)
        self.status.emit("Select the photos to give this look (Shift+click, Ctrl+A for all), then "
                         "'Develop selected...' - or come back and press 'Apply to more photos and save...' again.")

    def _others_selected(self, lib):
        """The photos selected in the Library, without the open one."""
        cur = str(Path(self._cur_path()))
        return [e for e in lib._selected()
                if cur not in (str(e["path"]), str(e.get("twin") or ""), *map(str, e.get("outputs") or []))]

    def _pick_in_library(self, lib):
        folder = Path(self._cur_path()).parent
        if folder.is_dir() and not lib.shows_in_album(self._cur_path()):
            lib.open_folder(folder)
        self.main.tabs.setCurrentWidget(lib)

    def paste_more(self):
        """This photo's edit for other photos, without saving them as new files."""
        lib = getattr(self.main, "library", None)
        if lib is None:
            return
        if self.src is None:
            self.status.emit("Open a photo first.")
            return
        self.copy_settings()
        sel = self._others_selected(lib)
        if sel:
            lib.paste_edit(sel)
            return
        self._pick_in_library(lib)
        self.status.emit("Select the photos to give this edit (Shift+click, Ctrl+A for all), then click 'Paste edit...'.")

    def save_dialog(self):
        if self._video_stop is not None:           # the button reads "Stop video export" meanwhile
            if QtWidgets.QMessageBox.question(self, "Video", "Stop saving the video?") == QtWidgets.QMessageBox.Yes:
                self._video_stop.set()
                self.save_btn.setEnabled(False)
                self.status.emit("Stopping the video export...")
            return
        self.flush_settings()
        if self.src is None:
            QtWidgets.QMessageBox.information(self, "Save", "Open a photo first.")
            return
        if self.is_video():
            self._save_video_dialog()
            return
        if not self._noise_settled("Save"):
            return
        fmt = self.fmt_box.currentText()
        ext = SAVE_FORMATS[fmt]
        src = Path(self.src_info["path"])
        look = self._look_slug()
        stem = src.stem[:-6] if src.stem.endswith("_clean") else src.stem
        out = core.load_settings().get("output")
        out_dir = Path(out) / "Color" if out else src.parent
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            out_dir = src.parent
        edge = BT.SIZES.get(self.export_size_box.currentText(), 0) if ext != ".ora" else 0
        opts = self.choices.options() if ext != ".ora" else None
        if opts and EO.problem(opts):
            self.choices.mark_section.set_open(True)
            QtWidgets.QMessageBox.information(self, "Save", EO.problem(opts))
            return
        size = (f"_{edge}px" if edge else "") + EO.suffix(opts)
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save photo with this look",
                                                     str(out_dir / f"{stem}_{look}{size}{ext}"),
                                                     f"{fmt} (*{ext});;All files (*)")
        if not f:
            return
        if Path(f).resolve() == src.resolve():
            QtWidgets.QMessageBox.critical(self, "Save", "Choose a different name - the original is never overwritten.")
            return
        self.save_btn.setEnabled(False)
        self._saving = f
        job = self._save_job()
        job["long_edge"], job["options"] = edge, opts

        def work():
            t0 = time.time()
            try:
                self._write(job, f, src, progress=lambda x: self.bridge.message.emit("save_progress", x))
                lost = job["params"].get("hdr") and Path(f).suffix.lower() not in (".jpg", ".jpeg")
                self.bridge.message.emit("saved", (f, time.time() - t0, lost))
            except Exception as e:
                core.alog(f"Develop: save failed: {e}", "error", exc=True)
                self.bridge.message.emit("save_error", e)
        self.status.emit(f"Saving, long edge {edge} pixels..." if edge else "Saving at full resolution...")
        threading.Thread(target=work, daemon=True).start()

    def print_photo(self):
        if not self._ready_for_history():                  # (it says why)
            return
        if self.is_video():
            self.status.emit("Videos can't be printed.")
            return
        from .printing import Item
        self.flush_settings()
        self.main.printing.open([Item(self._cur_path(), (), self._snapshot())])

    def _set_info(self, text):
        m, bits = self.meta if not self.loading else {}, []
        if m.get("iso"):
            bits.append(f"ISO {int(m['iso'])}")
        if m.get("focal"):
            bits.append(f"{m['focal']:g} mm")
        if m.get("fnumber"):
            bits.append(f"f/{m['fnumber']:g}")
        if m.get("exposure"):
            t = float(m["exposure"])
            bits.append(f"1/{round(1 / t)} s" if t < 0.3 else f"{t:g} s")
        self.info_lbl.setText("   ".join([text, *bits]))

    def _look_slug(self):
        """The look's name for file names; 'edited' when the look is Original but
        something besides white balance / exposure was changed."""
        look = (self.preset_box.currentText().replace("My look: ", "") or self.action_label or "color")
        if look.startswith("Original"):
            cur, base = C.merge_params(self.params), C.merge_params({})
            if self.action_steps or any(cur.get(k) != base.get(k) for k in cur
                                       if k not in PER_PHOTO + ("gamut", "mono_raw", "nr_method")):
                look = "edited"
        return "".join(ch if ch.isalnum() else "_" for ch in look.split(" (")[0]).strip("_")[:30] or "color"

    # ================================================================ saving
    def _save_job(self):
        """Everything a background save needs, copied now (the controls may change meanwhile)."""
        params = self._eff_params(copy.deepcopy(self.params))
        return {"base": self.base, "params": params, "headroom": self.headroom, "meta": dict(self.meta),
                "steps": C.build_steps(params, copy.deepcopy(self.action_steps), self.headroom),
                "action_steps": copy.deepcopy(self.action_steps), "src": self.src_info.get("path"),
                "dust": list(self.dust_spots) if params.get("auto_dust") else [],
                "look": self.preset_box.currentText().replace("My look: ", "") or self.action_label or "look"}

    @staticmethod
    def _write(job, f, src, progress=None):
        """Spots, dust, crop, then the look at full size; saved as f (.ora: layers)."""
        f = Path(f)
        p = job["params"]
        extras = LN.prepare_extras(p, job.get("meta") or {}, job.get("src") or src)
        info = {}
        out = BT.render(job["base"], p, job.get("action_steps") or [], job.get("src") or src,
                        job.get("headroom", 1.0), meta=job.get("meta") or {}, dust=job["dust"],
                        progress=progress, extras=extras, info=info)
        if f.suffix.lower() != ".ora":
            EO.save_photo(f, BT.resize_long(out, job.get("long_edge", 0)), src, job.get("options"),
                          meta=job.get("meta") or None, hdr=info.get("hdr"))
            if job.get("legend", True):
                BT.save_legends(f, info)
            return
        stages = {}
        work = C.prepare(job["base"], p, job["dust"], extras, stages)
        p, steps = info["params"], info["steps"]
        ctx = C.measure(steps, analysis_of(work), work.shape[1],
                        C.mask_context(p, job["base"].shape[1], job["base"].shape[0], extras.get("focal35")))
        if p.get("nr_lum") or p.get("nr_color"):
            ctx["nlf"] = LN.noise_model(stages.get("lens", work), job.get("meta") or {})
        before = C.run_steps(C.to_float(work), C.build_steps(C.default_params(), [], job.get("headroom", 1.0)),
                             {"scale": 1.0, "full_width": work.shape[1]})
        layers = [(f"Unveil - {job['look']}", out, True),
                  ("Before the look (spots removed, cropped)", before, False)]
        spots = spots_in_result(p, job["base"].shape[1], job["base"].shape[0], job["dust"], extras.get("focal35"))
        if spots:
            plain = C.prepare(job["base"], dict(p, spots=[]), [], extras)
            layers.append(("Without spot and dust removal", C.render_full(plain, steps, ctx), False))
            layers.append(("Removed spots (Layer > Transparency > Alpha to Selection)",
                           R.spot_mask(out.shape[1], out.shape[0], spots), False))
        R.save_ora(f, layers, merged=out)

    # ================================================================ prepared photo
    def _reprep(self):
        """Redo spots / dust / crop on the developed photo (in the background)."""
        self.prep_timer.stop()
        if self.base is None or self.loading or self.provisional or self.is_video():
            return
        self.prep_token += 1
        token = self.prep_token
        base = self.base
        p = copy.deepcopy(self.params)
        dust = list(self.dust_spots) if p.get("auto_dust") else []
        if self.crop_mode:
            p["crop"] = [0, 0, 1, 1]
        self.autosave_timer.start()
        meta = dict(self.meta)
        path = self.src_info.get("path")
        key = lens_key(p, self.dust_spots, LN.flat_now(p, meta, path))
        # same camera settings: the lens-corrected photo and its noise model are kept,
        # only spots and straighten / crop are redone
        cached = (self.base_lc, self.nlf) if (key == self._lc_key and self.base_lc is not None
                                              and self.base_lc.shape == base.shape) else None

        def work():
            if token != self.prep_token:
                return                                   # a newer change is on its way
            try:
                extras = LN.prepare_extras(p, meta, path)
                stages = {}
                if cached is not None:
                    lc, nlf = cached
                    img = C.prepare(base, p, dust, extras, stages, lens_stage=lc)
                else:
                    img = C.prepare(base, p, dust, extras, stages)
                    lc = stages.get("lens", base)
                    nlf = LN.noise_model(lc, meta)
                if token != self.prep_token:
                    return
                self.bridge.message.emit("prepared", (token, base, img, analysis_of(img), extras, nlf, lc, key))
            except Exception as e:
                core.alog(f"Develop: spots/crop failed: {e}", "error", exc=True)
                self.bridge.message.emit("render_error", e)
        self._submit_prep(work)

    def _submit_prep(self, fn):
        """Run spots / crop jobs on one background thread, newest only (a job that
        was replaced before it started is skipped)."""
        with self._prep_lock:
            self._prep_next = fn
            if self._prep_busy:
                return
            self._prep_busy = True

        def loop():
            while True:
                with self._prep_lock:
                    job, self._prep_next = self._prep_next, None
                    if job is None:
                        self._prep_busy = False
                        return
                job()
        threading.Thread(target=loop, daemon=True, name="develop-prepare").start()

    def _prepared(self, token, base, img, an, extras=None, nlf=None, base_lc=None, lc_key=None):
        if token != self.prep_token or base is not self.base:
            return
        self.extras, self.nlf = extras or {}, nlf
        if self.fill_tool.busy:
            self.fill_tool.busy = None
            self.status.emit("Filled. Not right? Try another filling, or paint over what is left.")
        self.base_lc = base_lc if base_lc is not None else base
        self._lc_key = lc_key
        self._update_lens_label()
        old = self.canvas.size_img
        self.src, self.analysis = img, an
        self.src_ver += 1
        self.levels = {}
        with self.ctx_lock:
            self.ctx_cache = (None, None)
        self._set_geom()
        h, w = img.shape[:2]
        self.canvas.set_photo_size(w, h, keep=(old == (w, h)))
        self._update_crop_label()
        ib = getattr(self, "_info_base", None)
        if ib:
            name, bits, rep = ib
            bh, bw = self.base.shape[:2]
            crop = f", cropped from {bw} x {bh}" if self.geom is not None and not self.crop_mode else ""
            self._set_info(f"{name}  -  {w} x {h}, {bits}-bit{rep}{crop}")
        self.request(True)

    @staticmethod
    def _visualize(part, width_scaled):
        """Strong black-and-white local contrast: dust and specks stand out."""
        f = C.to_float(part)
        lum = cv2.GaussianBlur(f.mean(2), (0, 0), 0.8)            # tame the grain a little
        sig = max(1.5, 0.003 * width_scaled)
        bg = cv2.GaussianBlur(lum, (0, 0), sig)
        v = np.clip(0.5 + 5.0 * (lum / np.maximum(bg, 1e-3) - 1), 0, 1).astype(np.float32)
        return np.repeat(v[..., None], 3, axis=2)

    def _histogram(self, r):
        an, src = r.get("an"), r.get("src")
        if an is None or src is None:
            return
        hr = r.get("headroom", 1.0)
        steps = C.build_steps(C.default_params(), [], hr) if r["original"] else C.build_steps(r["params"], r["steps"], hr)
        key = (r["ver"], json.dumps(steps, sort_keys=True, default=str))
        if key == self._hist_key:
            return
        self._hist_key = key
        ctx = self._ctx(steps) if steps else {}
        ctx.update(r.get("maskctx") or {})
        w = src.shape[1]
        out = C.run_steps(an, steps, dict(ctx, scale=an.shape[1] / max(w, 1), full_width=w, full_height=src.shape[0], origin=(0, 0))) \
            if steps else an
        self.bridge.message.emit("hist", DTL.histogram(out))

    # ================================================================ rendering
    def _ctx(self, steps):
        key = json.dumps(C.measured_part(steps), sort_keys=True, default=str)
        with self.ctx_lock:
            if self.ctx_cache[0] == key:
                return dict(self.ctx_cache[1])
        ctx = C.measure(steps, self.analysis, self.src.shape[1], self._mask_ctx()) \
            if self.analysis is not None else {}
        with self.ctx_lock:
            self.ctx_cache = (key, ctx)
        return dict(ctx)

    def request(self, full=True):
        """Ask for a new preview. While something is moving the preview is drawn
        at half resolution (or coarser on slow looks, see _adapt_quick); the full one
        follows when it stops."""
        if self.src is None:
            return
        if full:
            self._follow_swap()
            if self.params.get("local"):
                self._find_waiting()
        z, ox, oy, cw, ch = self.canvas.view()
        _, params, steps = self._trying or (None, self.params, self.action_steps)
        with self.req_lock:
            self.req = {"params": self._eff_params(copy.deepcopy(params)), "steps": copy.deepcopy(steps),
                        "clip": self.clip_chk.isChecked(),
                        "zoom": z, "ox": ox, "oy": oy, "cw": cw, "ch": ch, "quick": not full,
                        "original": self.orig_chk.isChecked(), "src": self.src, "ver": self.src_ver,
                        "split": self.split_chk.isChecked() and not self.crop_mode, "outclip": self.hist.show_clip,
                        "visualize": self.vis_chk.isChecked(), "an": self.analysis,
                        "hdr_show": self.hdr_show_chk.isChecked(),
                        "headroom": self.headroom, "nlf": self.nlf, "maskctx": self._mask_ctx(),
                        "mask_show": self._mask_shown(), "masks_all": self._all_shown(), "doubts": self._doubts_shown(), "mask_index": self.selected_adj or 0,
                        "skin_show": self.skin_show_chk.isChecked()}
        self.req_event.set()
        if not full:
            self.full_timer.start()
        if not self._suspend_autosave and self._trying is None:
            self.autosave_timer.start()
            self.undo_timer.start()
            if full and self.tool == "look":
                self.looks_timer.start()

    def _level(self, src, z):
        """The photo scaled to zoom z (< 1), cached via a power-of-two pyramid."""
        if self.levels.get("_src") is not src:
            self.levels = {"_src": src}
        key = round(z, 4)
        lv = self.levels.get(key)
        if lv is None:
            h, w = src.shape[:2]
            base, bz = src, 1.0
            for pz in (0.5, 0.25, 0.125, 0.0625):
                if pz < z:
                    break
                pk = ("pyr", pz)
                if pk not in self.levels:
                    prev = self.levels.get(("pyr", pz * 2), src) if pz < 0.5 else src
                    self.levels[pk] = cv2.resize(prev, (max(1, int(round(w * pz))), max(1, int(round(h * pz)))),
                                                 interpolation=cv2.INTER_AREA)
                base, bz = self.levels[pk], pz
            lv = cv2.resize(base, (max(1, int(round(w * z))), max(1, int(round(h * z)))),
                            interpolation=cv2.INTER_AREA) if abs(bz - z) > 1e-6 else base
            exact = [k for k in self.levels if isinstance(k, float)]
            if len(exact) > 3:
                for k in exact:
                    del self.levels[k]
            self.levels[key] = lv
        return lv

    def _render(self, r):
        src = r["src"]
        h, w = src.shape[:2]
        z, cw, ch = r["zoom"], r["cw"], r["ch"]
        hr = r.get("headroom", 1.0)
        before_steps = C.build_steps(C.default_params(), [], hr)        # the photo as developed, no look
        steps = before_steps if r["original"] else C.build_steps(r["params"], r["steps"], hr)
        ctx = self._ctx(steps) if steps else {}
        ctx.update(r.get("maskctx") or {})
        if r.get("nlf"):
            ctx["nlf"] = r["nlf"]
        q = self._quick_q if r["quick"] and min(cw, ch) > 300 else 1
        scale = min(z, 1.0) / q
        x0, y0 = r["ox"], r["oy"]
        vw, vh = min(w, cw / z), min(h, ch / z)
        margin_s = C.step_margin(steps, w, scale) if steps else 0
        if z < 1 or q > 1:
            lv = self._level(src, scale) if scale < 1 else src
            sx0, sy0 = int(x0 * scale), int(y0 * scale)
            sx1, sy1 = int(np.ceil((x0 + vw) * scale)), int(np.ceil((y0 + vh) * scale))
        else:
            lv = src
            sx0, sy0 = int(x0), int(y0)
            sx1, sy1 = int(np.ceil(x0 + vw)), int(np.ceil(y0 + vh))
        Hh, Ww = lv.shape[:2]
        sx1, sy1 = min(sx1, Ww), min(sy1, Hh)
        a0, b0 = max(0, sx0 - margin_s), max(0, sy0 - margin_s)
        a1, b1 = min(Ww, sx1 + margin_s), min(Hh, sy1 + margin_s)
        ctx.update(scale=scale, full_width=w, full_height=h, origin=(a0, b0))
        if r.get("visualize"):
            out = self._visualize(lv[b0:b1, a0:a1], w * scale)
        elif steps:
            out = self._run_cached(lv, (b0, b1, a0, a1), steps, ctx,
                                   key=(r["ver"], round(scale, 6), a0, b0, a1, b1), slot=q)
        else:
            out = C.to_float(lv[b0:b1, a0:a1])
        out = out[sy0 - b0:sy0 - b0 + (sy1 - sy0), sx0 - a0:sx0 - a0 + (sx1 - sx0)]
        gain = None
        if r.get("hdr_show") and r["params"].get("hdr") and not (r["original"] or r.get("visualize") or r.get("clip")):
            above = HD.above_white(lv[b0:b1, a0:a1], r["params"], hr, w, scale)
            gain = HD.stops(out, above[sy0 - b0:sy1 - b0, sx0 - a0:sx1 - a0], r["params"])
        dw, dh = max(1, int(round(vw * z))), max(1, int(round(vh * z)))
        interp = cv2.INTER_NEAREST if z >= 2 and q == 1 else cv2.INTER_LINEAR
        if out.shape[1] != dw or out.shape[0] != dh:
            out = cv2.resize(out, (dw, dh), interpolation=interp)
        if r.get("outclip") and steps and not r.get("visualize"):
            hi = (out >= 0.998).any(axis=2)
            lo = (out <= 0.002).all(axis=2)
            out = out.copy()
            out[hi] = (1.0, 0.15, 0.15)
            out[lo] = (0.15, 0.35, 1.0)

        def mask_of(a, index):
            """Where a mask works on what is in view."""
            import ir_areas
            import ir_tone as T
            mctx = dict(ctx, origin=(sx0, sy0))
            if (a.get("range") or {}).get("channel", "none") in (None, "none"):       # it doesn't depend on the colours
                return T.mask_preview(a, np.zeros((sy1 - sy0, sx1 - sx0, 3), np.float32), mctx)
            pre = C.to_float(lv[b0:b1, a0:a1])
            own = (a.get("look") or {}).get("name")
            at = next((i for i, st in enumerate(steps) if st.get("op") == ("areas" if own else "local")), len(steps))
            if not r["original"]:
                pre = self._run_range(pre, steps, ctx, 0, at)
            if own and at < len(steps):
                pre = ir_areas.base(pre, steps[at], ctx, at)
            elif index and not own:
                pre = T.op_local(pre, [b for b in (r["params"].get("local") or [])[:index] if b.get("on", True)], ctx)
            return T.mask_preview(a, pre[sy0 - b0:sy1 - b0, sx0 - a0:sx1 - a0], mctx)

        if r.get("masks_all") and not r.get("visualize"):
            out = self._masks_over(out, [(a, mask_of(a, i)) for i, a in r["masks_all"]])
        elif r.get("mask_show") and not r.get("visualize"):
            out = self._red_over(out, mask_of(r["mask_show"], r.get("mask_index", 0)))
        if r.get("doubts") and not r.get("visualize"):
            out = self._stripes_over(out, r["doubts"], dict(ctx, origin=(sx0, sy0)), (sy1 - sy0, sx1 - sx0))
        fi = next((i for i, st in enumerate(steps) if st.get("op") == "foliage"), None)
        if r.get("skin_show") and fi is not None and not r.get("visualize"):
            pre = self._run_range(C.to_float(lv[b0:b1, a0:a1]), steps, ctx, 0, fi)
            m = C.skin_shown(pre, steps[fi], ctx)
            out = self._red_over(out, m[sy0 - b0:sy0 - b0 + (sy1 - sy0), sx0 - a0:sx0 - a0 + (sx1 - sx0)])
        part = lv[sy0:sy1, sx0:sx1]

        def finish(img):
            v = (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)
            return self._clip_overlay(v, part, dw, dh, hr) if r.get("clip") else v
        rgb = finish(out)
        if gain is not None:
            if gain.shape != (dh, dw):
                gain = cv2.resize(gain, (dw, dh), interpolation=interp)
            rgb = HD.overlay(rgb, gain, r["params"]["hdr_peak"])
        if r.get("split") and not r.get("visualize"):        # the canvas shows it left of its divider
            key = (r["ver"], round(scale, 6), sx0, sy0, sx1, sy1, dw, dh, hr, bool(r.get("clip")))
            if self._before_cache[0] != key:
                before = C.run_steps(C.to_float(part), before_steps, dict(ctx, origin=(sx0, sy0)))
                if before.shape[1] != dw or before.shape[0] != dh:
                    before = cv2.resize(before, (dw, dh), interpolation=interp)
                self._before_cache = (key, finish(before))
            r["before"] = self._before_cache[1]
        dx, dy = max(0, (cw - dw) // 2), max(0, (ch - dh) // 2)
        return rgb, dx, dy

    @staticmethod
    def _masks_over(out, masks):
        """The view with every mask in a colour of its own."""
        import colorsys
        h, w = out.shape[:2]
        grey = out @ np.float32([0.299, 0.587, 0.114])
        for i, (a, m) in enumerate(masks):
            kind = next((s.get("kind") for s in a.get("shapes") or [] if s.get("type") == "smart"), None)
            col = PART_COLOURS.get(kind) or colorsys.hsv_to_rgb((0.08 + 0.381966 * i) % 1, 0.7, 0.95)
            if m.shape != (h, w):
                m = cv2.resize(m, (w, h), interpolation=cv2.INTER_LINEAR)
            tinted = np.float32(col) * (0.3 + 0.7 * grey[..., None])
            out = out + (tinted - out) * (0.8 * m[..., None])
        return out.astype(np.float32)

    @staticmethod
    def _stripes_over(out, places, ctx, size):
        """The view with orange stripes on the doubtful places of the masks (see smart_masks.places)."""
        import ir_tone as T
        h, w = out.shape[:2]
        empty, m = np.zeros((*size, 3), np.float32), np.zeros(size, np.float32)
        for pair in places:
            m = np.maximum(m, np.minimum(*(T.mask_preview({"shapes": s}, empty, ctx) for s in pair)))
        if m.shape != (h, w):
            m = cv2.resize(m, (w, h), interpolation=cv2.INTER_LINEAR)
        y, x = np.ogrid[:h, :w]
        m = (m > 0.5) * np.clip(2.5 - np.abs((x + y) % 14 - 7.0), 0, 1).astype(np.float32)
        return out + (np.float32([1, 0.55, 0.05]) - out) * (0.9 * m[..., None])

    @staticmethod
    def _red_over(out, m):
        """The view with a mask (0..1) shown on it in red."""
        h, w = out.shape[:2]
        if m.shape != (h, w):
            m = cv2.resize(m, (w, h), interpolation=cv2.INTER_LINEAR)
        return out * (1 - 0.55 * m[..., None]) + np.array([1.0, 0.1, 0.1], np.float32) * (0.55 * m[..., None])

    @staticmethod
    def _clip_overlay(rgb, src_part, dw, dh, headroom=1.0):
        """Dim the view and paint clipped source pixels: each clipped channel in its
        own colour (all three: white); pure black (all channels at 0) dark blue."""
        s = C.to_float(src_part)
        if s.shape[1] != dw or s.shape[0] != dh:
            s = cv2.resize(s, (dw, dh), interpolation=cv2.INTER_NEAREST)
        hi = s >= 0.996 / headroom
        lo = (s <= 0.002).all(axis=2)
        anyhi = hi.any(axis=2)
        out = (rgb.astype(np.float32) * 0.35).astype(np.uint8)
        out[anyhi] = (hi[anyhi] * 255).astype(np.uint8)
        out[lo] = (0, 0, 140)
        return out

    # --- preview cache: the result part-way through the recipe is kept, so moving
    # a slider late in the recipe (tone, colour ranges, effects) only re-runs the
    # steps from there on. Only the render thread uses it.
    @staticmethod
    def _run_range(out, steps, ctx, lo, hi):
        """C.run_steps for steps[lo:hi], keeping the steps' real positions (automatic
        steps look up their measured values by position); big views in bands on
        several cores."""
        return C.run_steps_banded(out, steps, ctx, lo, hi)

    @staticmethod
    def _snap(steps, ctx, d):
        """Move a split point back so it never falls inside a run of per-pixel steps
        (those are folded into one lookup table; splitting one would change the
        result slightly, so preview and saved photo would no longer match)."""
        while d > 0 and C._is_pointwise(steps[d - 1], ctx, d - 1):
            d -= 1
        return d

    def _run_cached(self, lv, box, steps, ctx, key, slot):
        b0, b1, a0, a1 = box
        sj = [json.dumps(s, sort_keys=True, default=str) for s in steps]
        cache = self._pcache.get(slot)
        start, out = 0, None
        d = len(steps)
        if cache and cache["key"] == key:
            old = cache["sj"]
            d = next((i for i, (x, y) in enumerate(zip(sj, old)) if x != y), min(len(sj), len(old)))
            if cache["k"] <= d:
                start, out = cache["k"], cache["img"]
        d = self._snap(steps, ctx, d)
        if out is None or start > d:
            start, out = 0, np.ascontiguousarray(C.to_float(lv[b0:b1, a0:a1]), np.float32)
        if start < d:
            out = self._run_range(out.copy(), steps, ctx, start, d)
        self._pcache[slot] = {"key": key, "sj": sj, "k": d, "img": out}
        if d >= len(steps):
            return out.copy()
        return self._run_range(out.copy(), steps, ctx, d, len(steps))

    QUICK_SLOW = 0.10                       # seconds per frame while dragging: coarser above this

    def _adapt_quick(self, secs):
        """Keep dragging smooth on any photo, look and screen: when the quick previews take
        too long draw them coarser (up to 1/4 size), when they're quick go back finer
        (down to 1/2). The full preview follows as soon as the slider stops either way."""
        if secs > self.QUICK_SLOW and self._quick_q < 4:
            self._quick_q += 1
        elif self._quick_q > 2 and secs * (self._quick_q / (self._quick_q - 1)) ** 2 < self.QUICK_SLOW * 0.6:
            self._quick_q -= 1              # (the finer size would still be well under the limit)

    def _render_loop(self):
        while not self.closing:
            self.req_event.wait(0.5)
            if self.closing:
                return
            with self.req_lock:
                r, self.req = self.req, None
                self.req_event.clear()
            if r is None:
                continue
            try:
                t0 = time.time()
                rgb, dx, dy = self._render(r)
                secs = time.time() - t0
                if r["quick"]:
                    self._adapt_quick(secs)
                before = np_to_qimage(r["before"]) if r.get("before") is not None else None
                self.bridge.message.emit("frame", (np_to_qimage(rgb), dx, dy, r["quick"], secs, before))
                if not r["quick"]:
                    self._histogram(r)
            except Exception as e:
                core.alog(f"Develop preview failed: {e}", "error", exc=True)
                self.bridge.message.emit("render_error", e)

    # what a background thread sends when it is done -> the method that takes it
    ANSWERS = {"loaded": "_loaded", "load_error": "_load_failed", "provisional": "_provisional",
               "prepared": "_prepared", "measured": "_measured", "hotspot": "_hotspot_done", "blemishes": "_blemishes_done",
               "flat_done": "_flat_done", "dustmap": "_dustmap_done", "video_frame": "_show_video_frame",
               "video_saved": "_video_saved", "hdr_view": "_open_hdr_view",
               "smart": "_smart_done", "noise_progress": "_noise_progress",
               "noise_done": "_noise_done"}

    def _on_message(self, kind, payload):
        if kind in self.ANSWERS:
            getattr(self, self.ANSWERS[kind])(*payload)
            return
        if kind in ("frame", "hist") and self.src is None:
            return                                       # drawn late: that photo has been closed
        if kind == "frame":
            img, dx, dy, quick, secs, before = payload
            self.canvas.show_frame(img, dx, dy, before)
            if not quick:
                self.zoom_lbl.setText(f"{self.canvas.zoom * 100:.0f}%")
                self.zoom_lbl.setToolTip(f"Zoom. The preview took {secs * 1000:.0f} ms.")
                if self.tool == "export":                # another photo, or its edit changed
                    self.choices.new_photo()
        elif kind == "look_thumb":
            token, name, img = payload
            if token == self._looks_token:
                self.looks.set_thumb(name, img)
                self.mask_looks.set_thumb(name, img)
        elif kind == "hist":
            self.hist.set_data(*payload)
        elif kind == "dust_progress":
            i, n, name = payload
            self.status.emit(f"Making the dust map... photo {min(i + 1, n)} of {n} {name}")
        elif kind == "dust_spots":
            path, spots = payload
            if str(path) == str(self.src_info.get("path")):
                self.dust_spots = spots
                self._update_dust_label()
                if self.params.get("auto_dust"):
                    self._reprep()
        elif kind == "video_progress":
            d, n, t0 = payload
            el = time.time() - t0
            left = el / max(d, 1) * (n - d)
            self.status.emit(f"Saving the video... {d} of {n} frames ({d / max(n, 1) * 100:.0f}%), "
                             f"about {left / 60:.0f} min {left % 60:.0f} s left")
        elif kind == "save_progress":
            self.status.emit(f"Saving... {payload * 100:.0f}%")
        elif kind == "saved":
            f, secs, lost = payload
            self._saving = None
            self.save_btn.setEnabled(True)
            self.status.emit(f"Saved {Path(f).name} ({secs:.1f} s) in {Path(f).parent}" +
                             (". Only JPEG files keep the HDR." if lost else ""))
            core.alog(f"Develop: saved {f} in {secs:.1f}s")
        elif kind == "to_gimp":
            self._saving = None
            self.gimp_btn.setEnabled(True)
            self.main.send_to_gimp([payload])
        elif kind == "save_error":
            self._saving = None
            self.save_btn.setEnabled(True)
            self.gimp_btn.setEnabled(True)
            self.status.emit(f"Saving failed: {plain_reason(payload)}.")
        elif kind == "render_error":
            self.status.emit(f"Preview problem: {plain_reason(payload)} - details in the log.")

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self.canvas.picking:
            self._end_pick()
            return
        if e.key() == Qt.Key_Escape and (self.crop_mode or self.canvas.tool is not None):
            if self.crop_mode:
                self.toggle_crop(False)
            elif self.canvas.tool in (self.mask_tool, self.object_tool):
                self.mask_tool.adding = None
                self.canvas.set_tool(None)
            elif self.canvas.tool is self.brush_tool:
                self.toggle_brush_tool(False)
            elif self.canvas.tool is self.skin_tool:
                self.toggle_skin_paint(False)
            else:
                self.toggle_spot_tool(False)
            return
        do = SC.find(key_text(e), "develop", "photo")
        if do == "develop.original":
            self._hold_original(e)
        elif not do or (e.isAutoRepeat() and do not in REPEATS) or not self.run_action(do):
            super().keyPressEvent(e)

    def run_action(self, do):
        """Do one of Develop's or the Zoom shortcuts; False if it isn't one, or can't be done now."""
        act = {"look": lambda: self.show_tool("look"), "adjust": lambda: self.show_tool("adjust"),
               "crop": lambda: self.show_tool("crop"), "retouch": lambda: self.show_tool("retouch"),
               "masks": lambda: self.show_tool("masks"), "history": lambda: self.show_tool("history"),
               "export": lambda: self.show_tool("export"), "print": self.print_photo, "undo": self.undo, "redo": self.redo,
               "copy": self.copy_settings, "paste": self.paste_settings, "pick": self.toggle_pick,
               "split": self.split_chk.toggle, "clipping": self.clip_chk.toggle, "full_screen": self.view_large,
               "previous": lambda: self.film.step(-1), "next": lambda: self.film.step(1), "filmstrip": self.film.toggle,
               "split_left": lambda: self.canvas.set_divider(self.canvas.divider - 0.02),
               "split_right": lambda: self.canvas.set_divider(self.canvas.divider + 0.02),
               }.get(do.partition(".")[2])
        if do in ("develop.split_left", "develop.split_right") and self.canvas.before is None:
            act = None
        if do.startswith("photo."):
            return self.canvas.zoom_key(do)
        if act is None:
            return False
        act()
        return True

    def _hold_original(self, e):
        """The photo before colouring until this key is let go."""
        if not e.isAutoRepeat():
            self._held_key = e.key()
            self.orig_chk.setChecked(True)

    def keyReleaseEvent(self, e):
        if self._held_key is not None and e.key() == self._held_key and not e.isAutoRepeat():
            self._held_key = None
            self.orig_chk.setChecked(False)
        else:
            super().keyReleaseEvent(e)

    def close(self):
        if self._dust_stop is not None:
            self._dust_stop.set()
        self._noise_stop()
        self.flush_settings()
        self.closing = True
        if self.hdr_view is not None:
            self.hdr_view.close()
        self.film.close_strip()
        self.req_event.set()
