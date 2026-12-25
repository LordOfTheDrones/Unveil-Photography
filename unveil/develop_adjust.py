"""The cards of the Develop tab's Adjust panel, from white balance to RAW development."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from . import core
from . import darktable as DT
from .core import C
from .grade_widgets import ColorWheel, CurveEditor
from .widgets import SliderRow, button, choose_wb, even, flat, hbox, hint, set_tip
from .develop_common import SWAPS, TONE_CURVES, _tip, GRADE_ZONES, CURVE_NAMES, POINT_SLIDERS, RAW_ENGINES


class AdjustPart:
    """Part of DevelopTab (develop_tab.py), which holds the state these methods work on."""

    def _build_adjust(self):
        self._white_balance_card()
        self._mixer_card()
        self._tone_card()
        self._curves_card()
        self._highlights_card()
        self._hdr_card()
        self._colour_card()
        self._single_colours_card()
        self._foliage_and_skin_card()
        self._grading_card()
        self._effects_card()
        self._detail_card()
        self._raw_card()
        w = hbox(flat(button("Open all", lambda: self._all(True))),
                 flat(button("Close all", lambda: self._all(False))), None)
        w.layout().setContentsMargins(0, 8, 0, 0)
        self.pages["adjust"].addWidget(w)

    def _white_balance_card(self):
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

    def _mixer_card(self):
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

    def _tone_card(self):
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

    def _curves_card(self):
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

    def _highlights_card(self):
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

    def _colour_card(self):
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

    def _single_colours_card(self):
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

    def _foliage_and_skin_card(self):
        s = self._section("Foliage and skin", "adjust", open_=False,
                          keys=("foliage_hue", "foliage_sat", "foliage_light", "foliage_size", "skin", "skin_amount",
                                "skin_size", "skin_area"))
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
        self.skin_del = button("Remove", self.remove_skin,
                               "Forget the picked skin and its painted area: the look colours it again")
        s.row(even(2, self.skin_btn, self.skin_del))
        self.skin_rows = [_tip(self._slider(s, "Protect skin", "skin_amount", 0, 100, "{:.0f}%", 100.0),
                               "How much of the look's colour is taken off the skin"),
                          _tip(self._slider(s, "Skin range", "skin_size", 0, 100, "{:.0f}", 50.0),
                               "How far from the picked place's colour skin may be. Less if other things change too")]
        self.skin_paint_btn = button("Paint area", self.toggle_skin_paint,
                                     "Choose where skin is protected, so clothes and doors of nearly the same colour keep "
                                     "the look. Paint over the skin: only there is it protected. Or begin by erasing over "
                                     "the clothes: everything else stays protected.\n\nLeft-drag paints, right-drag "
                                     "erases, {paint.smaller} {paint.larger} size, {paint.erase} erase, {develop.undo} undo, "
                                     "Esc ends")
        self.skin_paint_btn.setCheckable(True)
        self.skin_erase_chk = QtWidgets.QCheckBox("Erase")
        set_tip(self.skin_erase_chk, "Leave out what you paint over instead (or hold the right mouse button; "
                                     "{paint.erase} switches)")
        self.skin_erase_chk.toggled.connect(lambda _: self.canvas.update())
        self.skin_clear_btn = button("Clear area", self.clear_skin_area, "Protect skin on the whole photo again")
        s.row(even(3, self.skin_paint_btn, self.skin_erase_chk, self.skin_clear_btn))
        self.skin_brush_row = _tip(SliderRow(s, "Brush size", 0.2, 25, float(core.load_state().get("skin_brush", 3.0)),
                                             "{:.1f}%", step=0.1), "Brush radius, in % of the photo's width "
                                   "({paint.smaller} and {paint.larger} while painting)")
        self.skin_brush_row.default = 3.0
        self.skin_brush_row.moved.connect(lambda v: self.canvas.update())
        self.skin_brush_row.done.connect(lambda v: core.save_state({"skin_brush": float(v)}))
        self.skin_show_chk = QtWidgets.QCheckBox("Show what is protected (red)")
        self.skin_show_chk.toggled.connect(lambda on: self._show_only(self.hdr_show_chk, on))
        s.row(self.skin_show_chk)

    def _grading_card(self):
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

    def _effects_card(self):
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

    def _detail_card(self):
        s = self._section("Detail", "adjust", open_=False,
                          keys=("nr_method", "nr_lum", "nr_color", "sharpen", "sharpen_radius", "sharpen_mask", "clarity", "texture",
                                "dehaze", "defringe", "defringe_radius"))
        self._noise_row(s)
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

    def _raw_card(self):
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
