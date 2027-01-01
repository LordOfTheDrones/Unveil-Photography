"""The window for a smart album: its name, where it looks, and what its photos have in common."""
from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtWidgets

from . import albums as AL
from . import smart_albums as SA
from .widgets import guard_all, hint


class SmartDialog(QtWidgets.QDialog):
    def __init__(self, parent, heading, name, rules, folder=None, shows=(), own=None):
        """folder: the open one, to choose from. own: the album that is changed."""
        super().__init__(parent)
        self.setWindowTitle(heading)
        self.setMinimumWidth(440)
        self.rules_, self.own = SA.tidy(rules), own
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(10)
        form = QtWidgets.QFormLayout()
        form.setVerticalSpacing(10)
        self.name = QtWidgets.QLineEdit(name)
        self.name.setMaxLength(AL.LONGEST)
        self.name.setAccessibleName("Name")
        form.addRow("Name", self.name)
        self.where = QtWidgets.QComboBox()
        self.where.setAccessibleName("Photos from")
        self.where.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.where.setMinimumContentsLength(24)
        self.where.addItem("Every folder in the Library", "")
        for f in dict.fromkeys(str(x) for x in (folder, self.rules_["where"]) if x):
            self.where.addItem(f"{Path(f).name or f} and the folders inside it", f)
            self.where.setItemData(self.where.count() - 1, f, QtCore.Qt.ToolTipRole)
        self.where.setCurrentIndex(max(0, self.where.findData(self.rules_["where"])))
        form.addRow("Photos from", self.where)
        lay.addLayout(form)
        words = SA.in_words(rules, shows)
        self.text = QtWidgets.QLabel("\n".join(words) if words else "No filters are chosen, so it will show every photo.")
        self.text.setWordWrap(True)
        self.text.setTextFormat(QtCore.Qt.PlainText)
        box = QtWidgets.QGroupBox("It shows the photos with")
        QtWidgets.QVBoxLayout(box).addWidget(self.text)
        lay.addWidget(box)
        lay.addWidget(hint("To change this later: open the album, change the buttons under Lens and filter, the search or Show, and click "
                           "Save changes."))
        self.problem = QtWidgets.QLabel()
        self.problem.setWordWrap(True)
        self.problem.hide()
        lay.addWidget(self.problem)
        lay.addStretch(1)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = bb.button(QtWidgets.QDialogButtonBox.Save)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        guard_all(self)
        self.name.selectAll()
        self.name.setFocus()

    def rules(self):
        return dict(self.rules_, where=self.where.currentData())

    def accept(self):
        try:
            self.name.setText(SA.store().free_name(self.name.text(), self.own))
        except ValueError as e:
            self.problem.setText(str(e))
            self.problem.show()
            self.name.setFocus()
            return
        super().accept()
