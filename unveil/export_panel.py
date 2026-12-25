"""The controls for the export choices (export_opts.py), used by Develop's Export panel and
by Develop selected: two lists for the caller to place, and a Watermark and a Metadata section."""
from __future__ import annotations

import threading

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import core, export_opts as EO
from .core import C, H
from .widgets import Bridge, ScaledImage, Section, SliderRow, button, hbox, hint, np_to_qimage


def _list(items, tip):
    b = QtWidgets.QComboBox()
    for k, v in items.items():
        b.addItem(v, k)
    b.setToolTip(tip)
    return b


class ExportChoices(QtCore.QObject):
    """photo(): gives a function that makes the small photo for the watermark's preview (it is
    run in a background thread), or None while there is no photo."""

    changed = QtCore.Signal()

    def __init__(self, parent, make_section=None, photo=None):
        super().__init__(parent)
        make = make_section or (lambda name: Section(name, key=f"develop:{name}", open_=False))
        self._photo, self._base, self._token, self._quiet = photo, None, 0, False
        self.bridge = Bridge(self)
        self.bridge.message.connect(self._on_message)
        self.space = _list(EO.SPACES, "The colours look the same in every space. sRGB suits the web and most programs. "
                           "The others leave room for more editing or suit a printer, and always carry their profile")
        self.sharpen = _list(EO.SHARPEN, "Sharpen the saved photo for what it is looked at on, after making it "
                                         "smaller. The edit itself doesn't change")
        self.strength = _list(EO.STRENGTH, "How strongly to sharpen")
        self.sharpen_row = hbox(self.sharpen, self.strength)
        self.sharpen_row.layout().setStretch(0, 1)
        self.sharpen_row.layout().setStretch(1, 1)
        self.sharpen_row.setMinimumWidth(170)              # (two lists must not make the panel wider)
        self.sharpen_row.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)

        s = self.mark_section = make("Watermark")
        self.mark = _list(EO.MARKS, "Put your name or logo on saved photos. The edit and the original stay without it")
        s.row(self.mark, label="Watermark")
        self.text = QtWidgets.QLineEdit()
        self.text.setPlaceholderText("\u00a9 Your name")
        self.text.setAccessibleName("Watermark text")
        self.file = QtWidgets.QLineEdit()
        self.file.setPlaceholderText("PNG with a clear background")
        self.file.setAccessibleName("Watermark picture")
        self.pos = _list(EO.POSITIONS, "Where on the photo")
        self.colour = _list(EO.COLOURS, "White or black: whichever shows up better in that place")
        self._text_rows = [self._row(s, self.text, "Text"), self._row(s, self.colour, "Colour")]
        self._file_rows = [self._row(s, hbox(self.file, button("Browse...", self._browse)), "Picture")]
        self._mark_rows = [self._row(s, self.pos, "Place")]
        self.size = SliderRow(s, "Size", 1, 50, 4, "{:.0f}%", default=4)
        self.size.label.setToolTip("Height, in percent of the photo's short side. Double-click to reset")
        self.opacity = SliderRow(s, "Opacity", 5, 100, 60, "{:.0f}%", default=60)
        self.preview = ScaledImage(170)
        self.preview.setFixedHeight(190)
        self.preview.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.preview.setAccessibleName("Preview of the watermark")
        s.row(self.preview)

        s = self.meta_section = make("Metadata")
        self.meta = _list(EO.META, "What the saved photo tells about how, when and where it was taken")
        s.row(self.meta, label="Include")
        self.words = QtWidgets.QCheckBox("Keywords")
        self.words.setToolTip("Put the photo's keywords from the Library in the saved photo, so other programs find "
                              "them. They can name people and places")
        s.row(self.words)
        self.author, self.rights = QtWidgets.QLineEdit(), QtWidgets.QLineEdit()
        self.rights.setPlaceholderText("2026 Your name")
        for w, name in ((self.author, "Author"), (self.rights, "Copyright")):
            w.setAccessibleName(name)
            w.setToolTip("Empty: what the camera wrote, if anything")
        self._own_rows = [self._row(s, self.author, "Author"), self._row(s, self.rights, "Copyright")]
        self.meta_hint = hint("")
        s.row(self.meta_hint)

        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self._draw)
        for b in (self.space, self.sharpen, self.strength, self.mark, self.pos, self.colour, self.meta):
            b.currentIndexChanged.connect(self._edited)
        self.words.toggled.connect(self._edited)
        for e in (self.text, self.file, self.author, self.rights):
            e.textChanged.connect(self._edited)
        for r in (self.size, self.opacity):
            r.moved.connect(self._edited)
        self.mark_section.on_reset(lambda *_: self._reset(EO.MARK_KEYS))
        self.meta_section.on_reset(lambda *_: self._reset(EO.META_KEYS))
        self.mark_section.toggled.connect(lambda _: self.timer.start())
        for b in (self.sharpen, self.strength):
            b.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.set_options(EO.load())

    @staticmethod
    def _row(section, w, label):
        r = section.row(w, label=label)
        return section.form.itemAtPosition(r, 0).widget(), w

    # ---- values
    def options(self):
        return EO.clean({
            "space": self.space.currentData(), "sharpen": self.sharpen.currentData(),
            "strength": self.strength.currentData(), "mark": self.mark.currentData(), "mark_text": self.text.text(),
            "mark_file": self.file.text(), "mark_pos": self.pos.currentData(), "mark_size": self.size.value(),
            "mark_opacity": self.opacity.value(), "mark_colour": self.colour.currentData(),
            "meta": self.meta.currentData(), "keywords": self.words.isChecked(),
            "author": self.author.text(), "copyright": self.rights.text()})

    def set_options(self, o):
        o = EO.clean(o)
        self._quiet = True
        for b, k in ((self.space, "space"), (self.sharpen, "sharpen"), (self.strength, "strength"), (self.mark, "mark"),
                     (self.pos, "mark_pos"), (self.colour, "mark_colour"), (self.meta, "meta")):
            b.setCurrentIndex(b.findData(o[k]))
        for e, k in ((self.text, "mark_text"), (self.file, "mark_file"), (self.author, "author"),
                     (self.rights, "copyright")):
            if e.text().strip() != o[k]:
                e.setText(o[k])
        self.words.setChecked(o["keywords"])
        self.size.set_value(o["mark_size"])
        self.opacity.set_value(o["mark_opacity"])
        self._quiet = False
        self._show(o)

    def _reset(self, keys):
        self.set_options(dict(self.options(), **{k: EO.DEFAULTS[k] for k in keys}))
        self.changed.emit()

    def _edited(self, *_):
        if not self._quiet:
            self._show(self.options())
            self.changed.emit()

    def _show(self, o):
        for rows, on in ((self._text_rows, o["mark"] == "text"), (self._file_rows, o["mark"] == "picture"),
                         (self._mark_rows, o["mark"] != "none"), (self._own_rows, o["meta"] != "none")):
            for pair in rows:
                for w in pair:
                    w.setVisible(on)
        for r in (self.size, self.opacity):
            r.set_visible(o["mark"] != "none")
        self.words.setVisible(o["meta"] != "none")
        self.strength.setVisible(o["sharpen"] != "off")
        self.preview.setVisible(self._photo is not None and EO.marked(o))
        self.mark_section.set_changed(o["mark"] != "none")
        self.meta_section.set_changed(any(o[k] != EO.DEFAULTS[k] for k in EO.META_KEYS))
        text = {"all": "Everything the original has, also where it was taken.",
                "camera": "Camera, lens, exposure and date. Not where it was taken, nor serial numbers.",
                "copyright": "", "none": "The file says nothing about the photo."}[o["meta"]]
        if o["meta"] == "all" and not H._exiftool():
            text = "Needs ExifTool, which isn't installed: camera details aren't saved. Choose Camera details to " \
                   "save them without it."
        self.meta_hint.setText(text)
        self.meta_hint.setVisible(bool(text))
        self.timer.start()

    def set_allowed(self, ok, why=""):
        """Off for what is saved without these choices (videos, layered files)."""
        for w in (self.space, self.sharpen_row, self.mark_section, self.meta_section):
            w.setEnabled(ok)
            if w in (self.mark_section, self.meta_section):
                w.setToolTip(why)

    def _browse(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self.file, "Watermark picture", self.file.text(),
                                                     "Pictures (*.png *.webp *.tif *.tiff *.jpg *.jpeg *.bmp)")
        if f:
            self.file.setText(f)

    # ---- preview
    def new_photo(self):
        """Another photo, or its edit changed: read it again for the preview."""
        self._base = None
        self._token += 1                                # (one being drawn is out of date)
        self.timer.start()

    def _draw(self):
        o = self.options()
        if not self.preview.isVisible() or not EO.marked(o):
            return
        self._token += 1
        token, base, bridge = self._token, self._base, self.bridge
        photo = self._photo() if base is None else None
        if base is None and photo is None:
            self.preview.clear()
            return

        def work():
            img, small = None, base
            try:
                if small is None:
                    small = C.to_float(photo())
                img = np_to_qimage((np.clip(EO.draw_mark(small.copy(), o), 0, 1) * 255 + 0.5).astype(np.uint8))
            except Exception as e:                      # a picture that can't be read, half a path typed
                core.alog(f"No preview of the watermark: {e}", "warning")
            try:
                bridge.message.emit("preview", (token, small, img))
            except RuntimeError:                        # closed meanwhile
                pass
        threading.Thread(target=work, daemon=True, name="watermark-preview").start()

    def _on_message(self, _kind, payload):
        token, small, img = payload
        if token != self._token:
            return
        self._base = small
        if img is None:
            self.preview.clear()
            self.preview.setText("No preview")
        else:
            self.preview.set_image(QtGui.QPixmap.fromImage(img))
