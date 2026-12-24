"""Develop tab: open a photo, colour it (filter looks, white balance, channel
swap/mixer, Photoshop actions, tone, colour ranges, effects) with a live
full-resolution preview, and save the result. All image work is in ir_color.py,
shared with the old Color tab, so a look renders the same in both programs.

RAW photos can be developed by Unveil itself (fast) or by Darktable
(darktable-cli, no window): Unveil hands it a hot-pixel-cleaned DNG and Darktable
does exposure and highlight recovery at the raw stage; the colouring then runs
on its 16-bit result. See darktable.py."""
from __future__ import annotations

import copy
import json
import math
import os
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import core
from . import darktable as DT
from . import develop_store as DS
from . import edit_history as EH
from . import export_opts as EO
from . import library as LB
from . import shortcuts as SC
from . import video as V
from . import develop_tools as DTL
from . import dustmap as DM
from . import lenses as LN
from .core import C, F, H, R
from ir_files import plain_reason
from . import batch as BT
from .develop_panels import Filmstrip, LookBrowser, PasteDialog, ToolStrip
from .export_panel import ExportChoices
from .grade_widgets import ColorWheel, CurveEditor, Swatch
from .widgets import (Section, SliderRow, FillSlider, Bridge, ElideLabel, PhotoCanvas, Toast, WrapBar, accent, button, choose_wb,
                      even, flat,
                      hbox, hint, key_text, np_to_qimage, photo_hub, scroll_panel, set_tip, title, tool_button, COLORS)

Qt = QtCore.Qt

SWAPS = [("Red <> Blue", C.SWAP_RB), ("Red <> Green", [[0, 100, 0], [100, 0, 0], [0, 0, 100]]),
         ("Green <> Blue", [[100, 0, 0], [0, 0, 100], [0, 100, 0]]),
         ("R>G>B>R", [[0, 100, 0], [0, 0, 100], [100, 0, 0]]),
         ("R>B>G>R", [[0, 0, 100], [100, 0, 0], [0, 100, 0]]),
         ("No swap", [[100, 0, 0], [0, 100, 0], [0, 0, 100]])]
PANEL_MIN = 300                  # the settings on the right are at least this wide
SAVE_FORMATS = {"TIFF (16-bit)": ".tif", "JPEG": ".jpg", "PNG (16-bit)": ".png",
                "Layers for GIMP / Krita (.ora)": ".ora"}
RETOUCH = ("spots", "spots_ref", "angle", "crop", "aspect", "persp_v", "persp_h", "local",
           "skin", "skin_amount", "skin_size")          # this photo's own
PER_PHOTO = ("wb", "wb_axes", "temp", "tint", "exposure") + RETOUCH          # kept when a look is applied
LOOK_DETAIL = ("defringe", "defringe_radius", "nr_lum", "nr_color", "sharpen", "sharpen_radius", "sharpen_mask", "clarity", "texture", "dehaze",
               "tone_curve", "tm_contrast", "tm_white_ev", "tm_preserve", "teq", "teq_smooth", "teq_detail")
CAMERA = ("auto_dust", "lens_on", "lens_name", "lens_dist", "lens_tca", "lens_vig", "flat", "flat_strength",
          "hot_size", "hot_bright", "hot_blue", "hot_green", "mono_raw", "gamut")
DETAIL = LOOK_DETAIL + CAMERA


def lens_key(params, dust):
    """What the lens-corrected stage (dust, flat field, lens) depends on besides the photo."""
    p = params or {}
    return json.dumps([[p.get(k) for k in CAMERA],
                       [[float(v) for v in d] for d in dust] if p.get("auto_dust") else []], default=str)
# applying a look keeps the photo's own settings and its camera / lens settings; detail and tone
# settings are kept only when the look doesn't have its own (built-in looks don't)
KEEP_ON_LOOK = PER_PHOTO + DETAIL
ASPECTS = {"Original": "orig", "Free": None, "1:1": 1.0, "3:2": 1.5, "2:3": 2 / 3, "4:3": 4 / 3, "3:4": 0.75,
           "5:4": 1.25, "4:5": 0.8, "16:9": 16 / 9, "9:16": 9 / 16, "2:1": 2.0}
SPOT_KINDS = {"Heal": "heal", "Clone": "clone", "Dust shadow": "dust"}
TONE_CURVES = {"Clip (as before)": "clip", "Sigmoid (darktable-style)": "sigmoid", "Soft highlights": "soft"}
RANGE_CHANNELS = {"No colour range": "none", "Brightness": "lum", "Red channel": "r", "Green channel": "g",
                  "Blue channel": "b", "Hue": "hue", "Saturation": "sat"}
ADJ_SLIDERS = [("Exposure", "exposure", -3, 3, "{:+.2f} EV", 0.01), ("Contrast", "contrast", -100, 100, "{:+.0f}", None),
               ("Highlights", "highlights", -100, 100, "{:+.0f}", None), ("Shadows", "shadows", -100, 100, "{:+.0f}", None),
               ("Saturation", "saturation", -100, 100, "{:+.0f}", None), ("Hue", "hue", -180, 180, "{:+.0f}°", None),
               ("Temperature", "temp", -100, 100, "{:+.0f}", None), ("Tint", "tint", -100, 100, "{:+.0f}", None),
               ("Clarity", "clarity", -100, 100, "{:+.0f}", None), ("Dehaze", "dehaze", -100, 100, "{:+.0f}", None),
               ("Sharpness", "sharpness", 0, 150, "{:.0f}", None)]
ANALYSIS_SIZE = 900
TOOLS = [("look", "Look", "Infrared looks and Photoshop actions"),
         ("adjust", "Adjust", "White balance, channel swap, tone, colour, effects and detail"),
         ("crop", "Crop", "Crop, straighten and lens correction"),
         ("retouch", "Retouch", "Remove spots, sensor dust and infrared hotspots"),
         ("masks", "Masks", "Adjust only part of the photo"),
         ("history", "History", "Saved versions of this photo's edit, and every step you took"),
         ("export", "Export", "Save the photo, or give its edit to others")]
TITLES = {"look": "Look", "adjust": "Adjust", "crop": "Crop", "retouch": "Retouch", "masks": "Masks",
          "history": "History", "export": "Export"}
TRACKS = {"temp": ("#3f78d8", "#6a6c72", "#dcb838"), "tint": ("#3fa050", "#6a6c72", "#c04cb8"),
          "shadow_tone": ("#3f78d8", "#6a6c72", "#dcb838"), "highlight_tone": ("#3f78d8", "#6a6c72", "#dcb838")}
UNDO_STEPS = 100
REPEATS = {f"develop.{x}" for x in ("previous", "next", "split_left", "split_right", "undo", "redo", "original")} \
    | {"photo.zoom_in", "photo.zoom_out"}        # shortcuts that go on while the key is held down
LOOK_THUMB = 260                                 # long side of the look thumbnails, pixels
PREPARED = ("spots", "spots_ref", "angle", "crop", "persp_v", "persp_h") + CAMERA[:-2]   # settings _reprep applies


class FillBrush:
    """The brush of Fill an area, for develop_tools.FillTool."""

    def __init__(self, tab):
        self.tab = tab
        self.undo, self.redo = tab.undo, tab.redo

    def brush_radius_view(self):
        return self.tab.brush_radius_view(self.tab.fill_size_row)

    def brush_softness(self):
        return 0.0

    def brush_erase(self):
        return False

    def brush_size_change(self, f):
        row = self.tab.fill_size_row
        row.set_value(min(20.0, max(0.1, float(row.value()) * f)))
        core.save_state({"fill_size": float(row.value())})
        self.tab.canvas.update()

    def brush_stroke_done(self, pts, _erase):
        self.tab.add_fill(pts)


def analysis_of(img):
    """The small copy automatic steps (Auto Levels, dehaze...) measure on."""
    h, w = img.shape[:2]
    s = min(1.0, ANALYSIS_SIZE / max(w, h))
    return C.to_float(cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA))


def _tip(row, text):
    for wdg in row.widgets()[:2]:
        set_tip(wdg, text + "\n\nDouble-click to reset.")
    return row
GRADE_ZONES = {"shadows": "Shadows", "mid": "Midtones", "high": "Highlights", "all": "Everything"}
CURVE_NAMES = {"rgb": "All", "r": "Red", "g": "Green", "b": "Blue"}
POINT_SLIDERS = (("Range", "range", 1, 100, "{:.0f}"), ("Hue", "hue", -180, 180, "{:+.0f}°"),
                 ("Saturation", "sat", -100, 100, "{:+.0f}"), ("Lightness", "light", -100, 100, "{:+.0f}"))
MOST_POINTS = 8
RAW_ENGINES = {"Unveil (fast)": "unveil", "Darktable": "darktable"}
DT_BASE_EV = 1.0          # Darktable's plain render is ~1 stop darker than Unveil's (measured on D90 NEFs)


def _tiff_orientation(path):
    """EXIF Orientation (1-8) of a raw file, or 1."""
    return F.raw_orientation(path)


def _get(params, key):
    v = params
    for part in key.split("."):
        v = v[int(part)] if isinstance(v, list) else v[part]
    return v


def _set(params, key, x):
    parts = key.split(".")
    v = params
    for part in parts[:-1]:
        v = v[int(part)] if isinstance(v, list) else v[part]
    last = parts[-1]
    if isinstance(v, list):
        v[int(last)] = x
    else:
        v[last] = x


def spots_in_result(p, W, H_, dust=(), focal35=None):
    """Where spots were removed, on the saved (straightened, cropped) photo: [(x, y, r)]."""
    ref = p.get("spots_ref") or (W, H_)
    same = R.place(0, 0, ref, W, H_) is not None
    pts = []
    for sp in (p.get("spots") or []) if same else []:
        q = R.place(sp.get("x", 0), sp.get("y", 0), ref, W, H_)
        if q is not None:
            pts.append((q[0], q[1], float(sp.get("r", 10)) * q[2]))
    pts += [(d[0], d[1], d[2]) for d in dust or []]
    if not pts:
        return []
    persp = C.persp_of(p, focal35)
    if same and not R.is_identity(W, H_, p.get("angle", 0), p.get("crop"), persp):
        M, ow, oh = R.geometry(W, H_, float(p.get("angle", 0) or 0), p.get("crop"), persp)
        xy = R.map_points(M, [(x, y) for x, y, _ in pts])
        pts = [(float(a), float(b), r) for (a, b), (_, _, r) in zip(xy, pts) if -r <= a <= ow + r and -r <= b <= oh + r]
    return pts


class DevelopTab(QtWidgets.QWidget):
    status = QtCore.Signal(str)
    notice = QtCore.Signal(str, str, float, bool)   # long work finished: title, text, seconds, warning

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.params = C.default_params()
        self.action_steps, self.action_label = [], ""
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
        self._before_cache = (None, None)
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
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
        self._shape_preview = None
        self._held_key = None                   # the key that shows the original while it is down
        self._build()
        threading.Thread(target=self._render_loop, daemon=True, name="develop-render").start()
        QtCore.QTimer.singleShot(0, self.restore_state)

    # ================================================================ layout
    def _build(self):
        """Photo, its info row and the filmstrip on the left; one panel per tool on the
        right, and the strip of tools at the right edge."""
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        split = QtWidgets.QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        self.splitter = split
        lay.addWidget(split, 1)

        # --- for the window's top bar (app.py puts it there)
        self.undo_btn = tool_button("undo", "Undo ({develop.undo})", self.undo)
        self.redo_btn = tool_button("redo", "Redo ({develop.redo})", self.redo)
        self.export_btn = accent(button("Export", lambda: self.show_tool("export"), "Save this photo ({develop.export})"))
        self.header = hbox(self.undo_btn, self.redo_btn, self.export_btn)
        self.header.layout().setContentsMargins(0, 0, 12, 0)
        for b in (self.undo_btn, self.redo_btn, self.export_btn):
            b.setFocusPolicy(Qt.TabFocus)           # a click leaves the keys with the photo

        # --- left: the photo
        left = QtWidgets.QWidget()
        ll = QtWidgets.QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)
        self.canvas = PhotoCanvas()
        self.canvas.toolChanged.connect(self._end_hint)
        self.canvas.fit_margin = 16
        self.toast = Toast(self.canvas)
        self._toast_next = None                 # what to say when the RAW file has been developed again
        self.canvas.viewChanged.connect(lambda quick: self.request(not quick))
        self.canvas.picked.connect(self._picked)
        ll.addWidget(self.canvas, 1)
        # --- videos: which frame is shown (the look is applied to every frame when saving)
        self.vid_row = vl = WrapBar((16, 4, 16, 4))
        vl.addWidget(QtWidgets.QLabel("Frame"))
        self.vid_slider = FillSlider()
        self.vid_slider.setAccessibleName("Frame")
        self.vid_slider.setToolTip("Which moment of the video to look at while you adjust the look. "
                                   "Saving gives every frame the same look.")
        self.vid_slider.valueChanged.connect(self._vid_slider_moved)
        self.vid_slider.sliderReleased.connect(lambda: self._seek(self.vid_slider.value()))
        vl.addWidget(self.vid_slider, 1)
        self.vid_lbl = hint("", wrap=False)
        self.vid_lbl.setMinimumWidth(130)
        vl.addWidget(self.vid_lbl)
        vl.addWidget(button("Start here", lambda: self._set_trim(0), "Saving the video starts at this frame"))
        vl.addWidget(button("End here", lambda: self._set_trim(1), "Saving the video ends at this frame"))
        self.trim_clear_btn = button("Whole video", lambda: self._set_trim(None), "Save the whole video again")
        vl.addWidget(self.trim_clear_btn)
        self.trim_lbl = hint("", wrap=False)
        vl.addWidget(self.trim_lbl)
        self._trims = {}                 # video path -> [first frame, last frame] kept when saving
        self.vid_row.setVisible(False)
        ll.addWidget(self.vid_row)

        bar = WrapBar((16, 4, 16, 10))
        bar.STRETCH_MIN = 84                      # one row in the smallest window
        bar.addWidget(button("Open...", self.open_dialog, "Open a photo or video"))
        self.info_lbl = ElideLabel()
        bar.addWidget(self.info_lbl, 1)

        def toggle(text, tip):
            b = QtWidgets.QPushButton(text)
            b.setCheckable(True)
            set_tip(b, tip)
            b.toggled.connect(lambda _: self.request(True))
            bar.addWidget(b)
            return b
        self.orig_chk = toggle("Original", "The photo before any colouring (or hold {develop.original} down)")
        self.split_chk = toggle("Before / after", "Compare before and after with a divider you can drag ({develop.split}). "
                                "Double-click it to centre it; {develop.split_left} and {develop.split_right} move it.")
        self.clip_chk = toggle("Clipping", "Show where the photo's channels are clipped before colouring ({develop.clipping}): clipped "
                               "channels in their own colour, all three white, pure black dark blue")
        bar.addWidget(button("Fit", lambda: self.canvas.fit(), "The whole photo ({photo.fit}, or double-click the photo)"))
        bar.addWidget(button("100%", lambda: self.canvas.set_zoom(1.0),
                             "Every pixel ({photo.full}, or double-click the photo). Ctrl+wheel zooms, drag to pan."))
        self.zoom_lbl = hint("", wrap=False)
        self.zoom_lbl.setMinimumWidth(44)
        self.zoom_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bar.addWidget(self.zoom_lbl)
        ll.addWidget(bar)
        self.film = Filmstrip()
        self.film.picked.connect(self._open_from_film)
        ll.addWidget(self.film)

        self.vid_timer = QtCore.QTimer(self)
        self.vid_timer.setSingleShot(True)
        self.vid_timer.setInterval(250)
        self.vid_timer.timeout.connect(lambda: self._seek(self.vid_slider.value()))
        self.seek_token = 0
        self._video_stop = None
        split.addWidget(left)

        # --- right: scope, the panel of the tool in use, copy / paste, and the tools
        right = QtWidgets.QWidget()
        rl = QtWidgets.QHBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        side = QtWidgets.QWidget()
        side.setObjectName("panel")
        side.setAttribute(Qt.WA_StyledBackground, True)
        side.setMinimumWidth(PANEL_MIN)
        sl = QtWidgets.QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        self.hist = DTL.Histogram(mode=core.load_state().get("scope_mode", "waveform"))
        self.hist.toggled.connect(lambda _: self.request(True))
        self.hist.modeChanged.connect(lambda m: core.save_state({"scope_mode": m}))
        top = QtWidgets.QVBoxLayout()
        top.setContentsMargins(16, 12, 16, 4)
        top.addWidget(self.hist)
        sl.addLayout(top)
        self.tool_title = title("Look")
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(16, 4, 12, 4)
        row.addWidget(self.tool_title, 1)
        row.addWidget(button("Reset photo", self.reset_all, "Sliders back to neutral ({develop.undo} brings them back). "
                             "Spots, crop and masks stay; a loaded Photoshop action stays, with its steps off."))
        sl.addLayout(row)
        self.stack = QtWidgets.QStackedWidget()
        self.pages, self.page_areas = {}, {}
        for key, *_ in TOOLS:
            area, self.pages[key] = scroll_panel(PANEL_MIN)
            self.page_areas[key] = area
            self.stack.addWidget(area)
        self.panel = self.pages["adjust"]
        sl.addWidget(self.stack, 1)
        foot = QtWidgets.QWidget()
        foot.setObjectName("strip")
        foot.setAttribute(Qt.WA_StyledBackground, True)
        fl = QtWidgets.QVBoxLayout(foot)
        fl.setContentsMargins(16, 8, 16, 10)
        fl.setSpacing(6)
        self.remember_lbl = hint("")
        fl.addWidget(self.remember_lbl)
        self.paste_btn = button("Paste settings", self.paste_settings,
                                "Give this photo the copied edit ({develop.paste})")
        self.paste_btn.setEnabled(False)
        self.part_btn = button("Paste part...", self.paste_part,
                               "Choose which parts of the copied edit this photo gets")
        self.part_btn.setEnabled(False)
        fl.addWidget(even(2, button("Copy settings", self.copy_settings,
                                    "Copy this photo's whole edit: look, sliders and RAW settings ({develop.copy})"),
                          self.paste_btn, self.part_btn,
                          button("To more photos...", self.paste_more,
                                 "Give photos selected in the Library this edit, or parts of it, without saving them "
                                 "as new files; with none selected, the Library opens so you can pick them")))
        sl.addWidget(foot)
        rl.addWidget(side, 1)
        self.strip = ToolStrip(TOOLS)
        self.strip.picked.connect(self.show_tool)
        rl.addWidget(self.strip)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        st = core.load_state()
        split.setSizes(st.get("develop_split", [900, 412]))
        split.splitterMoved.connect(lambda *_: core.save_state({"develop_split": split.sizes()}))
        self._build_controls()
        for lay_ in self.pages.values():
            lay_.addStretch(1)
        # as narrow as it goes without cutting anything off (letters are wider on some computers)
        need = max(a.widget().minimumSizeHint().width() + a.verticalScrollBar().sizeHint().width()
                   for a in self.page_areas.values())
        for w in (side, *self.page_areas.values()):
            w.setMinimumWidth(max(PANEL_MIN, need))
        t = st.get("develop_tool", "look")
        self.show_tool(t if t in TITLES else "look", start=False)
        self._undo_buttons()

    def show_tool(self, key, start=True):
        """Show a tool's panel. start: also get the photo ready for it (the crop box, clicking
        spots away); whatever the last tool was doing on the photo ends."""
        if key != self.tool or start:
            self._stop_tools(keep=key)
        self.tool = key
        self.strip.set_current(key)
        self.tool_title.setText(TITLES[key])
        self.stack.setCurrentWidget(self.page_areas[key])
        if start:
            core.save_state({"develop_tool": key})
            if key == "crop" and not self.crop_mode:
                self.toggle_crop(True)
            elif key == "retouch":
                self.toggle_spot_tool(True)
            self.canvas.setFocus()
        if key == "look":
            self.looks_timer.start()
        elif key == "export":
            self.choices.set_options(EO.load())       # (Develop selected may have changed them)
            self.choices.new_photo()
        elif key == "history":
            self._commit_edit()
            self._fill_history()
        if start and key in ("crop", "retouch") and self.src is not None and self.is_video():
            self.status.emit(f"{TITLES[key]} works on photos, not on videos.")

    def _tool_hint(self, text):
        """Say in the status bar how the tool on the photo works, for as long as it is on."""
        self._hint = text
        self.status.emit(text)

    def _end_hint(self):
        self.show_tool_hint(False)
        self._hint = ""

    def show_tool_hint(self, on):
        """Show the tool's hint, or take it away (unless something else has been said since)."""
        if on and self._hint:
            self.status.emit(self._hint)
        elif self._hint and self.main.status_text() == self._hint:
            self.status.emit("")

    def _stop_tools(self, keep=""):
        self._look_hovered("")
        if self.canvas.picking:
            self._end_pick()
        if self.crop_mode and keep != "crop":
            self.toggle_crop(False)
        if keep != "retouch":
            self.toggle_spot_tool(False)
        if keep != "masks" and self.canvas.tool in (self.mask_tool, self.brush_tool):
            self._brush_btn_off()
            self.mask_tool.adding = None
            self.canvas.set_tool(None)

    def _section(self, title, page, open_=True, keys=(), collapsible=True):
        """keys: the settings in it, for its Changed mark and Reset button."""
        s = Section(title, key=f"develop:{title}", open_=open_, collapsible=collapsible)
        self.pages[page].addWidget(s)
        self.sections.append(s)
        if keys:
            self.section_keys[s] = keys
            s.on_reset(lambda *_: self._reset_keys(keys))
        return s

    def _slider(self, where, label, key, lo, hi, fmt="{:+.0f}", default=0.0, step=None):
        row = SliderRow(where, label, lo, hi, _get(self.params, key), fmt, default, step, colors=TRACKS.get(key))
        row.moved.connect(lambda v, k=key: self._slider_moved(k, v, quick=True))
        row.done.connect(lambda v, k=key: self._slider_moved(k, v, quick=False))
        self.sliders[key] = row
        return row

    def _build_controls(self):
        self.sections, self.section_keys = [], {}
        for build in (self._build_look, self._build_adjust, self._build_crop, self._build_retouch,
                      self._build_masks, self._build_history, self._build_export):
            build()
        # a long look or lens name must not make the panel wider than its column (the right
        # edge was cut off): lists size to a few letters and show the full name when opened
        for page in self.pages.values():
            for cb in page.parentWidget().findChildren(QtWidgets.QComboBox):
                cb.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
                cb.setMinimumContentsLength(8)
                cb.setSizePolicy(QtWidgets.QSizePolicy.Expanding, cb.sizePolicy().verticalPolicy())
        self.sync_controls()

    # ---- Look
    def _build_look(self):
        page = self.pages["look"]
        s = self._section("Filter and look", "look", collapsible=False)
        self.filter_box = QtWidgets.QComboBox()
        for k, v in LB.FILTERS.items():
            self.filter_box.addItem(v[0], k)
        self.filter_box.setMaxVisibleItems(20)
        self.filter_box.setToolTip("The filter this photo was taken with (the same tag as in the Library). "
                                   "Its looks are listed first.")
        self.filter_box.activated.connect(self._filter_picked)
        s.row(self.filter_box, label="Filter")
        self.filter_lbl = hint("")                    # what the photo's filter tag gives
        self.filter_lbl.setVisible(False)
        s.row(self.filter_lbl)
        self.light_lbl = QtWidgets.QLabel("")         # little infrared in the light (LEDs?)
        self.light_lbl.setWordWrap(True)
        self.light_lbl.setStyleSheet(f"color: {COLORS['warn']};")
        self.light_lbl.setVisible(False)
        s.row(self.light_lbl)
        self.del_look_btn = button("Delete look", self.delete_look, "Delete the saved look that is in use")

        # which look is in use (its name, as the edits and the looks refer to it); the browser shows it
        self.preset_box = QtWidgets.QComboBox(self)
        self.preset_box.hide()
        self.looks = LookBrowser()
        self.looks.picked.connect(self.apply_preset)
        self.looks.hovered.connect(self._look_hovered)
        self.preset_box.currentIndexChanged.connect(lambda _: self._show_look())
        page.addWidget(self.looks)
        s.row(even(2, button("Save as my look...", self.save_look, "Keep these settings as a look of your own"),
                   button("Photoshop action...", self._show_actions, "Colour the photo with a Photoshop action (.atn)")))
        _tip(self._slider(s, "Look strength", "look_amount", 0, 150, "{:.0f}%", 100.0),
             "Fades the photo's colour and tone settings, down to the plain channel swap at 0%. Over 100% "
             "makes them stronger")

        s = self._section("About this look", "look", open_=False)
        self.about_lbl = hint("")
        s.row(self.about_lbl)
        s.row(self.del_look_btn, None)

        s = self._section("Photoshop action (.atn)", "look", open_=False)
        self.sec_action = s
        s.row(even(2, button("Load action file...", self.load_atn_dialog),
                   button("Remove", self.clear_action, "Take the action off this photo")))
        self.atn_box = QtWidgets.QComboBox()
        self.atn_box.setEnabled(False)
        self.atn_box.activated.connect(lambda i: self.choose_action(self.atn_box.itemText(i)))
        s.row(self.atn_box)
        self.steps_list = QtWidgets.QListWidget()
        self.steps_list.setMaximumHeight(130)
        self.steps_list.itemChanged.connect(self._step_toggled)
        s.row(self.steps_list)
        s.row(hint("Runs after white balance and before the sliders. Untick a step to turn it off. "
                   "Layer, blur and selection steps are skipped."))
        self._fill_presets()

    def _show_actions(self):
        """Open the Photoshop action controls, below the looks."""
        self.sec_action.set_open(True)
        area = self.page_areas["look"]
        QtCore.QTimer.singleShot(0, lambda: area.ensureWidgetVisible(self.sec_action, 0, 0))
        if not self.atn_actions:
            self.load_atn_dialog()

    # ---- Adjust
    def _build_adjust(self):
        s = self._section("White balance and exposure", "adjust", keys=("wb", "temp", "tint", "exposure"))
        self.pick_btn = button("Pick neutral", self.toggle_pick,
                               "Click something neutral on the photo ({develop.pick}). For colour infrared, pick foliage or a "
                               "grey card before swapping channels.")
        s.row(even(2, self.pick_btn, button("As shot", self.reset_wb, "No white balance change")))
        self.rawwb_box = QtWidgets.QComboBox()
        choose_wb(self.rawwb_box, core.load_settings().get("raw_wb", "As shot (camera)"))
        self.rawwb_box.activated.connect(lambda _: self._raw_wb_changed())
        self.rawwb_box.setToolTip("White balance RAW files are developed with, before anything else")
        s.row(self.rawwb_box, label="RAW files")
        self.savewb_btn = button("Save for this filter", self.toggle_filter_pick,
                                 "Click a grey or white card, or sunlit foliage, in a RAW photo tagged with its "
                                 "filter. Photos from the same camera with the same filter then start with that "
                                 "white balance. Photos you have already edited keep their colours.")
        self.forgetwb_btn = button("Forget saved", self.forget_filter_wb,
                                   "Photos from this camera with this filter start with the built-in white "
                                   "balance again. Edited photos keep their colours.")
        s.row(even(2, self.savewb_btn, self.forgetwb_btn))
        self.ownwb_lbl = hint("")                     # what is saved for this photo's camera and filter
        self.ownwb_lbl.setVisible(False)
        s.row(self.ownwb_lbl)
        wide = "Beyond 100 the slider gets stronger quickly, for infrared filters far from daylight. " \
               "With a channel swap on, it follows the colours you see."
        _tip(self._slider(s, "Temperature", "temp", -200, 200), wide)
        _tip(self._slider(s, "Tint", "tint", -200, 200), wide)
        self._slider(s, "Exposure", "exposure", -3, 3, "{:+.2f} EV", 0.0)

        s = self._section("Channel swap / mixer", "adjust", keys=("mixer", "const", "swap_amount", "mono", "gray",
                                                                    "mono_raw"))
        self.swap_btns = []
        for txt, m in SWAPS:
            b = button(txt.replace("<>", "\u2194").replace(">", "\u203a"),
                       lambda _=False, m=m, t=txt: self.set_mixer(m, t))
            b.setCheckable(True)
            b.setStyleSheet("QPushButton { padding: 6px 2px; font-size: 9pt; }")
            self.swap_btns.append((b, m))
        s.row(even(3, *[b for b, _ in self.swap_btns]))
        self.mix_lbl = hint("")
        s.row(self.mix_lbl)
        self._slider(s, "Swap amount", "swap_amount", 0, 100, "{:.0f}%", 100.0)
        self.adv_chk = QtWidgets.QCheckBox("Show all mixer sliders")
        s.row(self.adv_chk)
        self.adv = QtWidgets.QWidget()
        ag = QtWidgets.QGridLayout(self.adv)
        ag.setContentsMargins(0, 0, 0, 0)
        ag.setColumnStretch(1, 1)
        for oi, out in enumerate(("Red", "Green", "Blue")):
            lab = QtWidgets.QLabel(f"{out} output")
            lab.setProperty("strong", True)
            ag.addWidget(lab, ag.rowCount(), 0, 1, 3)
            for si, srcn in enumerate(("red", "green", "blue")):
                self._slider(ag, f"from {srcn}", f"mixer.{oi}.{si}", -200, 200, "{:+.0f}%",
                             100.0 if oi == si else 0.0)
        self.mono_chk = QtWidgets.QCheckBox("Monochrome (uses the grey mix below)")
        self.mono_chk.toggled.connect(self._flags_changed)
        ag.addWidget(self.mono_chk, ag.rowCount(), 0, 1, 3)
        for si, srcn in enumerate(("red", "green", "blue")):
            self._slider(ag, f"grey from {srcn}", f"gray.{si}", -200, 200, "{:+.0f}%", [40, 40, 20][si])
        s.row(self.adv)
        self.sensor_chk = QtWidgets.QCheckBox("Black and white from the sensor (RAW)")
        self.sensor_chk.setToolTip("Reads every pixel of the RAW file as brightness instead of working out its colour "
                                   "first: finer detail, a little more noise. Best with 720 nm and deeper filters. "
                                   "Colour looks and colour sliders have nothing to work on while it's on.\n"
                                   "Only for RAW files developed by Unveil.")
        self.sensor_chk.clicked.connect(self._sensor_changed)
        s.row(self.sensor_chk)
        self.adv.setVisible(False)
        self.adv_chk.toggled.connect(self.adv.setVisible)

        s = self._section("Tone", "adjust", keys=("auto_levels", "auto_color", "black", "white", "gamma", "brightness",
                                                  "contrast"))
        self.auto_chk = QtWidgets.QCheckBox("Auto levels")
        self.auto_chk.setToolTip("Stretch each channel between its darkest and brightest values")
        self.autocolor_chk = QtWidgets.QCheckBox("Neutral midtones")
        self.autocolor_chk.setToolTip("Also balance the midtones, as Photoshop's Auto Color does - "
                                      "removes casts left after a channel swap")
        for c in (self.auto_chk, self.autocolor_chk):
            c.toggled.connect(self._flags_changed)
        s.row(self.auto_chk, self.autocolor_chk, None)
        self._slider(s, "Black point", "black", 0, 120, "{:.0f}", 0.0)
        self._slider(s, "White point", "white", 135, 255, "{:.0f}", 255.0)
        self._slider(s, "Midtones", "gamma", 0.3, 3.0, "{:.2f}", 1.0)
        self._slider(s, "Brightness", "brightness", -100, 100)
        self._slider(s, "Contrast", "contrast", -100, 100)

        s = self._section("Curves", "adjust", open_=False, keys=("curves",))
        self.curve_btns = {}
        for c, name in CURVE_NAMES.items():
            b = button(name, lambda _=False, c=c: self._curve_channel(c))
            b.setCheckable(True)
            b.setStyleSheet("QPushButton { padding: 6px 2px; font-size: 9pt; }")
            self.curve_btns[c] = b
        s.row(even(4, *self.curve_btns.values()))
        self.curve = CurveEditor()
        self.curve.moved.connect(lambda: self._curve_changed(True))
        self.curve.done.connect(lambda: self._curve_changed(False))
        s.row(self.curve)
        self._curve_channel("rgb")

        s = self._section("Highlights and tone equalizer", "adjust", open_=False,
                          keys=("tone_curve", "tm_contrast", "tm_white_ev", "tm_preserve", "teq", "teq_smooth",
                                "teq_detail"))
        self.tone_box = QtWidgets.QComboBox()
        self.tone_box.addItems(list(TONE_CURVES))
        self.tone_box.setToolTip("How the brightest parts are shown. Clip: as before (pure white past white). "
                                 "Sigmoid: darktable-style smooth roll-off - mid-grey and its contrast stay, "
                                 "highlights keep detail and colour. Soft: unchanged up to 80%, then a gentle "
                                 "shoulder. RAW photos keep 2 stops above white for this.")
        self.tone_box.activated.connect(self._tone_changed)
        s.row(self.tone_box, label="Tone curve")
        _tip(self._slider(s, "Curve contrast", "tm_contrast", 0.5, 2.0, "{:.2f}", 1.0, step=0.01),
             "Contrast around mid-grey (1 = as the photo is)")
        _tip(self._slider(s, "Curve white point", "tm_white_ev", -2.0, 1.0, "{:+.1f} EV", 0.0, step=0.1),
             "0: the brightest value the photo holds becomes white (RAW: 2 stops above the old white, "
             "JPEG/TIFF: white itself). Lower: brighter, more contrast at the top; higher: softer highlights")
        _tip(self._slider(s, "Preserve hue", "tm_preserve", 0, 100, "{:.0f}%", 100.0),
             "100%: colours keep their hue as they brighten. 0%: bright colours drift to white like film")
        lab = QtWidgets.QLabel("Tone equalizer")
        lab.setProperty("strong", True)
        lab.setToolTip("Brighten (+) or darken (-) each brightness zone; an edge-aware mask keeps local contrast "
                       "(like darktable's)")
        s.row(lab)
        import ir_tone as T
        for zi, (zname, zev) in enumerate(T.TEQ_ZONES):
            _tip(self._slider(s, zname, f"teq.{zi}", -2, 2, "{:+.2f} EV", 0.0, step=0.05),
                 f"Areas around {zev:+.1f} EV from white")
        _tip(self._slider(s, "Mask smoothing", "teq_smooth", 0, 100, "{:.0f}", 50.0),
             "Larger: whole areas change together; smaller: finer, more local")
        _tip(self._slider(s, "Edge detail", "teq_detail", 0, 100, "{:.0f}", 50.0),
             "How strictly the mask follows edges (higher = fewer halos)")

        s = self._section("Color", "adjust", keys=("hue", "saturation", "lightness", "vibrance", "ranges"))
        self._slider(s, "Hue", "hue", -180, 180, "{:+.0f}°")
        self._slider(s, "Saturation", "saturation", -100, 100)
        self._slider(s, "Lightness", "lightness", -100, 100)
        self._slider(s, "Vibrance", "vibrance", -100, 100)
        self.range_box = QtWidgets.QComboBox()
        self.range_box.addItems(C.RANGES)
        self.range_box.setCurrentText("Yellows")
        self.range_box.currentTextChanged.connect(self._range_changed)
        s.row(self.range_box, label="Colour range")
        self.range_rows = {}
        for n in C.RANGES:
            rows = [self._slider(s, f"{n} hue", f"ranges.{n}.hue", -180, 180, "{:+.0f}°"),
                    self._slider(s, f"{n} saturation", f"ranges.{n}.sat", -100, 100),
                    self._slider(s, f"{n} lightness", f"ranges.{n}.light", -100, 100)]
            self.range_rows[n] = rows
        self.range_hint = hint("")
        s.row(self.range_hint)
        self._range_changed("Yellows")

        s = self._section("Single colours", "adjust", open_=False, keys=("points",))
        self.point_btn = button("Pick a colour", self.toggle_point_pick,
                                "Click a colour on the photo, then change just that colour with the sliders")
        self.point_del = button("Remove", self.remove_point, "Take this colour's change away")
        s.row(even(2, self.point_btn, self.point_del))
        self.point_box = QtWidgets.QComboBox()
        self.point_box.setAccessibleName("Picked colour")
        self.point_box.activated.connect(lambda _: self._show_point())
        s.row(self.point_box)
        self.point_rows = {}
        for label, key, lo, hi, fmt in POINT_SLIDERS:
            row = SliderRow(s, label, lo, hi, 0.0, fmt, 50.0 if key == "range" else 0.0)
            row.moved.connect(lambda v, k=key: self._point_moved(k, v, True))
            row.done.connect(lambda v, k=key: self._point_moved(k, v, False))
            self.point_rows[key] = row
        _tip(self.point_rows["range"], "How far from the picked colour the change reaches")

        s = self._section("Foliage and skin", "adjust", open_=False,
                          keys=("foliage_hue", "foliage_sat", "foliage_light", "foliage_size", "skin", "skin_amount",
                                "skin_size"))
        for label, key, lo, hi, fmt in (("Foliage hue", "foliage_hue", -180, 180, "{:+.0f}°"),
                                        ("Foliage saturation", "foliage_sat", -100, 100, "{:+.0f}"),
                                        ("Foliage lightness", "foliage_light", -100, 100, "{:+.0f}")):
            _tip(self._slider(s, label, key, lo, hi, fmt), "Changes only the plants, which are found by how much more "
                 "infrared than visible light they reflect, whatever colour the look gives them")
        _tip(self._slider(s, "Foliage range", "foliage_size", 0, 100, "{:.0f}", 50.0),
             "Less: only the most infrared-bright plants. More: dry and dark plants too")
        self.skin_btn = button("Pick skin", self.toggle_skin_pick,
                               "Click someone's skin on the photo: the look then leaves it a natural pale tone "
                               "instead of turning it the colour of the plants. Click again to add places in "
                               "other light, such as the face and then a hand")
        self.skin_del = button("Remove", self.remove_skin, "Forget the picked skin: the look colours it again")
        s.row(even(2, self.skin_btn, self.skin_del))
        self.skin_rows = [_tip(self._slider(s, "Protect skin", "skin_amount", 0, 100, "{:.0f}%", 100.0),
                               "How much of the look's colour is taken off the skin"),
                          _tip(self._slider(s, "Skin range", "skin_size", 0, 100, "{:.0f}", 50.0),
                               "How far from the picked place's colour skin may be. Less if other things change too")]

        s = self._section("Colour grading", "adjust", open_=False, keys=("grade", "grade_blend", "grade_balance"))
        self.wheels = {}
        for z, name in GRADE_ZONES.items():
            w = ColorWheel(name)
            w.picked.connect(lambda z=z: self._show_zone(z))
            w.moved.connect(lambda h, v, z=z: self._wheel_moved(z, h, v, True))
            w.done.connect(lambda h, v, z=z: self._wheel_moved(z, h, v, False))
            self.wheels[z] = w
        s.row(even(2, *self.wheels.values()))
        self.zone_rows = {}
        for z, name in GRADE_ZONES.items():
            self.zone_rows[z] = [self._slider(s, f"{name}: hue", f"grade.{z}.0", 0, 360, "{:.0f}°", 0.0),
                                 self._slider(s, f"{name}: strength", f"grade.{z}.1", 0, 100, "{:.0f}", 0.0),
                                 self._slider(s, f"{name}: brightness", f"grade.{z}.2", -100, 100)]
            self.zone_rows[z][0].slider.colors = ("#d05050", "#c8c850", "#50c850", "#50c8c8", "#5050d0", "#c850c8",
                                                  "#d05050")
        self._show_zone("shadows")
        _tip(self._slider(s, "Overlap", "grade_blend", 0, 100, "{:.0f}", 50.0),
             "How softly shadows, midtones and highlights run into each other")
        _tip(self._slider(s, "Balance", "grade_balance", -100, 100),
             "Right: more of the photo counts as highlights. Left: more counts as shadows")

        s = self._section("Effects", "adjust", keys=("shadow_tone", "highlight_tone", "glow", "glow_radius", "halation",
                                                     "halation_radius", "vignette", "vignette_size",
                                                     "vignette_feather", "grain", "grain_size", "grain_color"))
        self._slider(s, "Shadows blue/yellow", "shadow_tone", -100, 100)
        self._slider(s, "Highlights blue/yellow", "highlight_tone", -100, 100)
        self._slider(s, "IR film glow", "glow", 0, 100, "{:.0f}%", 0.0)
        self._slider(s, "Glow size", "glow_radius", 0.1, 3.0, "{:.1f}%", 0.6, step=0.1)
        _tip(self._slider(s, "Halation", "halation", 0, 100, "{:.0f}%", 0.0),
             "The red-orange glow some film has around bright lights")
        self._slider(s, "Halation size", "halation_radius", 0.3, 3.0, "{:.1f}", 1.0, step=0.1)
        _tip(self._slider(s, "Vignette", "vignette", -100, 100),
             "Darken (left) or lighten (right) the edges of the cropped photo")
        _tip(self._slider(s, "Vignette size", "vignette_size", 0, 100, "{:.0f}", 50.0),
             "How much of the middle stays as it is")
        self._slider(s, "Vignette softness", "vignette_feather", 0, 100, "{:.0f}", 60.0)
        _tip(self._slider(s, "Grain", "grain", 0, 100, "{:.0f}%", 0.0),
             "Film grain. Judge it at 100% zoom: zoomed out it looks finer than it is")
        self._slider(s, "Grain size", "grain_size", 0.5, 4.0, "{:.1f}", 1.0, step=0.1)
        _tip(self._slider(s, "Grain colour", "grain_color", 0, 100, "{:.0f}%", 25.0), "0%: grey grain, as black and white film")

        s = self._section("Detail", "adjust", open_=False,
                          keys=("nr_lum", "nr_color", "sharpen", "sharpen_radius", "sharpen_mask", "clarity", "texture",
                                "dehaze", "defringe", "defringe_radius"))
        _tip(self._slider(s, "Noise: brightness", "nr_lum", 0, 100, "{:.0f}", 0.0),
             "Smooths grain in brightness, keeping edges. Judge it at 100% zoom.")
        _tip(self._slider(s, "Noise: colour", "nr_color", 0, 100, "{:.0f}", 0.0),
             "Removes coloured speckles (common at high ISO)")
        _tip(self._slider(s, "Sharpen", "sharpen", 0, 150, "{:.0f}", 0.0),
             "Crisper fine detail (brightness only, so no colour fringes). Judge it at 100% zoom.")
        _tip(self._slider(s, "Sharpen radius", "sharpen_radius", 0.5, 3.0, "{:.1f} px", 1.0, step=0.1),
             "Size of the detail sharpened, in pixels of the full-size photo")
        _tip(self._slider(s, "Sharpen edges only", "sharpen_mask", 0, 100, "{:.0f}", 0.0),
             "Keep sharpening to edges, leaving smooth sky and skin alone")
        _tip(self._slider(s, "Clarity", "clarity", -100, 100),
             "Mid-size local contrast - foliage and clouds pop (negative: dreamy softness)")
        _tip(self._slider(s, "Texture", "texture", -100, 100),
             "Fine detail only, e.g. bark and leaves (negative: smoother)")
        _tip(self._slider(s, "Dehaze", "dehaze", -100, 100),
             "Removes haze and adds depth (negative adds haze)")
        _tip(self._slider(s, "Defringe", "defringe", 0, 100, "{:.0f}", 0.0),
             "Takes thin coloured edges away, such as around branches against the sky, whatever their colour")
        _tip(self._slider(s, "Fringe width", "defringe_radius", 1.0, 10.0, "{:.1f} px", 3.0, step=0.5),
             "Width of the coloured edges, in pixels of the full-size photo")
        s.row(hint("Judge noise and sharpening at 100% zoom."))
        self.noise_lbl = hint("")
        s.row(self.noise_lbl)

        s = self._section("RAW development", "adjust", open_=False)
        self.engine_box = QtWidgets.QComboBox()
        self.engine_box.addItems(list(RAW_ENGINES))
        st = core.load_settings()
        eng = "Darktable" if str(st.get("raw_engine", "")).startswith("Darktable") else st.get("raw_engine")
        if eng in RAW_ENGINES:
            self.engine_box.setCurrentText(eng)
        self.engine_box.activated.connect(lambda _: self._engine_changed())
        self.engine_box.setToolTip("Darktable develops a hot-pixel-cleaned copy of the RAW: exposure at the raw "
                                   "stage, and clipped highlights rebuilt (slower; set Darktable's location in "
                                   "Settings). The preview follows the sliders at once; Darktable's own render "
                                   "follows about a second after you stop.")
        s.row(self.engine_box, label="Develop with")
        self.hl_box = QtWidgets.QComboBox()
        self.hl_box.addItems(list(DT.HIGHLIGHT_MODES))
        hl = next((k for k in DT.HIGHLIGHT_MODES if k.split(" (")[0] == str(st.get("dt_highlights", "")).split(" (")[0]),
                  None)
        if hl:
            self.hl_box.setCurrentText(hl)
        self.hl_box.activated.connect(lambda _: self._engine_changed())
        self.hl_box.setToolTip("How Darktable rebuilds clipped highlights. Inpaint opposed suits most skies, "
                               "Segmentation large blown areas.")
        s.row(self.hl_box, label="Highlights")
        self.hl_box.setEnabled(RAW_ENGINES.get(self.engine_box.currentText()) == "darktable")
        self.dt_timer = QtCore.QTimer(self)
        self.dt_timer.setSingleShot(True)
        self.dt_timer.setInterval(900)
        self.dt_timer.timeout.connect(self._redevelop)
        self.gamut_chk = QtWidgets.QCheckBox("Keep gradients in very strong colours")
        self.gamut_chk.setToolTip("Infrared colours are often too strong for a normal photo, and get cut off: a sky "
                                  "becomes one flat colour. This squeezes them in smoothly instead (RAW files "
                                  "developed by Unveil, and channel mixes that subtract a channel).\n"
                                  "Off for edits made before Unveil 1.7.5, so they look the same, and for NDVI.")
        self.gamut_chk.clicked.connect(self._gamut_changed)
        s.row(self.gamut_chk)

        w = hbox(flat(button("Open all", lambda: self._all(True))),
                 flat(button("Close all", lambda: self._all(False))), None)
        w.layout().setContentsMargins(0, 8, 0, 0)
        self.pages["adjust"].addWidget(w)

    # ---- Crop
    def _build_crop(self):
        s = self._section("Crop and straighten", "crop", collapsible=False)
        self.sec_crop = s
        self.crop_btn = button("Crop on the photo", self.toggle_crop,
                               "Shows the whole photo with a crop box: drag its corners or edges, or drag "
                               "inside it to move it. Done (or Esc) shows the result.")
        self.crop_btn.setCheckable(True)
        s.row(even(2, self.crop_btn, button("Done", lambda: self.toggle_crop(False), "Show the result (Esc)")))
        self.aspect_box = QtWidgets.QComboBox()
        self.aspect_box.addItems(list(ASPECTS))
        self.aspect_box.setToolTip("Shape of the crop. Original: the photo's own shape. Free: any shape.")
        self.aspect_box.activated.connect(self._aspect_changed)
        s.row(self.aspect_box, label="Shape")
        _tip(self._slider(s, "Straighten", "angle", -45, 45, "{:+.2f}°", 0.0, step=0.05),
             "Turn the photo (+ = clockwise). The crop shrinks so no empty corners show.")
        _tip(self._slider(s, "Vertical tilt", "persp_v", -30, 30, "{:+.1f}°", 0.0, step=0.1),
             "Keystone: make converging verticals (buildings, trees shot upwards) parallel")
        _tip(self._slider(s, "Horizontal tilt", "persp_h", -30, 30, "{:+.1f}°", 0.0, step=0.1),
             "Correct a wall photographed from the side")
        s.row(even(2, button("Auto straighten", self.auto_straighten,
                             "Level the horizon or make buildings upright, from the photo's long straight lines"),
                   button("Auto upright", lambda: self.auto_upright("vertical"),
                          "Make upright lines upright (tilt + turn), from the photo's long straight lines"),
                   button("Upright + level", lambda: self.auto_upright("full"),
                          "Also make level lines level (both tilts + turn)"),
                   button("Reset crop", self.reset_crop, "No crop, no turning, no tilt")))
        self.crop_lbl = hint("")
        s.row(self.crop_lbl)

        s = self._section("Lens correction", "crop", open_=False, keys=("lens_on", "lens_name", "lens_dist", "lens_tca",
                                                                        "lens_vig"))
        self.sec_lens = s
        self.lens_chk = QtWidgets.QCheckBox("Correct the lens")
        self.lens_chk.setToolTip("Distortion, colour fringing and vignetting from lensfun, the lens database "
                                 "darktable uses (found automatically when darktable is installed)")
        self.lens_chk.toggled.connect(self._lens_changed)
        s.row(self.lens_chk)
        self.lens_box = QtWidgets.QComboBox()
        self.lens_box.setMaxVisibleItems(25)
        self.lens_box.setToolTip("Automatic picks the lens from the photo's EXIF (name, or focal and aperture "
                                 "range on older Nikons); choose another if it's wrong")
        self.lens_box.activated.connect(self._lens_changed)
        s.row(self.lens_box, label="Lens")
        self.lens_dist_chk = QtWidgets.QCheckBox("Distortion")
        self.lens_vig_chk = QtWidgets.QCheckBox("Vignetting")
        self.lens_tca_chk = QtWidgets.QCheckBox("Colour fringing")
        self.lens_tca_chk.setToolTip("Measured in visible light - in infrared it is usually different, so off "
                                     "by default")
        for c in (self.lens_dist_chk, self.lens_vig_chk, self.lens_tca_chk):
            c.toggled.connect(self._lens_changed)
        s.row(even(2, self.lens_dist_chk, self.lens_vig_chk, self.lens_tca_chk))
        self.lens_lbl = hint("")
        s.row(self.lens_lbl)

    # ---- Retouch
    def _build_retouch(self):
        s = self._section("Spots", "retouch", collapsible=False)
        self.sec_spots = s
        self.spot_btn = button("Remove spots (click on the photo)", self.toggle_spot_tool)
        self.spot_btn.setCheckable(True)
        set_tip(self.spot_btn, "Click a spot to remove it. Drag a circle to move it; drag its dashed source "
                                 "circle to copy from somewhere else. Right-click or {paint.remove} removes one, "
                                 "{paint.smaller} and {paint.larger} change the size, {develop.undo} undoes. Shift+drag pans.")
        s.row(self.spot_btn)
        self.kind_box = QtWidgets.QComboBox()
        self.kind_box.addItems(list(SPOT_KINDS))
        self.kind_box.setToolTip("Heal: copies texture from nearby and matches it to the surroundings "
                                 "(most spots). Clone: copies exactly. Dust shadow: only lifts the "
                                 "darkening, keeping the detail underneath (sensor dust in sky or water).")
        self.kind_box.activated.connect(self._spot_kind_changed)
        s.row(self.kind_box, label="Type")
        self.size_row = _tip(SliderRow(s, "Size", 2, 300, core.load_state().get("spot_size", 20), "{:.0f} px"),
                             "Radius of new spots, in pixels of the full-size photo ({paint.smaller} and {paint.larger} while removing)")
        self.size_row.default = 20.0
        self.size_row.moved.connect(lambda v: self.canvas.update())
        self.size_row.done.connect(self._size_done)
        s.row(even(2, button("Undo last spot", self.undo_spot, "Take back the last change to the spots"),
                   button("Clear spots", self.clear_spots, "Remove all of this photo's spots")))
        self.spots_lbl = hint("")
        s.row(self.spots_lbl)
        self.vis_chk = QtWidgets.QCheckBox("Find spots (show dust and specks)")
        self.vis_chk.setToolTip("Shows the photo as strong black-and-white local contrast, so faint dust "
                                "and specks stand out")
        self.vis_chk.toggled.connect(lambda _: self.request(True))
        s.row(self.vis_chk)

        s = self._section("Fill an area", "retouch")
        self.fill_btn = button("Paint over something to remove it", self.toggle_fill_tool,
                               "Paint over a person, sign or wire and let go: the area is filled from what is around "
                               "it. Cover it completely, shadow included. Right-click a circle to take that one back, "
                               "{paint.smaller} and {paint.larger} change the size, {develop.undo} undoes. Shift+drag pans.")
        self.fill_btn.setCheckable(True)
        s.row(self.fill_btn)
        self.fill_size_row = _tip(SliderRow(s, "Brush size", 0.1, 20, float(core.load_state().get("fill_size", 1.5)),
                                            "{:.1f}%", step=0.1), "Brush radius, in % of the photo's width ({paint.smaller} and {paint.larger} while painting)")
        self.fill_size_row.default = 1.5
        self.fill_size_row.moved.connect(lambda v: self.canvas.update())
        self.fill_size_row.done.connect(lambda v: core.save_state({"fill_size": float(v)}))
        self.fill_again_btn = button("Try another filling", self.fill_again,
                                     "Fill the last painted area again from other places")
        s.row(self.fill_again_btn)
        s.row(hint("Works best on sky, water, grass, leaves and walls. Lines and shapes that end inside the area "
                   "may not join up."))

        s = self._section("Sensor dust", "retouch", keys=("auto_dust",))
        self.sec_dust = s
        self.dust_chk = QtWidgets.QCheckBox("Remove sensor dust automatically")
        self.dust_chk.setToolTip("Lift the shadows of the dust spots the dust map lists for this camera, "
                                 "in this photo and (Batch Develop) every photo you develop with these settings")
        self.dust_chk.toggled.connect(self._auto_dust_toggled)
        s.row(self.dust_chk)
        self.dustshow_chk = QtWidgets.QCheckBox("Show the dust map's spots")
        self.dustshow_chk.setToolTip("Yellow dotted circles where the dust map expects dust")
        self.dustshow_chk.toggled.connect(lambda on: self._show_dust_toggled(on))
        s.row(self.dustshow_chk)
        self.dustmap_lbl = hint("")
        s.row(self.dustmap_lbl)
        s.row(even(2, button("Make dust map...", self.make_dust_map,
                             "Pick photos from this camera with plain sky or a white wall, shot at f/11 or smaller "
                             "(more and more different photos = better). Unveil finds the dust that is in the same "
                             "place in all of them."),
                   button("Delete map", self.delete_dust_map, "Forget the dust map for this camera and size")))

        s = self._section("Infrared hotspot", "retouch", keys=("flat", "flat_strength", "hot_size", "hot_bright",
                                                                       "hot_blue", "hot_green"))
        self.sec_flat = s
        self.hot_btn = button("Find hotspot", self.find_hotspot,
                              "Measure the coloured glow in the middle from this photo's smooth areas (sky, snow, a "
                              "wall) and set Size, Colour and Green. Brightness is yours to set")
        s.row(even(2, self.hot_btn, button("Clear", self.clear_hotspot, "Set the four sliders below back to nothing")))
        _tip(self._slider(s, "Size", "hot_size", 20, 150, "{:.0f}%", 100.0),
             "How far the hotspot reaches from the middle: 100% = to the corners")
        _tip(self._slider(s, "Brightness", "hot_bright", -50, 100, "{:+.0f}%"),
             "How much brighter the hotspot is than the rest; it's darkened by that")
        _tip(self._slider(s, "Colour", "hot_blue", -50, 100, "{:+.0f}%"),
             "How much extra blue the hotspot has (orange or red after a red/blue swap)")
        _tip(self._slider(s, "Green", "hot_green", -50, 100, "{:+.0f}%"),
             "How much extra green the hotspot has; usually about half of Colour")
        self.flat_box = QtWidgets.QComboBox()
        self.flat_box.setToolTip("A flat field from your own shots of an evenly lit target (same lens, filter, "
                                 "focal length and aperture) removes IR hotspots and vignetting together; it "
                                 "replaces the profile's vignetting")
        self.flat_box.activated.connect(self._flat_changed)
        s.row(self.flat_box, label="Flat field")
        _tip(self._slider(s, "Strength", "flat_strength", 0, 100, "{:.0f}%", 100.0), "How much of the flat field to apply")
        s.row(even(2, button("Make flat field...", self.make_flat,
                             "Pick photos of an evenly lit plain target (white wall, overcast sky through a white "
                             "cloth) shot with the same lens, filter, focal length and aperture"),
                   button("Delete", self.delete_flat, "Forget the chosen flat field")))

    # ---- Masks
    def _build_masks(self):
        s = self._section("Local adjustments", "masks", collapsible=False)
        self.sec_local = s
        s.row(even(4, *[button(t, lambda _=False, k=k: self.add_adjustment(k), tip) for t, k, tip in (
            ("Gradient", "gradient", "New adjustment: drag on the photo from where it's full strength to where it ends"),
            ("Ellipse", "ellipse", "New adjustment: drag out from the centre"),
            ("Brush", "brush", "New adjustment: paint where it applies"),
            ("Range", None, "New adjustment chosen only by colour or brightness (e.g. the sky's blue channel)"))]))
        s.form.itemAtPosition(s.form.rowCount() - 1, 0).widget().setStyleSheet("QPushButton { padding: 6px 2px; }")
        self.adj_list = QtWidgets.QListWidget()
        self.adj_list.setFixedHeight(96)
        self.adj_list.setAccessibleName("Adjustments")
        self.adj_list.currentRowChanged.connect(self._adj_selected)
        self.adj_list.itemChanged.connect(self._adj_item_changed)
        s.row(self.adj_list)
        self.adj_lbl = hint("")
        s.row(self.adj_lbl)
        s.row(even(3, button("Add shape", self.add_shape_menu,
                             "Add a gradient, ellipse or brush strokes to this adjustment"),
                   button("Edit shapes", self.toggle_mask_tool, "Drag the shapes' handles on the photo"),
                   button("Delete", self.delete_adjustment, "Remove this adjustment")))
        s.form.itemAtPosition(s.form.rowCount() - 1, 0).widget().setStyleSheet("QPushButton { padding: 6px 2px; }")
        self.show_mask_chk = QtWidgets.QCheckBox("Show mask (red)")
        self.show_mask_chk.toggled.connect(lambda _: self.request(True))
        self.inv_chk = QtWidgets.QCheckBox("Invert")
        self.inv_chk.toggled.connect(lambda on: self._adj_set("invert", bool(on)))
        s.row(self.show_mask_chk, self.inv_chk, None)

        self.adj_rows = {}

        def adj_row(sec, lbl, key, lo, hi, fmt, default=None, step=None):
            row = SliderRow(sec, lbl, lo, hi, 0, fmt, default, step, colors=TRACKS.get(key))
            row.moved.connect(lambda v, k=key: self._adj_slider(k, v, True))
            row.done.connect(lambda v, k=key: self._adj_slider(k, v, False))
            self.adj_rows[key] = row

        s = self._section("Change inside the mask", "masks")
        adj_row(s, "Strength", "opacity", 0, 100, "{:.0f}%")
        self.adj_rows["opacity"].default = 100.0
        for lbl, key, lo, hi, fmt, step in ADJ_SLIDERS:
            adj_row(s, lbl, key, lo, hi, fmt, 0.0, step)

        s = self._section("Mask", "masks", open_=False)
        self.range_ch_box = QtWidgets.QComboBox()
        self.range_ch_box.addItems(list(RANGE_CHANNELS))
        self.range_ch_box.setToolTip("Limit the adjustment to a range of brightness, one channel (e.g. blue for an "
                                     "IR sky), hue or saturation - combined with the shapes")
        self.range_ch_box.activated.connect(self._range_ch_changed)
        s.row(self.range_ch_box, label="Range")
        for lbl, key, lo, hi, fmt in (("From", "range.lo", 0, 100, "{:.0f}%"), ("To", "range.hi", 0, 100, "{:.0f}%"),
                                      ("Range softness", "range.feather", 0, 50, "{:.0f}%"),
                                      ("Mask blur", "mask_blur", 0, 50, "{:.0f} px")):
            adj_row(s, lbl, key, lo, hi, fmt)

        s = self._section("Brush", "masks")
        st = core.load_state()
        self.paint_btn = button("Paint", self.toggle_brush_tool,
                                "Paint this adjustment's mask: left-drag paints, right-drag erases, {paint.smaller} {paint.larger} size, "
                                "{paint.erase} erase, {develop.undo} undo, Esc ends")
        self.paint_btn.setCheckable(True)
        self.erase_chk = QtWidgets.QCheckBox("Erase")
        set_tip(self.erase_chk, "Paint away the mask instead (or hold the right mouse button; {paint.erase} switches)")
        s.row(even(2, self.paint_btn, self.erase_chk,
                   button("Undo stroke", self.brush_undo, "Take back the last brush stroke"),
                   button("Clear brush", self.brush_clear, "Remove all brush strokes of this adjustment")))
        self.brush_size_row = _tip(SliderRow(s, "Brush size", 0.2, 25, float(st.get("brush_size", 3.0)), "{:.1f}%",
                                             step=0.1), "Brush radius, in % of the photo's width ({paint.smaller} and {paint.larger} while painting)")
        self.brush_size_row.default = 3.0
        self.brush_size_row.moved.connect(lambda v: self.canvas.update())
        self.brush_size_row.done.connect(lambda v: core.save_state({"brush_size": float(v)}))
        self.brush_soft_row = _tip(SliderRow(s, "Brush softness", 0, 100, float(st.get("brush_soft", 50)), "{:.0f}%"),
                                   "How soft the brush's edge is")
        self.brush_soft_row.default = 50.0
        self.brush_soft_row.moved.connect(lambda v: self.canvas.update())
        self.brush_soft_row.done.connect(lambda v: core.save_state({"brush_soft": float(v)}))
        self.brush_flow_row = _tip(SliderRow(s, "Brush strength", 5, 100, float(st.get("brush_flow", 100)), "{:.0f}%"),
                                   "How strongly each stroke applies the adjustment (low: build it up)")
        self.brush_flow_row.default = 100.0
        self.brush_flow_row.done.connect(lambda v: core.save_state({"brush_flow": float(v)}))

    # ---- History
    def _build_history(self):
        s = self._section("Saved versions", "history")
        s.row(hint("Keep several edits of one photo, such as one in colour and one in black and white."))
        s.row(even(1, accent(button("Save this edit as a version...", self.save_version,
                                    "Keep the photo's edit as it is now under a name"))))
        self.version_list = QtWidgets.QListWidget()
        self.version_list.setObjectName("roomy")
        self.version_list.setFocusPolicy(Qt.TabFocus)          # (letters are Develop's shortcuts)
        self.version_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.version_list.setAccessibleName("Saved versions")
        self.version_list.itemDoubleClicked.connect(lambda _: self.use_version())
        self.version_list.currentRowChanged.connect(self._version_buttons)
        s.row(self.version_list)
        self.version_btns = [
            button("Use version", self.use_version, "Give the photo this version's edit ({develop.undo} goes back). "
                                                    "Double-clicking it does the same"),
            button("Update", self.update_version, "Replace the version with the photo's edit as it is now"),
            button("Rename...", self.rename_version), button("Delete", self.delete_version)]
        s.row(even(2, *self.version_btns))
        s = self._section("Steps", "history")
        s.row(hint("Newest first. Click a step to go back to it; the steps after it stay until you change something."))
        self.history_list = QtWidgets.QListWidget()
        self.history_list.setObjectName("roomy")
        self.history_list.setMinimumHeight(300)
        self.history_list.setFocusPolicy(Qt.TabFocus)
        self.history_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.history_list.setAccessibleName("Steps")
        for sig in (self.history_list.itemClicked, self.history_list.itemActivated):
            sig.connect(lambda it: self.go_to_step(it.data(Qt.UserRole)))
        s.row(self.history_list)
        self.clear_steps_btn = button("Clear steps", self.clear_steps, "Forget the steps. The photo's edit and its "
                                                                       "versions stay")
        s.row(even(1, self.clear_steps_btn))

    # ---- Export
    def _build_export(self):
        s = self._section("Save", "export", collapsible=False)
        self.fmt_box = QtWidgets.QComboBox()
        self.fmt_box.addItems(list(SAVE_FORMATS))
        self.fmt_box.setToolTip("TIFF and PNG keep 16 bits for GIMP, Photoshop, Krita, Affinity and others; "
                                ".ora keeps layers (GIMP, Krita)")
        self.fmt_box.currentTextChanged.connect(lambda _: self._size_allowed())
        s.row(self.fmt_box, label="Format")
        self.export_size_box = QtWidgets.QComboBox()
        self.export_size_box.addItems(list(BT.SIZES))
        self.export_size_box.setToolTip("Shrink the saved photo so its long edge has this many pixels "
                                        "(never enlarged)")
        s.row(self.export_size_box, label="Size")
        self.choices = ExportChoices(self, lambda name: self._section(name, "export", open_=False), self._mark_photo)
        self.choices.changed.connect(lambda: EO.save(self.choices.options()))
        s.row(self.choices.space, label="Colour")
        s.row(self.choices.sharpen_row, label="Sharpen")
        self.save_btn = accent(button("Save as...", self.save_dialog))
        self.save_btn.setMinimumHeight(38)
        s.row(self.save_btn)
        s.row(hint("Saved with this look, spots and crop. Your original is never changed."))
        s = self._section("Use this edit elsewhere", "export")
        self.gimp_btn = button("Send to GIMP", self.send_to_gimp,
                               "Save a full-size 16-bit TIFF with this look in <output>/GIMP and open it in GIMP")
        s.row(even(1, button("Apply to more photos and save...", self.batch_more,
                             "Give photos selected in the Library tab these settings and save them (Develop "
                             "selected); with none selected, the Library opens on this photo's folder so you "
                             "can pick them"), self.gimp_btn))
        self.layers_chk = QtWidgets.QCheckBox("Send to GIMP with layers")
        self.layers_chk.setChecked(bool(core.load_state().get("gimp_layers", False)))
        self.layers_chk.toggled.connect(lambda on: core.save_state({"gimp_layers": bool(on)}))
        self.layers_chk.setToolTip("Send a layered file (.ora) instead of a flat TIFF: the finished photo, "
                                   "the photo before the look, without spot removal, and the removed spots "
                                   "as a selection layer - for more work in GIMP or Krita")
        s.row(self.layers_chk)

    def _size_allowed(self):
        """Layered files and videos are saved at full size only."""
        layers = SAVE_FORMATS.get(self.fmt_box.currentText()) == ".ora"
        ok = not self.is_video() and not layers
        self.export_size_box.setEnabled(ok)
        self.choices.set_allowed(ok, "" if ok else ("Layered files are" if layers else "Videos are") +
                                 " saved without these")
        self.export_size_box.setToolTip("Shrink the saved photo so its long edge has this many pixels (never "
                                        "enlarged)" if ok else ("Layered files are" if layers else "Videos are") +
                                        " saved at full size")

    def _mark_photo(self):
        """For the watermark's preview: a function that draws the photo as it is now, small."""
        if self.src is None or self.analysis is None or self.loading:
            return None
        small, width = self.analysis, self.src.shape[1]
        steps = C.build_steps(self._eff_params(copy.deepcopy(self.params)), copy.deepcopy(self.action_steps),
                              self.headroom)
        mask = self._mask_ctx()

        def draw():
            if not steps:
                return small
            ctx = C.measure(steps, small, width, mask)
            return C.run_steps(small.copy(), steps, dict(ctx, scale=small.shape[1] / max(width, 1), full_width=width,
                                                         origin=(0, 0)))
        return draw

    def _update_light_label(self, info):
        """Warn when the RAW's own channel balance says the light had little infrared."""
        try:
            warn = LB.light_check(getattr(self, "_tag", ""), info.get("raw_stats"), self.meta)
        except Exception as e:
            core.alog(f"Develop: light check failed: {e}", "warning")
            warn = ""
        if info.get("raw_stats"):
            st = info["raw_stats"]
            core.alog(f"Develop: raw channels R {st.get('R')} G {st.get('G')} B {st.get('B')} "
                      f"(tag {getattr(self, '_tag', '') or '-'}) -> {'little infrared' if warn else 'ok'}")
        self.light_lbl.setText(warn)
        self.light_lbl.setVisible(bool(warn))

    def _all(self, open_):
        for s in self.sections:
            s.set_open(open_)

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
            self.params["skin"] = None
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
        self.params = dict(C.default_params(), gamut=self.params["gamut"], mono_raw=self.params["mono_raw"])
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

    # ================================================================ per-photo settings
    def _snapshot(self):
        return {"params": copy.deepcopy(self.params), "steps": copy.deepcopy(self.action_steps),
                "action_label": self.action_label, "look": self.preset_box.currentText(),
                "raw_wb": self.rawwb_box.currentText(), "engine": self.engine_box.currentText(),
                "highlights": self.hl_box.currentText(), "trim": copy.deepcopy(self.trim())}

    def _apply_snapshot(self, d, path=None, reprep=True):
        """Put a saved edit back into the controls (no reload, no preview). path: the
        photo or video the edit belongs to (its own saved video cut comes back too)."""
        self.params = C.merge_params(copy.deepcopy(d.get("params") or {}))
        self.action_steps = copy.deepcopy(d.get("steps") or [])
        self.action_label = d.get("action_label", "")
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
                self._soft_gamut(), bool(self.params.get("mono_raw")))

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
        if self._cur_adj() is None and self.canvas.tool in (self.mask_tool, self.brush_tool):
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

    def busy_tasks(self):
        out = []
        if self.loading:
            out.append((f"Developing {getattr(self, '_loading_name', 'a photo')} (Develop tab)", True))
        if self._saving:
            out.append((f"Saving {Path(self._saving).name} (Develop tab)", True))
        if self._dust_stop is not None:
            out.append(("Making a dust map (Develop tab)", True))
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

    def paste_settings(self):
        if not self._clip_settings or self.src is None:
            self.status.emit("Copy settings from a photo first.")
            return
        self._take_settings(self._clip_settings, what=f"Pasted from {self._clip_name}")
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
        new, left = EC.merge(self._snapshot(), self._clip_settings, d.parts())
        self._take_settings(new, what=f"Pasted part of {self._clip_name}")
        self.autosave_timer.start()
        core.alog(f"Develop: pasted {', '.join(d.parts())} onto {self.src_info.get('path')}")
        self.status.emit("Pasted." if not left else "Pasted, except the " + " and ".join(left) +
                         ": they are placed for a photo of another size.")

    def _take_settings(self, settings, path=None, what=""):
        """Give the open photo another edit, as one step that can be undone."""
        self._commit_edit()
        before = self._raw_settings()
        self.selected_adj = None
        self._apply_snapshot(settings, path)
        self._fill_adj_list()
        if self.canvas.tool in (self.mask_tool, self.brush_tool):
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
        """How the RAW file is decoded: (strong colours squeezed in, black and white)."""
        return self._soft_gamut(), bool(self.params.get("mono_raw"))

    def _decoded_otherwise(self):
        """Whether the photo on screen was decoded with other settings than chosen now."""
        i = self.src_info
        return "soft_gamut" in i and (bool(i["soft_gamut"]) != self._soft_gamut() or
                                      (bool(self.params.get("mono_raw")) != i.get("mono_wanted", False)))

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
        return self._predict_gamut(path), bool(((rs or {}).get("params") or {}).get("mono_raw"))

    @staticmethod
    def _pf_key(path, mp, raw_wb, hr, how=(False, False)):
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

    def _pf_run(self, job, path, mp, raw_wb, how=(False, False)):
        while True:
            t0 = time.time()
            try:
                job["result"] = C.load_photo(path, mp, raw_wb=raw_wb, headroom=C.RAW_HEADROOM,
                                               soft_gamut=how[0], mono=how[1])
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
                                                               "open (TIFF, DNG, NEF and other RAW, JPEG, PNG, "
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
        self._loading_name = path.name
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
                self.params["mono_raw"] = False
                self.sync_controls()
        raw_wb = self._raw_wb_value()
        soft, mono = self._decoding()
        use_dt = self._engine() == "darktable" and H.is_raw(path)
        dt = self.darktable() if use_dt else None
        if use_dt and dt is None:
            self.status.emit("Darktable isn't set up (Settings > Outside programs) - developing with Unveil.")
            use_dt = False
        dt_ev = float(self.params.get("exposure", 0)) if (use_dt and keep_view) else 0.0
        hl = DT.HIGHLIGHT_MODES.get(self.hl_box.currentText(), 5)
        self._keep_view = keep_view
        self._restored = restored
        if self.crop_mode:
            self._leave_crop_mode(reprep=False)
        prep_params = copy.deepcopy(self.params)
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
                    if H.is_raw(path):
                        ahead = self._take_prefetch(self._pf_key(path, mp, raw_wb, hr, (soft, mono)))
                        if ahead is not None:
                            return ahead
                    return C.load_photo(path, mp, raw_wb=raw_wb, headroom=hr, soft_gamut=soft, mono=mono)

                try:
                    img, info = decode(mp)
                except H.MapDamaged as e:                # the photo itself is fine: open it without the map
                    img, info = decode(None)
                    info["map_problem"] = str(e)
                core.alog(f"Develop: {path.name} decoded in {time.time() - t0:.1f}s")
                info["mono_wanted"] = mono
                meta = LN.meta_for(path)
                try:
                    dust = DM.spots_for(img, path)
                except Exception as e:
                    core.alog(f"Develop: dust map not used for {path}: {e}", "warning")
                    dust = []
                extras = LN.prepare_extras(prep_params, meta)
                stages = {}
                work = C.prepare(img, prep_params, dust if prep_params.get("auto_dust") else [], extras, stages)
                info["_base"], info["_dust"] = img, dust
                info["_base_lc"] = stages.get("lens", img)
                info["_lc_key"] = lens_key(prep_params, dust)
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
            rep += " - THE FILE IS CUT OFF: part of the photo is missing"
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
        self.status.emit(f"Hot pixels weren't removed: {info['map_problem']}." if info.get("map_problem") else
                         f"Loaded {info['name']}{wbtxt} in {secs:.1f} s.")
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
        wanted, self._film_wanted = self._film_wanted, None
        if wanted is not None:
            QtCore.QTimer.singleShot(0, lambda: self.load(wanted[0], fresh=wanted[1]))
        elif new_photo and self.tool == "crop" and not self.crop_mode and not self.is_video():
            self.toggle_crop(True)
        if self.isVisible() and not isinstance(QtWidgets.QApplication.focusWidget(), QtWidgets.QLineEdit):
            self.canvas.setFocus()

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
        if folder.is_dir():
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
                self.bridge.message.emit("saved", (f, time.time() - t0))
            except Exception as e:
                core.alog(f"Develop: save failed: {e}", "error", exc=True)
                self.bridge.message.emit("save_error", e)
        self.status.emit(f"Saving, long edge {edge} pixels..." if edge else "Saving at full resolution...")
        threading.Thread(target=work, daemon=True).start()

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
                                       if k not in PER_PHOTO + ("gamut", "mono_raw")):
                look = "edited"
        return "".join(ch if ch.isalnum() else "_" for ch in look.split(" (")[0]).strip("_")[:30] or "color"

    # ================================================================ videos
    def _video_mode(self, on):
        self.vid_row.setVisible(on)
        self._size_allowed()
        for sec in (self.sec_spots, self.sec_dust, self.sec_flat, self.sec_crop, self.sec_lens):
            sec.setEnabled(not on)
            sec.setToolTip("Spots, crop and lens correction are for photos (Detail, masks and the look work on "
                           "videos)" if on else "")
        if on:
            self.toggle_spot_tool(False)
            if self.crop_mode:
                self._leave_crop_mode(reprep=False)
        self.fmt_box.setEnabled(not on)
        self.fmt_box.setToolTip("Videos are saved as MP4 (H.264)" if on else "")
        if self._video_stop is None:
            self.save_btn.setText("Save video as..." if on else "Save as...")

    def _vid_label(self, pos):
        m = self.src_info.get("video") or {}
        fps = m.get("fps") or 24
        s = pos / fps
        self.vid_lbl.setText(f"{int(s // 60)}:{s % 60:04.1f}  (frame {pos + 1} of {m.get('frames', 0)})")

    def _cur_path(self):
        return str(Path(self.src_info["path"])) if getattr(self, "src_info", None) else ""

    def trim(self):
        """[first, last] frame to save of the open video, or None for all of it."""
        return self._trims.get(self._cur_path()) if self.is_video() else None

    def _set_trim(self, which):
        if not self.is_video():
            return
        n = (self.src_info.get("video") or {}).get("frames", 0)
        key = self._cur_path()
        if which is None:
            self._trims.pop(key, None)
        else:
            t = list(self._trims.get(key) or [0, max(0, n - 1)])
            t[which] = self.vid_slider.value()
            if t[0] > t[1]:                          # start after the end (or the other way): move the other
                t[1 - which] = t[which]
            self._trims[key] = t
        self._show_trim()
        self.autosave_timer.start()
        self.undo_timer.start()

    def _show_trim(self):
        t = self.trim()
        m = (self.src_info.get("video") or {}) if getattr(self, "src_info", None) else {}
        fps = m.get("fps") or 24
        if not t:
            self.trim_lbl.setText("")
            self.trim_clear_btn.setEnabled(False)
            return
        f = lambda k: f"{int(k / fps // 60)}:{k / fps % 60:04.1f}"
        self.trim_lbl.setText(f"saves {f(t[0])}-{f(t[1] + 1)} ({(t[1] - t[0] + 1) / fps:.1f} s)")
        self.trim_clear_btn.setEnabled(True)

    def _vid_slider_moved(self, pos):
        if self.is_video():
            self._vid_label(pos)
            if not self.vid_slider.isSliderDown():
                self.vid_timer.start()              # clicks and arrow keys: show it after a pause

    def _seek(self, pos):
        """Show another frame of the video (settings stay as they are)."""
        if not self.is_video():
            return
        self.vid_timer.stop()
        self.seek_token += 1
        token, path = self.seek_token, self.src_info["path"]

        def work():
            try:
                img = V.read_frame(path, pos)
                self.bridge.message.emit("video_frame", (token, pos, img))
            except Exception as e:
                core.alog(f"Develop: couldn't read frame {pos} of {path}: {e}", "warning")
                self.bridge.message.emit("render_error", e)
        threading.Thread(target=work, daemon=True).start()

    def _show_video_frame(self, token, pos, img):
        if token != self.seek_token or not self.is_video() or img.shape != self.src.shape:
            return
        self.src = self.base = self.base_lc = img
        self._lc_key = None
        self.src_info["frame"] = pos
        self.src_ver += 1
        self.levels = {}
        self.request(True)

    def _save_video_dialog(self):
        src = Path(self.src_info["path"])
        look = self._look_slug()
        stem = src.stem[:-6] if src.stem.endswith("_clean") else src.stem
        out = core.load_settings().get("output")
        out_dir = Path(out) / "Color" if out else src.parent
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            out_dir = src.parent
        ff = V.ffmpeg()
        ext = V.out_suffix(src, ff)
        if not ff:
            self.status.emit("ffmpeg isn't set up (Settings tab): the video will be saved without sound.")
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save video with this look",
                                                     str(out_dir / f"{stem}_{look}{ext}"),
                                                     f"Video (*{ext});;All files (*)")
        if not f:
            return
        if Path(f).resolve() in (src.resolve(), Path(self.src_info.get("original") or src).resolve()):
            QtWidgets.QMessageBox.critical(self, "Save", "Choose a different name - the video itself is never "
                                                         "overwritten.")
            return
        steps = C.build_steps(self._eff_params(self.params), self.action_steps)
        ctx, params = self._ctx(steps), copy.deepcopy(self.params)
        self._saving = f
        self._video_stop = threading.Event()
        stop = self._video_stop
        self.save_btn.setText("Stop video export")
        self.gimp_btn.setEnabled(False)
        core.alog(f"Develop: saving video {src} -> {f}")
        n = (self.src_info.get("video") or {}).get("frames", 0)
        trim = self.trim()
        if trim:
            n = trim[1] - trim[0] + 1
        self.status.emit(f"Saving the video ({n} frames)...")

        def work():
            t0 = time.time()
            try:
                ctx.update(V.video_context(src, params))
                note = V.export(src, f, steps, ctx, stop=stop, trim=trim,
                                progress=lambda d, n_: self.bridge.message.emit("video_progress", (d, n_, t0)))
                self.bridge.message.emit("video_saved", (f, note, time.time() - t0))
            except Exception as e:
                core.alog(f"Develop: video save failed: {e}", "error", exc=True)
                self.bridge.message.emit("video_saved", (f, f"failed: {plain_reason(e, src)}", time.time() - t0))
        threading.Thread(target=work, daemon=True, name="video-export").start()

    def _video_saved(self, f, note, secs):
        self._saving = None
        self._video_stop = None
        self.save_btn.setEnabled(True)
        self.gimp_btn.setEnabled(True)
        self._video_mode(self.is_video())
        if note == "stopped":
            self.status.emit("Video export stopped - nothing was saved.")
        elif note.startswith("failed"):
            self.status.emit(f"Saving the video {note} - details in the log.")
        else:
            self.status.emit(f"Saved {Path(f).name} ({secs:.0f} s) in {Path(f).parent}" + (f" - {note}" if note else ""))
        core.alog(f"Develop: video {f}: {note or 'saved'} in {secs:.1f}s")
        if note == "stopped":
            self.notice.emit("Video export stopped", "Nothing was saved.", secs, True)
        elif note.startswith("failed"):
            self.notice.emit("Video export failed", f"{Path(f).name}: {note}", secs, True)
        else:
            self.notice.emit("Video export finished", f"Saved {Path(f).name}" + (f" - {note}" if note else ""),
                             secs, False)

    def send_to_gimp(self):
        """Save this photo with its look as a 16-bit TIFF in <output>/GIMP and open it in GIMP."""
        self.flush_settings()
        if self.src is None:
            QtWidgets.QMessageBox.information(self, "GIMP", "Open a photo first.")
            return
        src = Path(self.src_info["path"])
        look = self._look_slug()
        stem = src.stem[:-6] if src.stem.endswith("_clean") else src.stem
        out = core.load_settings().get("output")
        out_dir = Path(out) / "GIMP" if out else src.parent / "GIMP"
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.status.emit(f"Can't make the folder {out_dir}: {plain_reason(e)}.")
            return
        ext = ".ora" if self.layers_chk.isChecked() else ".tif"
        f = out_dir / f"{stem}_{look}{ext}"
        if f.resolve() == src.resolve():
            f = out_dir / f"{stem}_{look}_2{ext}"
        job = self._save_job()
        job["legend"] = False                     # GIMP gets just the photo
        self.gimp_btn.setEnabled(False)
        self._saving = str(f)

        def work():
            try:
                self._write(job, f, src)
                self.bridge.message.emit("to_gimp", str(f))
            except Exception as e:
                core.alog(f"Develop: send to GIMP failed: {e}", "error", exc=True)
                self.bridge.message.emit("save_error", e)
        self.status.emit("Saving a 16-bit TIFF for GIMP...")
        threading.Thread(target=work, daemon=True).start()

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
        extras = LN.prepare_extras(p, job.get("meta") or {})
        info = {}
        out = BT.render(job["base"], p, job.get("action_steps") or [], job.get("src") or src,
                        job.get("headroom", 1.0), meta=job.get("meta") or {}, dust=job["dust"],
                        progress=progress, extras=extras, info=info)
        if f.suffix.lower() != ".ora":
            EO.save_photo(f, BT.resize_long(out, job.get("long_edge", 0)), src, job.get("options"),
                          meta=job.get("meta") or None)
            if job.get("legend", True):
                BT.save_legends(f, info)
            return
        stages = {}
        work = C.prepare(job["base"], p, job["dust"], extras, stages)
        steps = job["steps"]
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
            if kind not in ("dust", "fill") and "sx" in sp:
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
            if p.get("spots"):
                core.alog("Develop: spots made on a photo of another shape were dropped")
            p["spots"], p["spots_ref"] = [], [W, H_]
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
        sp = {"x": round((bx - W / 2) / k, 2), "y": round((by - H_ / 2) / k, 2), "r": round(r / k, 2), "kind": kind}
        if kind != "dust":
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
        spots = self.params.get("spots") or []
        if self.selected_spot is None or self.selected_spot >= len(spots) or self.base is None:
            return
        sp = spots[self.selected_spot]
        kind = SPOT_KINDS.get(self.kind_box.currentText(), "heal")
        if kind == sp.get("kind") or sp.get("kind") == "fill":
            return
        self._spot_history.append(("edit", (self.selected_spot, copy.deepcopy(sp))))
        sp["kind"] = kind
        if kind != "dust" and "sx" not in sp:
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
        inv = dict({v: k.lower() for k, v in SPOT_KINDS.items()}, fill="filled")
        self.spots_lbl.setText(f"{len(spots)} spot{'s' if len(spots) != 1 else ''} removed (" +
                               ", ".join(f"{n} {inv.get(k, k)}" for k, n in kinds.items()) + ").")

    def toggle_spot_tool(self, on=None):
        on = self.spot_btn.isChecked() if on is None else bool(on)
        if on and (self.base is None or self.is_video()):
            on = False
        self.spot_btn.blockSignals(True)
        self.spot_btn.setChecked(on)
        self.spot_btn.blockSignals(False)
        if on:
            if self.crop_mode:
                self._leave_crop_mode()
            self._brush_btn_off()
            self.toggle_fill_tool(False)
            self.canvas.set_tool(self.spot_tool)
            self.canvas.setFocus()
            self._tool_hint(SC.fill("Click each spot to remove it. Shift+drag pans, {paint.smaller} {paint.larger} size, "
                                     "right-click removes, Esc ends."))
        elif self.canvas.tool is self.spot_tool:
            self.canvas.set_tool(None)
            self.selected_spot = None
        else:
            self.toggle_fill_tool(False)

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

    # ================================================================ crop
    def toggle_crop(self, on=None):
        on = self.crop_btn.isChecked() if on is None else bool(on)
        if on and (self.base is None or self.is_video()):
            on = False
        if not on:
            self._leave_crop_mode()
            return
        self.crop_btn.blockSignals(True)
        self.crop_btn.setChecked(True)
        self.crop_btn.blockSignals(False)
        self.toggle_spot_tool(False)
        W, H_ = self._base_wh()
        self._ref_scale()
        p = self.params
        ang = float(p.get("angle", 0) or 0)
        ar = self.crop_aspect()
        self._crop_edit = list(p["crop"]) if p.get("crop") else (
            R.auto_crop(W, H_, ang, ar, self._persp()) if (abs(ang) > 1e-3 or self._persp() or
                                                           (ar and abs(ar - W / H_) > 1e-3)) else [0, 0, 1, 1])
        self.crop_mode = True
        self._brush_btn_off()
        self.canvas.set_tool(self.crop_tool)
        self.canvas.setFocus()
        self._tool_hint("Drag the box's corners or edges, or drag inside it. Done (or Esc) shows the result.")
        self._reprep()

    def _leave_crop_mode(self, reprep=True):
        self.crop_btn.blockSignals(True)
        self.crop_btn.setChecked(False)
        self.crop_btn.blockSignals(False)
        was = self.crop_mode
        self.crop_mode = False
        self._crop_edit = None
        if self.canvas.tool is self.crop_tool:
            self.canvas.set_tool(None)
        if was and reprep:
            self._reprep()

    def crop_rect(self):
        return self._crop_edit or [0, 0, 1, 1]

    def crop_aspect(self):
        a = ASPECTS.get(self.aspect_box.currentText(), "orig")
        if a == "orig":
            if self.base is None:
                return None
            W, H_ = self._base_wh()
            return W / H_
        return a

    def set_crop(self, rect, final=False):
        self._crop_edit = list(rect)
        if final and self.base is not None:
            W, H_ = self._base_wh()
            ang = float(self.params.get("angle", 0) or 0)
            rect = R.fit_crop(W, H_, ang, rect, self._persp())
            self._crop_edit = rect
            full = [round(v, 5) for v in rect] == [0, 0, 1, 1] and abs(ang) < 1e-3 and not self._persp()
            self.params["crop"] = None if full else [round(float(v), 6) for v in rect]
            self._update_crop_label()
            self.autosave_timer.start()
            self._commit_edit()
        self.canvas.update()

    def _aspect_changed(self, *_):
        self.params["aspect"] = self.aspect_box.currentText()
        if self.base is None:
            return
        ar = self.crop_aspect()
        W, H_ = self._base_wh()
        ang = float(self.params.get("angle", 0) or 0)
        self._ref_scale()
        if ar is not None:
            if abs(ar - W / H_) < 1e-3 and abs(ang) < 1e-3 and not self._persp() and not self.crop_mode:
                self.params["crop"] = None
            else:
                self.params["crop"] = [round(float(v), 6) for v in R.auto_crop(W, H_, ang, ar, self._persp())]
        if self.crop_mode:
            self._crop_edit = list(self.params["crop"] or [0, 0, 1, 1])
            self.canvas.update()
            self._update_crop_label()
            self.autosave_timer.start()
            self._commit_edit()
        else:
            self._reprep()

    def _angle_changed(self, quick):
        if self.base is None:
            return
        W, H_ = self._base_wh()
        self._ref_scale()
        ang = float(self.params.get("angle", 0) or 0)
        if self.params.get("crop"):
            self.params["crop"] = [round(float(v), 6) for v in R.fit_crop(W, H_, ang, self.params["crop"],
                                                                           self._persp())]
        if self.crop_mode:
            ar = self.crop_aspect()
            self._crop_edit = list(self.params["crop"]) if self.params.get("crop") else (
                R.auto_crop(W, H_, ang, ar, self._persp()) if (abs(ang) > 1e-3 or self._persp()) else [0, 0, 1, 1])
        self._update_crop_label()
        if quick:
            self.prep_timer.start()
        else:
            self._reprep()

    def _measure(self, text, work, done):
        """Run work() in the background, then done(its result) here if the photo is still open.
        Only the newest one counts."""
        self._measuring = token = object()
        base = self.base
        self.status.emit(text)

        def run():
            got = None
            try:
                got = work()
            except Exception as e:
                core.alog(f"Develop: measuring the photo failed: {e}", "warning", exc=True)
            self.bridge.message.emit("measured", (token, base, done, got))
        threading.Thread(target=run, daemon=True, name="develop-measure").start()

    def _measured(self, token, base, done, got):
        if token is self._measuring and base is self.base and not self.loading:
            done(got)

    def auto_straighten(self, *_):
        if self.base is None or self.is_video():
            return
        lc = self._lc()
        self._measure("Looking for a horizon or upright lines...", lambda: R.auto_straighten(lc), self._straightened)

    def _straightened(self, a):
        if a is None:
            self.status.emit("Couldn't find a clear horizon or upright lines to level by.")
            return
        self.params["angle"] = float(a)
        self.sliders["angle"].set_value(float(a))
        self.status.emit(f"Turned {a:+.2f}° to level the photo.")
        core.alog(f"Develop: auto straighten {a:+.2f}")
        self._angle_changed(False)

    def reset_crop(self, *_):
        self.params.update(angle=0.0, crop=None, aspect="Original", persp_v=0.0, persp_h=0.0)
        for k in ("angle", "persp_v", "persp_h"):
            self.sliders[k].set_value(0.0)
        self.aspect_box.setCurrentText("Original")
        if self.crop_mode:
            self._crop_edit = [0, 0, 1, 1]
        self._update_crop_label()
        self._reprep()

    def _update_crop_label(self):
        if self.base is None:
            self.crop_lbl.setText("")
            return
        W, H_ = self._base_wh()
        p = self.params
        ang = float(p.get("angle", 0) or 0)
        crop = self._crop_edit if self.crop_mode else p.get("crop")
        if R.place(0, 0, p.get("spots_ref") or (W, H_), W, H_) is None:
            self.crop_lbl.setText("The crop was made on a photo of another shape and isn't used here.")
        elif R.is_identity(W, H_, ang, crop, self._persp()):
            self.crop_lbl.setText(f"Not cropped ({W} x {H_}).")
        else:
            _, ow, oh = R.geometry(W, H_, ang, crop, self._persp())
            self.crop_lbl.setText(f"Result {ow} x {oh} from {W} x {H_}" + (f", turned {ang:+.2f}°" if abs(ang) > 1e-3 else ""))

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

    def _fill_lens_box(self):
        self.lens_box.blockSignals(True)
        self.lens_box.clear()
        try:
            cam, cands = LN.lens_choices(self.meta) if self.meta else (None, [])
            d = LN.db()
        except Exception:
            cam, cands, d = None, [], None
        best = cands[0]["model"] if cands else None
        self.lens_box.addItem(f"Automatic: {best}" if best else "Automatic (lens not recognised)", "")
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
        try:
            for name, info in LN.flats():
                bits = [x for x in (info.get("camera"), info.get("lens"),
                                    f"{info['focal']:.0f} mm" if info.get("focal") else "",
                                    f"f/{info['fnumber']:g}" if info.get("fnumber") else "") if x]
                self.flat_box.addItem(f"{name} ({', '.join(bits)})" if bits else name, name)
        except Exception:
            pass
        i = self.flat_box.findData(self.params.get("flat") or "")
        self.flat_box.setCurrentIndex(max(0, i))
        self.flat_box.blockSignals(False)

    def _lens_changed(self, *_):
        self.params.update(lens_on=self.lens_chk.isChecked(), lens_name=self.lens_box.currentData() or "",
                           lens_dist=self.lens_dist_chk.isChecked(), lens_tca=self.lens_tca_chk.isChecked(),
                           lens_vig=self.lens_vig_chk.isChecked())
        if self.lens_chk.isChecked() and not LN.db():
            self.status.emit("No lens database found - install darktable (it brings lensfun's), or put lensfun "
                             "XML files in the data folder's 'lensfun' folder.")
        self._reprep()

    def _flat_changed(self, *_):
        self.params["flat"] = self.flat_box.currentData() or ""
        self._reprep()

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
        self._hot_token = token
        self.hot_btn.setEnabled(False)
        self.status.emit("Looking for a hotspot...")

        def work():
            import ir_lens as L
            got = None
            try:
                img = base
                if p.get("flat"):
                    flat = LN.prepare_extras(p, meta).get("flat")
                    img = L.apply_flat(img, flat, float(p.get("flat_strength", 100)) / 100)
                got = L.find_hotspot(img)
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
        self._set_hotspot(hot_size=got["size"], hot_blue=got["blue"], hot_green=got["green"])
        self.status.emit("Hotspot colour removed. " + ("Adjust Brightness if the middle is still too light."
                         if got["even"] else "The photo was hard to measure, so check the result and adjust Colour."))

    def make_flat(self, *_):
        start = str(Path(self.src_info["path"]).parent) if self.src_info.get("path") else ""
        exts = " ".join(f"*{e}" for e in sorted(core.PHOTO_EXTS))
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Photos of an evenly lit target (same lens, filter, focal length, aperture)", start,
            f"Photos ({exts});;All files (*)")
        if not files:
            return
        m = LN.meta_for(files[0])
        guess = " ".join(str(x) for x in (m.get("camera"), self.family or "",
                                           f"{m['focal']:.0f}mm" if m.get("focal") else "",
                                           f"f{m['fnumber']:g}" if m.get("fnumber") else "") if x)
        name, ok = QtWidgets.QInputDialog.getText(self, "Flat field", "Name for this flat field:", text=guess.strip())
        if not ok or not name.strip():
            return
        mp = core.load_settings().get("map")
        mp = mp if mp and Path(mp).is_file() else None
        base = self.base
        self.status.emit(f"Making the flat field from {len(files)} photos...")

        def work():
            try:
                info = LN.make_flat(name.strip(), files, mp)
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
            self.status.emit(f"Flat field '{info['name']}' made. Choose it in Lens correction to use it.")
            return
        self.params["flat"] = info["name"]
        self._fill_flat_box()
        self.status.emit(f"Flat field '{info['name']}' made from {info['photos']} photos (corners at "
                         f"{info['corner'] * 100:.0f}% of the centre) and switched on for this photo.")
        self._reprep()

    def delete_flat(self, *_):
        name = self.flat_box.currentData()
        if not name:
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
        n = len([sh for sh in a.get("shapes") or [] if sh.get("type") != "brush"])
        bs = sum(len(sh.get("strokes") or []) for sh in a.get("shapes") or [] if sh.get("type") == "brush")
        self.adj_lbl.setText(f"{n} shape{'s' if n != 1 else ''}" + (f", {bs} brush stroke{'s' if bs != 1 else ''}" if bs else "") + (", colour range" if rng.get("channel", "none") != "none" else "")
                             + (" - whole photo" if not n and not bs and rng.get("channel", "none") == "none" else "")
                             + ". Double-click the name to rename. Shift+drag pans while editing.")

    def _adj_selected(self, row):
        self.selected_adj = row if row >= 0 else None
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

    def add_adjustment(self, shape=None):
        if self.base is None or self.is_video():
            return
        self._ref_scale()
        n = len(self._adjs()) + 1
        name = {"gradient": "Gradient", "ellipse": "Ellipse", "brush": "Brush"}.get(shape, "Range") + f" {n}"
        a = {"name": name, "on": True, "shapes": [], "range": {"channel": "none", "lo": 0.0, "hi": 1.0, "feather": 0.1},
             "invert": False, "opacity": 100, "mask_blur": 0}
        if shape is None:
            a["range"] = {"channel": "lum", "lo": 0.6, "hi": 1.0, "feather": 0.1}
        self._adjs().append(a)
        self.selected_adj = len(self._adjs()) - 1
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
        _, k = self._ref_scale()
        W, _H = self._base_wh()
        r_store = float(self.brush_size_row.value()) / 100.0 * W / max(k, 1e-9)
        pts = []
        for x, y in view_pts:
            q = self._store_pt(x, y)
            if not pts or math.hypot(q[0] - pts[-1][0], q[1] - pts[-1][1]) >= r_store * 0.2:
                pts.append([round(q[0], 1), round(q[1], 1)])
        last = self._store_pt(*view_pts[-1])
        if len(view_pts) > 1 and (pts[-1][0], pts[-1][1]) != (round(last[0], 1), round(last[1], 1)):
            pts.append([round(last[0], 1), round(last[1], 1)])
        sh = self._brush_shape(create=True)
        if sh is None:
            return
        sh["strokes"].append({"pts": pts, "r": round(r_store, 2), "feather": round(self.brush_softness(), 3),
                              "strength": round(float(self.brush_flow_row.value()) / 100.0, 3), "erase": bool(erase)})
        self._show_adj()
        self.request(True)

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
        if self._cur_adj() is None:
            self.status.emit("Pick or add an adjustment first.")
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
        if self.canvas.tool is self.mask_tool:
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
        key = lens_key(p, self.dust_spots)
        # same camera settings: the lens-corrected photo and its noise model are kept,
        # only spots and straighten / crop are redone
        cached = (self.base_lc, self.nlf) if (key == self._lc_key and self.base_lc is not None
                                              and self.base_lc.shape == base.shape) else None

        def work():
            if token != self.prep_token:
                return                                   # a newer change is on its way
            try:
                extras = LN.prepare_extras(p, meta)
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
        z, ox, oy, cw, ch = self.canvas.view()
        _, params, steps = self._trying or (None, self.params, self.action_steps)
        with self.req_lock:
            self.req = {"params": self._eff_params(copy.deepcopy(params)), "steps": copy.deepcopy(steps),
                        "clip": self.clip_chk.isChecked(),
                        "zoom": z, "ox": ox, "oy": oy, "cw": cw, "ch": ch, "quick": not full,
                        "original": self.orig_chk.isChecked(), "src": self.src, "ver": self.src_ver,
                        "split": self.split_chk.isChecked() and not self.crop_mode, "outclip": self.hist.show_clip,
                        "visualize": self.vis_chk.isChecked(), "an": self.analysis,
                        "headroom": self.headroom, "nlf": self.nlf, "maskctx": self._mask_ctx(),
                        "mask_show": self._mask_shown(), "mask_index": self.selected_adj or 0}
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
        if r.get("mask_show") and not r.get("visualize"):
            import ir_tone as T
            li = next((i for i, st in enumerate(steps) if st.get("op") == "local"), len(steps))
            pre = self._run_range(C.to_float(lv[b0:b1, a0:a1]), steps, ctx, 0, li) if not r["original"] \
                else C.to_float(lv[b0:b1, a0:a1])
            before_adj = [a for a in (r["params"].get("local") or [])[:max(0, r.get("mask_index", 0))]
                          if a.get("on", True)]
            if before_adj:
                pre = T.op_local(pre, before_adj, ctx)
            reg = pre[sy0 - b0:sy0 - b0 + (sy1 - sy0), sx0 - a0:sx0 - a0 + (sx1 - sx0)]
            mctx = dict(ctx, origin=(sx0, sy0))
            m = T.mask_preview(r["mask_show"], reg, mctx)
            if m.shape[1] != dw or m.shape[0] != dh:
                m = cv2.resize(m, (dw, dh), interpolation=cv2.INTER_LINEAR)
            out = out * (1 - 0.55 * m[..., None]) + np.array([1.0, 0.1, 0.1], np.float32) * (0.55 * m[..., None])
        part = lv[sy0:sy1, sx0:sx1]

        def finish(img):
            v = (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)
            return self._clip_overlay(v, part, dw, dh, hr) if r.get("clip") else v
        rgb = finish(out)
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

    def _on_message(self, kind, payload):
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
        elif kind == "loaded":
            self._loaded(*payload)
        elif kind == "prepared":
            self._prepared(*payload)
        elif kind == "hist":
            self.hist.set_data(*payload)
        elif kind == "hotspot":
            self._hotspot_done(*payload)
        elif kind == "measured":
            self._measured(*payload)
        elif kind == "flat_done":
            self._flat_done(*payload)
        elif kind == "dustmap":
            self._dustmap_done(*payload)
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
        elif kind == "provisional":
            self._provisional(*payload)
        elif kind == "load_error":
            self._load_failed(*payload)
        elif kind == "video_frame":
            self._show_video_frame(*payload)
        elif kind == "video_progress":
            d, n, t0 = payload
            el = time.time() - t0
            left = el / max(d, 1) * (n - d)
            self.status.emit(f"Saving the video... {d} of {n} frames ({d / max(n, 1) * 100:.0f}%), "
                             f"about {left / 60:.0f} min {left % 60:.0f} s left")
        elif kind == "video_saved":
            self._video_saved(*payload)
        elif kind == "save_progress":
            self.status.emit(f"Saving... {payload * 100:.0f}%")
        elif kind == "saved":
            f, secs = payload
            self._saving = None
            self.save_btn.setEnabled(True)
            self.status.emit(f"Saved {Path(f).name} ({secs:.1f} s) in {Path(f).parent}")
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
            self.status.emit(f"Preview problem: {payload} - details in the log.")

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self.canvas.picking:
            self._end_pick()
            return
        if e.key() == Qt.Key_Escape and (self.crop_mode or self.canvas.tool is not None):
            if self.crop_mode:
                self.toggle_crop(False)
            elif self.canvas.tool is self.mask_tool:
                self.mask_tool.adding = None
                self.canvas.set_tool(None)
            elif self.canvas.tool is self.brush_tool:
                self.toggle_brush_tool(False)
            else:
                self.toggle_spot_tool(False)
            return
        do = SC.find(key_text(e), "develop", "photo")
        act = {"look": lambda: self.show_tool("look"), "adjust": lambda: self.show_tool("adjust"),
               "crop": lambda: self.show_tool("crop"), "retouch": lambda: self.show_tool("retouch"),
               "masks": lambda: self.show_tool("masks"), "history": lambda: self.show_tool("history"),
               "export": lambda: self.show_tool("export"), "undo": self.undo, "redo": self.redo,
               "copy": self.copy_settings, "paste": self.paste_settings, "pick": self.toggle_pick,
               "split": self.split_chk.toggle, "clipping": self.clip_chk.toggle, "full_screen": self.view_large,
               "previous": lambda: self.film.step(-1), "next": lambda: self.film.step(1),
               "split_left": lambda: self.canvas.set_divider(self.canvas.divider - 0.02),
               "split_right": lambda: self.canvas.set_divider(self.canvas.divider + 0.02),
               "original": lambda: self._hold_original(e),
               }.get(do.partition(".")[2] if do else None)
        if do in ("develop.split_left", "develop.split_right") and self.canvas.before is None:
            act = None
        if do and do.startswith("photo."):
            act = lambda: self.canvas.zoom_key(do)
        if act is None or (e.isAutoRepeat() and do not in REPEATS):
            super().keyPressEvent(e)
        else:
            act()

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
        self.flush_settings()
        self.closing = True
        self.film.close_strip()
        self.req_event.set()
