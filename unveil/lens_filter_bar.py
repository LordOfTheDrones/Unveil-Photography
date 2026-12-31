"""The strip in the Library with a button for every filter tag and every lens of the photos that are open: show only
those, or hide them."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from . import lenses as LN
from . import library as LB
from . import library_view as LV
from .widgets import WrapBar, button, flat, hint, scrolled

Qt = QtCore.Qt
MOST_HIGH = 146                   # taller than this, it scrolls


class LensFilterBar(QtWidgets.QWidget):
    changed = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("strip")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.choice, self.names = LV.Choice(), {}            # names: {lens: its name}
        self.inside = QtWidgets.QWidget()
        self.inside.setObjectName("strip")
        grid = QtWidgets.QGridLayout(self.inside)
        grid.setContentsMargins(16, 0, 16, 10)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(2, 1)
        self.chips, self.buttons, self.modes, self.clears = {}, {g: {} for g in LV.GROUPS}, {}, {}
        for row, (g, name) in enumerate((("filter", "Filter"), ("lens", "Lens"))):
            mode = QtWidgets.QComboBox()
            mode.addItems(["Show only", "Hide"])
            mode.setMinimumWidth(0)
            mode.setFixedWidth(118)
            mode.setAccessibleName(f"{name}: show only or hide")
            mode.setToolTip("Show only: just the photos with a filter or lens you click. Hide: every photo except those"
                            if g == "filter" else "Show only: just the photos taken with a lens you click. Hide: every photo except those")
            mode.activated.connect(lambda i, g=g: self._mode(g, i))
            chips = WrapBar((0, 0, 0, 0))
            clear = flat(button("Clear", lambda _=False, g=g: self._clear(g), f"Turn all {name.lower()} buttons off"))
            chips.addWidget(clear)
            clear.hide()
            self.chips[g], self.modes[g], self.clears[g] = chips, mode, clear
            label = hint(name, wrap=False)
            for col, w in enumerate((label, mode, chips)):
                grid.addWidget(w, row, col, Qt.AlignTop if col else Qt.AlignTop | Qt.AlignLeft)
            grid.setAlignment(chips, Qt.Alignment())
            label.setFixedHeight(mode.sizeHint().height())
        self.area = scrolled(self.inside, horizontal=False)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.area)
        self.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)

    # ---- its height follows the buttons
    def _fit(self):
        lay = self.inside.layout()
        lay.invalidate()
        self.setFixedHeight(min(MOST_HIGH, lay.heightForWidth(max(200, self.width()))))

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if ev.size().width() != ev.oldSize().width():
            self._fit()

    # ---- what is chosen
    def _mode(self, group, i):
        self.choice.hide[group] = bool(i)
        self._strike(group)
        if self.choice.on[group]:
            self.changed.emit()

    def _clear(self, group):
        self.choice.clear(group)
        self.changed.emit()

    def _click(self, group, v, on):
        (self.choice.on[group].add if on else self.choice.on[group].discard)(v)
        self.changed.emit()

    def _strike(self, group):
        """What is hidden is crossed out."""
        for v, b in self.buttons[group].items():
            f = QtGui.QFont(b.font())
            f.setStrikeOut(self.choice.hide[group] and v in self.choice.on[group])
            b.setFont(f)

    # ---- the buttons
    def _words(self, group, v):
        """(on the button, in full)"""
        if group == "filter":
            short = LN.filter_name(v) or "Not tagged"
            return short[0].upper() + short[1:], LB.FILTERS.get(v, (v,))[0]
        full = self.names.get(v) or v or "No lens recorded"
        return full, full

    def show_for(self, entries):
        """Buttons for these photos, with how many each has."""
        for e in entries:
            if e.get("lens"):
                self.names[e["lens"]] = e["lens_name"]
        for g in LV.GROUPS:
            on, chips, have = self.choice.on[g], self.chips[g], self.buttons[g]
            want = LV.toggles(entries, self.choice, g, self.names)
            if [v for v, _n in want] != list(have):
                for b in have.values():
                    chips._items.remove(b)
                    b.hide()
                    b.deleteLater()
                have.clear()
                for v, _n in want:
                    b = QtWidgets.QPushButton()
                    b.setCheckable(True)
                    b.clicked.connect(lambda is_on, g=g, v=v: self._click(g, v, is_on))
                    chips.addWidget(b)
                    b.show()
                    have[v] = b
                chips._items.remove(self.clears[g])          # stays the last one
                chips._items.append(self.clears[g])
            for v, n in want:
                b = have[v]
                short, full = self._words(g, v)
                text = b.fontMetrics().elidedText(short, Qt.ElideMiddle, 240).replace("&", "&&")
                b.setText(f"{text}  {n}")
                b.setToolTip(f"{full}: {n} photo{'s' if n != 1 else ''}")
                b.setAccessibleName(f"{'Filter' if g == 'filter' else 'Lens'} {full}")
                b.setChecked(v in on)
            self.modes[g].setCurrentIndex(int(self.choice.hide[g]))
            self.clears[g].setVisible(bool(on))
            self._strike(g)
            chips.updateGeometry()
            chips._place()
        self._fit()
