"""How the Develop tab is laid out: the photo, the tools beside it and each tool's panel."""
from __future__ import annotations

import copy

from PySide6 import QtCore, QtWidgets

from . import core
from . import export_opts as EO
from . import library as LB
from . import develop_tools as DTL
from . import batch as BT
from . import smart_masks as SM
from .core import C
from .develop_panels import LookBrowser, ToolStrip
from .filmstrip import Filmstrip
from .export_panel import ExportChoices
from .widgets import (Section, SliderRow, FillSlider, ElideLabel, PhotoCanvas, Toast, WrapBar, accent, button, even,
                      hbox, hint, scroll_panel, set_style, set_tip, title, tool_button)
from .develop_common import (PANEL_MIN, SAVE_FORMATS, ASPECTS, SPOT_KINDS, RANGE_CHANNELS, ADJ_SLIDERS, TOOLS,
                             TITLES, TRACKS, _tip, _get)

Qt = QtCore.Qt


class LayoutPart:
    """Part of DevelopTab (develop_tab.py), which holds the state these methods work on."""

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
        self.header.layout().setContentsMargins(0, 0, 0, 0)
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
        self.film = Filmstrip(getattr(self.main, "library", None))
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
                                 "as new files; with none selected, the Library opens so you can pick them"),
                          button("Save edit file...", lambda: self.main.library.edit_files.save_open(),
                                 "Save this photo's edit in a file, to open in Unveil on your phone or another computer. "
                                 "The photo isn't in it"),
                          button("Open edit file...", lambda: self.main.library.edit_files.open(),
                                 "Use an edit from your phone or another computer. This photo and those in the Library's "
                                 "folder are recognised by what is in them")))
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
                if self._eye_kind() and self.canvas.tool is not self.spot_tool:
                    self._new_kind("Heal")            # red eyes only when asked for: here a click removes a spot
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
        if keep != "adjust":
            self.hdr_show_chk.setChecked(False)
        if self.canvas.picking:
            self._end_pick()
        if self.crop_mode and keep != "crop":
            self.toggle_crop(False)
        if keep != "retouch":
            self.toggle_spot_tool(False)
        if keep != "adjust":
            self.toggle_skin_paint(False)
            self.skin_show_chk.setChecked(False)
        if keep != "masks" and self.canvas.tool in (self.mask_tool, self.brush_tool, self.object_tool):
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
        set_style(self.light_lbl, "color: {warn};")
        self.light_lbl.setVisible(False)
        s.row(self.light_lbl)
        self.del_look_btn = button("Delete look", self.delete_look, "Delete the saved look that is in use")

        # which look is in use (its name, as the edits and the looks refer to it); the browser shows it
        self.preset_box = QtWidgets.QComboBox(self)
        self.preset_box.hide()
        self.looks = LookBrowser()
        self.mask_looks = LookBrowser()          # the same looks, for one mask (see _build_masks)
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
        s.row(even(1, button("My lenses...", self.my_lenses, "Lenses the camera doesn't recognise: add them, and search for a profile")))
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
        self.spot_btn = button("Remove spots (click on the photo)", lambda: self.toggle_spot_tool())
        self.spot_btn.setCheckable(True)
        set_tip(self.spot_btn, "Click a spot to remove it. Drag a circle to move it; drag its dashed source "
                                 "circle to copy from somewhere else. Right-click or {paint.remove} removes one, "
                                 "{paint.smaller} and {paint.larger} change the size, {develop.undo} undoes. Shift+drag pans.")
        s.row(self.spot_btn)
        self.eye_btn = button("Fix red eyes (click each pupil)", self.toggle_eye_tool)
        self.eye_btn.setCheckable(True)
        set_tip(self.eye_btn, "Click a pupil that is red, or that glows from the flash: Unveil finds its edge, darkens "
                                "it and keeps the small reflection of the light. If the circle doesn't fit, drag it or "
                                "press {paint.smaller} and {paint.larger}. Right-click or {paint.remove} takes one back.")
        s.row(self.eye_btn)
        self.blem_btn = button("Find blemishes on faces", self.find_blemishes,
                               "Finds faces and heals small dark spots on their skin. Eyes, nose and mouth are left out. "
                               "Moles and freckles can be found too: right-click a circle to keep that spot. A dog's face is "
                               "sometimes taken for a person's.")
        s.row(self.blem_btn)
        self.kind_box = QtWidgets.QComboBox()
        self.kind_box.addItems(list(SPOT_KINDS))
        self.kind_box.setToolTip("Heal: copies texture from nearby and matches it to the surroundings "
                                 "(most spots). Clone: copies exactly. Dust shadow: only lifts the "
                                 "darkening, keeping the detail underneath (sensor dust in sky or water). Red eye: "
                                 "darkens a red or glowing pupil.")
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

        s = self._section("Infrared hotspot", "retouch", keys=("flat", "flat_auto", "flat_strength", "hot_size", "hot_bright",
                                                                       "hot_blue", "hot_green"))
        self.sec_flat = s
        self.hot_btn = button("Find hotspot", self.find_hotspot,
                              "Measure the coloured glow in the middle from this photo's smooth areas (sky, snow, a "
                              "wall) and set Size, Colour and Green. Brightness is yours to set. If there is a flat field "
                              "for this lens, filter and aperture, that is used instead")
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
                                 "replaces the profile's vignetting. Automatic picks the one that fits each "
                                 "photo, and mixes two when its aperture is between theirs")
        self.flat_box.activated.connect(self._flat_changed)
        s.row(self.flat_box, label="Flat field")
        self.flat_lbl = hint("")
        self.flat_lbl.setVisible(False)
        s.row(self.flat_lbl)
        _tip(self._slider(s, "Strength", "flat_strength", 0, 100, "{:.0f}%", 100.0), "How much of the flat field to apply")
        s.row(even(2, button("Make flat field...", self.make_flat,
                             "Pick photos of an evenly lit plain target (white wall, overcast sky through a white "
                             "cloth) shot with the same lens, filter, focal length and aperture"),
                   button("Delete", self.delete_flat, "Forget the chosen flat field")))
        s.row(button("Learn from my photos...", self.learn_lens,
                     "Make flat fields without test shots: Unveil compares many ordinary photos taken with one lens and "
                     "filter, and learns the hotspot and dark corners they have in common"))
        s.row(even(2, button("Check for a hotspot...", self.check_hotspot,
                     "Measure how strong your lens's hotspot is with this filter, and from which aperture, on photos of a "
                     "plain target. It can make the flat fields for all apertures at once"),
                   button("Save report...", self.save_hotspot_report,
                          "A text file with what the hotspot checks measured and which corrections your photos got, to "
                          "keep or to send. It has photo names and camera settings, but no pictures")))

    # ---- Masks
    def _build_masks(self):
        s = self._section("Local adjustments", "masks", collapsible=False)
        self.sec_local = s
        self.parts_btn = accent(button("Find all parts of the photo", self.find_parts,
                                       "A mask each for clear sky, clouds, plants, ground, walls, poles and wires, water and "
                                       "people, as far as they are in the photo. Then give each its own look or colour"))
        s.row(even(1, self.parts_btn))
        s.row(even(4, *[button(t, lambda _=False, k=k: self.add_adjustment(k), tip) for t, k, tip in (
            ("Gradient", "gradient", "New adjustment: drag on the photo from where it's full strength to where it ends"),
            ("Ellipse", "ellipse", "New adjustment: drag out from the centre"),
            ("Brush", "brush", "New adjustment: paint where it applies"),
            ("Range", None, "New adjustment chosen only by colour or brightness (e.g. the sky's blue channel)"))]))
        s.form.itemAtPosition(s.form.rowCount() - 1, 0).widget().setStyleSheet("QPushButton { padding: 6px 2px; }")
        self.smart_btns = [button(t, lambda _=False, k=k: self.add_smart(k), tip) for t, k, tip in (
            ("Sky", "sky", "New adjustment on the sky with its clouds, found for you"),
            ("Clouds", "clouds", "New adjustment on only the clouds"),
            ("Plants", "plants", "New adjustment on trees, bushes and grass"),
            ("Ground", "ground", "New adjustment on roads, paths, earth, sand and rock"),
            ("Walls", "walls", "New adjustment on walls, buildings and fences"),
            ("Poles", "poles", "New adjustment on poles, and wires against the sky"),
            ("Water", "water", "New adjustment on water"),
            ("People", "people", "New adjustment on people"),
            ("Subject", "subject", "New adjustment on what the photo is of, found for you"),
            ("Background", "background", "New adjustment on everything but the subject"),
            ("Object", "object", "New adjustment on one thing: drag a box around it, or click it"))]
        s.row(even(4, *self.smart_btns))
        s.form.itemAtPosition(s.form.rowCount() - 1, 0).widget().setStyleSheet("QPushButton { padding: 6px 2px; }")
        if not SM.PACK.works_here:
            for b in (self.parts_btn, *self.smart_btns):
                b.setEnabled(False)
                set_tip(b, SM.models.not_here())
        self.adj_list = QtWidgets.QListWidget()
        self.adj_list.setFixedHeight(150)
        self.adj_list.setAccessibleName("Adjustments")
        self.adj_list.currentRowChanged.connect(self._adj_selected)
        self.adj_list.itemChanged.connect(self._adj_item_changed)
        s.row(self.adj_list)
        self.adj_lbl = hint("")
        s.row(self.adj_lbl)
        self.doubt_lbl = hint("")
        self.doubt_lbl.setProperty("warn", True)
        self.doubt_box = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(self.doubt_box)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self.doubt_lbl)
        v.addWidget(button("This mask is right", self.mask_is_right, "Takes the warning away. Unveil only guesses where it may be wrong"))
        self.doubt_box.hide()
        s.row(self.doubt_box)
        s.row(even(3, button("Add shape", self.add_shape_menu,
                             "Add a shape, brush strokes or something found for you to this adjustment. "
                             "The brush also erases from what was found"),
                   button("Edit shapes", self.toggle_mask_tool, "Drag the shapes' handles on the photo, or go on picking an object"),
                   button("Delete", self.delete_adjustment, "Remove this adjustment")))
        s.form.itemAtPosition(s.form.rowCount() - 1, 0).widget().setStyleSheet("QPushButton { padding: 6px 2px; }")
        self.show_mask_chk = QtWidgets.QCheckBox("Show mask (red)")
        self.show_mask_chk.toggled.connect(lambda _: self.request(True))
        self.inv_chk = QtWidgets.QCheckBox("Invert")
        self.inv_chk.toggled.connect(lambda on: self._adj_set("invert", bool(on)))
        s.row(self.show_mask_chk, self.inv_chk, None)
        self.show_all_chk = QtWidgets.QCheckBox("Show all masks in colours")
        self.show_all_chk.setToolTip("Every mask in a colour of its own, to see what is covered")
        self.show_all_chk.toggled.connect(lambda _: self.request(True))
        s.row(self.show_all_chk)
        self.doubts_chk = QtWidgets.QCheckBox("Show doubtful places")
        set_tip(self.doubts_chk, "Orange stripes where Unveil wasn't sure what it sees. About half of these places are wrong. "
                                 "It can also be wrong where there are no stripes")
        self.doubts_chk.toggled.connect(lambda _: self.request(True))
        s.row(self.doubts_chk)

        self.adj_rows = {}

        def adj_row(sec, lbl, key, lo, hi, fmt, default=None, step=None):
            row = SliderRow(sec, lbl, lo, hi, 0, fmt, default, step, colors=TRACKS.get(key))
            row.moved.connect(lambda v, k=key: self._adj_slider(k, v, True))
            row.done.connect(lambda v, k=key: self._adj_slider(k, v, False))
            self.adj_rows[key] = row

        s = self._section("Look inside the mask", "masks")
        self.mask_look_btn = button("Same as the photo", self.toggle_mask_looks,
                                    "Give this mask a look of its own. Point at a look to try it, click it to use it")
        self.mask_look_btn.setCheckable(True)
        self.mask_look_del = button("Remove", self.clear_mask_look, "This mask gets the photo's look again")
        s.row(hbox(self.mask_look_btn, self.mask_look_del))
        self.mask_look_btn.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.mask_look_btn.parentWidget().layout().setStretch(0, 1)
        adj_row(s, "Look strength", "look_amount", 0, 150, "{:.0f}%", 100.0)
        self.mask_looks.picked.connect(self.set_mask_look)
        self.mask_looks.hovered.connect(self._mask_look_hovered)
        self.mask_looks.hide()
        s.row(self.mask_looks)

        s = self._section("Change inside the mask", "masks")
        self.mask_preset_btn = button("Presets", self.mask_preset_menu,
                                      "Ready-made settings for the sliders below, and your own. Those for this kind of mask come first")
        s.row(even(2, self.mask_preset_btn, button("Save as preset...", self.save_mask_preset,
                                                   "Keep these sliders and the mask's look as a preset of your own")))
        adj_row(s, "Strength", "opacity", 0, 100, "{:.0f}%")
        self.adj_rows["opacity"].default = 100.0
        for lbl, key, lo, hi, fmt, step in ADJ_SLIDERS:
            adj_row(s, lbl, key, lo, hi, fmt, 0.0, step)
        _tip(self.adj_rows["color"], "Gives the mask a colour while its light and dark stay. Works on grey infrared too, where "
                                     "Saturation has nothing to strengthen")

        s = self._section("Edge of the mask", "masks")
        for lbl, key, lo, hi, fmt, step, tip in (
                ("Soft edge", "soften", 0, 10, "{:.2f}%", 0.05, "How gently the mask fades out, in % of the photo's long side. Two masks "
                 "beside each other blend over this distance"),
                ("Grow or shrink", "grow", -2, 2, "{:+.2f}%", 0.05, "Moves the mask's edge outwards or inwards")):
            adj_row(s, lbl, key, lo, hi, fmt, 0.0, step)
            _tip(self.adj_rows[key], tip)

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
                             "can pick them"), self.gimp_btn,
                      button("Print...", self.print_photo, "Print this photo with its edit, or save the page as a PDF "
                                                           "({develop.print})")))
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
