"""The options asked for by the Library's Develop selected."""
from __future__ import annotations

from pathlib import Path

from PySide6 import QtWidgets

from . import batch as BT
from . import core
from . import export_opts as EO
from .export_panel import ExportChoices
from .widgets import button, guard_all, hbox, hint, scroll_panel


class BatchDialog(QtWidgets.QDialog):
    """Options for Develop selected."""

    def __init__(self, parent, n, current, dt_used=False, mode=None, photo=None):
        super().__init__(parent)
        self.setWindowTitle("Develop selected")
        st = core.load_state().get("batch_develop") or {}
        outer = QtWidgets.QVBoxLayout(self)
        cols = QtWidgets.QHBoxLayout()
        cols.setSpacing(20)
        outer.addLayout(cols, 1)
        lay = QtWidgets.QVBoxLayout()
        cols.addLayout(lay, 1)
        lay.addWidget(QtWidgets.QLabel(f"<b>{n} photo{'s' if n != 1 else ''} selected.</b>"))
        look = current.get("look") or "Original (no changes)"
        lay.addWidget(hint(f"Current Develop settings: <b>{look}</b>" +
                           (f" + action '{current.get('action_label')}'" if current.get("steps") else "") +
                           f", RAW: {current.get('engine')}. Change them in the Develop tab first if needed."))
        self.mode = {}
        box = QtWidgets.QGroupBox("Settings for each photo")
        bl = QtWidgets.QVBoxLayout(box)
        for key, text in ((BT.OWN_ELSE_CURRENT, "Its own saved settings if it has them, otherwise the current Develop settings"),
                          (BT.CURRENT_ALL, "The current Develop settings for every photo"),
                          (BT.OWN_ONLY, "Only photos with their own saved settings (skip the rest)")):
            r = QtWidgets.QRadioButton(text)
            bl.addWidget(r)
            self.mode[key] = r
        self.mode.get(mode or st.get("mode"), self.mode[BT.OWN_ELSE_CURRENT]).setChecked(True)
        self.tag_wb = QtWidgets.QCheckBox("RAW files: use the white balance of each photo's filter tag")
        self.tag_wb.setChecked(st.get("tag_wb", True))
        self.copy_wb = QtWidgets.QCheckBox("Also copy the current photo's white balance pick and exposure")
        self.copy_wb.setChecked(st.get("copy_wb", False))
        self.copy_wb.setToolTip("Off: each photo keeps neutral white balance and exposure; only the look is applied")
        bl.addWidget(self.tag_wb)
        bl.addWidget(self.copy_wb)
        lay.addWidget(box)
        form = QtWidgets.QFormLayout()
        self.fmt = QtWidgets.QComboBox()
        self.fmt.addItems(list(BT.SAVE_FORMATS))
        self.fmt.setCurrentText(st.get("fmt", "TIFF (16-bit)"))
        form.addRow("Save as", self.fmt)
        self.quality = QtWidgets.QSpinBox()
        self.quality.setRange(50, 100)
        self.quality.setValue(int(st.get("quality", 95)))
        self.quality.setSuffix(" %")
        self.quality.setToolTip("JPEG quality: 95 looks the same as the original; 85 is about half the file size")
        form.addRow("JPEG quality", self.quality)
        self.fmt.currentTextChanged.connect(lambda t: self.quality.setEnabled(t == "JPEG"))
        self.quality.setEnabled(self.fmt.currentText() == "JPEG")
        self.size = QtWidgets.QComboBox()
        self.size.addItems(list(BT.SIZES))
        self.size.setCurrentText(st.get("size", "Full size"))
        form.addRow("Size", self.size)
        self.choices = ExportChoices(self, photo=photo)
        form.addRow("Colour", self.choices.space)
        form.addRow("Sharpen", self.choices.sharpen_row)
        self.dt_used = dt_used
        out = core.load_settings().get("output")
        self.out = QtWidgets.QLineEdit(str(Path(out) / "Color") if out else "")
        browse = button("Browse...", self._browse)
        form.addRow("Save in", hbox(self.out, browse))
        lay.addLayout(form)
        self.skip = QtWidgets.QCheckBox("Skip photos already saved with the same look")
        self.skip.setChecked(st.get("skip", True))
        lay.addWidget(self.skip)
        lay.addWidget(hint("Files are named like Develop's Save: DSC_0001_<look>.tif. Originals are never changed."))
        lay.addStretch(1)
        area, side = scroll_panel(330)
        side.addWidget(self.choices.mark_section)
        side.addWidget(self.choices.meta_section)
        side.addStretch(1)
        cols.addWidget(area)
        guard_all(area)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        outer.addWidget(bb)
        self.resize(900, 700)
        self.choices.new_photo()

    def _browse(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Save developed photos in", self.out.text())
        if d:
            self.out.setText(d)

    def _ok(self):
        if not self.out.text().strip():
            QtWidgets.QMessageBox.information(self, "Develop selected", "Choose a folder to save in.")
            return
        if EO.problem(self.choices.options()):
            self.choices.mark_section.set_open(True)
            QtWidgets.QMessageBox.information(self, "Develop selected", EO.problem(self.choices.options()))
            return
        self.accept()

    def options(self):
        return {"mode": next(k for k, r in self.mode.items() if r.isChecked()), "fmt": self.fmt.currentText(),
                "out_dir": self.out.text().strip(), "copy_wb": self.copy_wb.isChecked(),
                "tag_wb": self.tag_wb.isChecked(), "skip": self.skip.isChecked(), "quality": self.quality.value(),
                "size": self.size.currentText(), "export": self.choices.options(),
                # Darktable is a separate program: two at once keep the cores busy; Unveil's own
                # engine already uses every core for one photo
                "workers": 2 if self.dt_used else 1}
