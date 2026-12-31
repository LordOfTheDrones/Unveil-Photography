"""The Library's years, months and days, under the albums: click one to see only its photos."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from . import library_view as LV
from .widgets import button, flat, hbox, hint, set_style

Qt = QtCore.Qt
DATE = Qt.UserRole + 1


class DateList(QtWidgets.QWidget):
    picked = QtCore.Signal(str)                   # "2026", "2026:12" or "2026:12:22"; "": all dates

    def __init__(self):
        super().__init__()
        self.setObjectName("dateList")
        self.setAttribute(Qt.WA_StyledBackground, True)
        set_style(self, "#dateList { background: {panel}; }")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(0)
        self.all_btn = flat(button("All dates", lambda: self.picked.emit(""), "Show the photos of every date again"))
        name = QtWidgets.QLabel("Dates")
        name.setStyleSheet("font-weight: 600;")
        head = hbox(name, None, self.all_btn)
        head.setContentsMargins(12, 0, 6, 0)
        lay.addWidget(head)
        self.note = hint("")
        self.note.setContentsMargins(12, 6, 8, 6)
        lay.addWidget(self.note)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setObjectName("folders")        # (looks like the folders above it)
        self.tree.setAccessibleName("Dates")
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(2)               # date, how many photos
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setMinimumSectionSize(20)
        self.tree.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.tree.setAllColumnsShowFocus(True)
        self.tree.setUniformRowHeights(True)
        self.tree.itemClicked.connect(self._click)
        lay.addWidget(self.tree, 1)
        self.items, self.chosen, self.had = {}, "", None

    def _click(self, it, _col):
        date = it.data(0, DATE)
        self.picked.emit("" if date == self.chosen else date)          # once more: all dates

    def fill(self, entries, choice):
        dates = LV.dates(entries, choice)
        left = sum(1 for e in entries if "lens" not in e)
        self.note.setText("Reading the dates..." if left else "No photos here." if not entries else "")
        self.note.setVisible(bool(self.note.text()) and not dates)
        self.all_btn.setVisible(bool(choice.date))
        now = (dates, choice.date)
        if now == self.had:
            return
        self.had, self.chosen, t = now, choice.date, self.tree
        if list(self.items) != list(dates):
            open_ = {k for k, it in self.items.items() if it.isExpanded()}
            y = t.verticalScrollBar().value()
            t.clear()
            self.items = {}
            years = sum(len(k) == 4 for k in dates)
            for k in dates:                                            # a year comes before its months
                it = QtWidgets.QTreeWidgetItem(self.items.get(k[:-3]) if len(k) > 4 else t)
                full = LV.day_name(k)
                it.setText(0, full.rsplit(" ", {4: 0, 7: 1, 10: 2}[len(k)])[0] if len(k) > 4 else full)
                it.setToolTip(0, f"{full}: click to see only these photos, and again for all dates")
                it.setData(0, DATE, k)
                it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
                self.items[k] = it
            for k, it in self.items.items():
                it.setExpanded(k in open_ or bool(choice.date) and choice.date.startswith(k) and k != choice.date
                               or years == 1 and len(k) == 4)
            t.verticalScrollBar().setValue(y)
        for k, it in self.items.items():
            it.setText(1, str(dates[k]))
        t.setCurrentItem(self.items.get(choice.date))
