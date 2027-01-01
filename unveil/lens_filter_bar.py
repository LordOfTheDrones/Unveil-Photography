"""The strip in the Library with a button for every filter tag and every lens of the photos that are open, and if you like
for every camera, rating, label, aperture, focal length and ISO: show only those, or hide them."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from . import core
from . import library_view as LV
from .widgets import WrapBar, button, flat, hint, scrolled, wrap

Qt = QtCore.Qt
MOST_HIGH = 200                   # taller than this, it scrolls


class LensFilterBar(QtWidgets.QWidget):
    changed = QtCore.Signal()
    save = QtCore.Signal()                        # the filters as a new smart album
    saveChanges = QtCore.Signal()                 # to the smart album that is open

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
        self.chips, self.buttons, self.modes, self.clears, self.labels = {}, {g: {} for g in LV.GROUPS}, {}, {}, {}
        more = core.load_state().get("library_filter_rows")
        self.rows = {*LV.ALWAYS, *(g for g in (more if isinstance(more, list) else ()) if g in LV.GROUPS)}
        self.entries = []
        for row, (g, name) in enumerate(LV.GROUPS.items()):
            mode = QtWidgets.QComboBox()
            mode.addItems(["Show only", "Hide"])
            mode.setMinimumWidth(0)
            mode.setFixedWidth(118)
            mode.setAccessibleName(f"{name}: show only or hide")
            what = {"filter": "with a filter you click", "lens": "taken with a lens you click"}.get(g, "that have what you click")
            mode.setToolTip(f"Show only: just the photos {what}. Hide: every photo except those")
            mode.activated.connect(lambda i, g=g: self._mode(g, i))
            chips = WrapBar((0, 0, 0, 0))
            clear = flat(button("Clear", lambda _=False, g=g: self._clear(g), f"Turn all {name.lower()} buttons off"))
            chips.addWidget(clear)
            clear.hide()
            self.chips[g], self.modes[g], self.clears[g] = chips, mode, clear
            label = self.labels[g] = hint(name, wrap=False)
            for col, w in enumerate((label, mode, chips)):
                grid.addWidget(w, row, col, Qt.AlignTop if col else Qt.AlignTop | Qt.AlignLeft)
            grid.setAlignment(chips, Qt.Alignment())
            label.setFixedHeight(mode.sizeHint().height())
            for w in (label, mode, chips):
                w.setVisible(g in self.rows)
        self.more_btn = flat(button("More buttons...", self._more, "Buttons for the camera, stars, colour label, aperture, focal length "
                                    "and ISO too"))
        self.off_btn = button("Show all for now", lambda: self.switch(), "Show every photo without losing what is chosen here. Click again to "
                              "go back to it ({library.filters_off})")
        self.off_btn.setCheckable(True)
        self.save_btn = flat(button("Save as smart album...", self.save.emit, "An album that always shows the photos these filters fit, with "
                                    "the search and what is chosen under Show"))
        self.keep_btn = button("Save changes", self.saveChanges.emit, "Keep these filters for the smart album that is open")
        self.save_btn.hide()
        self.keep_btn.hide()
        foot = wrap(self.more_btn, self.off_btn, self.save_btn, self.keep_btn)
        grid.addWidget(foot, len(LV.GROUPS), 2)
        self.area = scrolled(self.inside, horizontal=False)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.area)
        self.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)

    # ---- its height follows the buttons
    def _fit(self):
        lay = self.inside.layout()
        lay.invalidate()
        self.setFixedHeight(min(MOST_HIGH, max(90, self.window().height() // 4), lay.heightForWidth(max(200, self.width()))))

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
        self.choice.off = False
        self.changed.emit()

    def switch(self):
        """Everything is shown, or what is chosen again."""
        self.choice.off = bool(self.choice) and not self.choice.off
        self.changed.emit()

    def _more(self):
        self.menu().popup(self.more_btn.mapToGlobal(QtCore.QPoint(0, self.more_btn.height())))

    def menu(self):
        m = QtWidgets.QMenu(self)
        for g, name in LV.GROUPS.items():
            if g not in LV.ALWAYS:
                a = m.addAction(name)
                a.setCheckable(True)
                a.setChecked(g in self.rows)
                a.triggered.connect(lambda on, g=g: self.show_row(g, on))
        return m

    def show_row(self, group, on):
        (self.rows.add if on else self.rows.discard)(group)
        core.save_state({"library_filter_rows": [g for g in LV.GROUPS if g in self.rows and g not in LV.ALWAYS]})
        if not on and self.choice.on[group]:                 # a choice nobody can see would be a riddle
            self._clear(group)
        else:
            self.show_for(self.entries)

    def _strike(self, group):
        """What is hidden is crossed out."""
        for v, b in self.buttons[group].items():
            f = QtGui.QFont(b.font())
            f.setStrikeOut(self.choice.hide[group] and v in self.choice.on[group])
            b.setFont(f)

    def can_save(self, filters, changed):
        """filters: is there anything to save? changed: the name of the open smart album if these aren't its filters, else ""."""
        self.save_btn.setVisible(filters)
        self.keep_btn.setVisible(bool(changed))
        name = self.keep_btn.fontMetrics().elidedText(changed, Qt.ElideRight, 200).replace("&", "&&")
        self.keep_btn.setText(f"Save changes to {name}")

    # ---- the buttons
    def show_for(self, entries):
        """Buttons for these photos, with how many each has."""
        self.entries = entries
        for e in entries:
            if e.get("lens"):
                self.names[e["lens"]] = e["lens_name"]
        self.off_btn.setVisible(bool(self.choice))
        self.off_btn.setChecked(self.choice.off)
        self.rows |= {g for g in LV.GROUPS if self.choice.on[g]}
        for g in LV.GROUPS:
            for w in (self.labels[g], self.modes[g], self.chips[g]):
                w.setVisible(g in self.rows)
            if g not in self.rows:
                continue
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
                short, full = LV.words(g, v, self.names)
                text = b.fontMetrics().elidedText(short, Qt.ElideMiddle, 240).replace("&", "&&")
                b.setText(f"{text}  {n}")
                b.setToolTip(f"{full}: {n} photo{'s' if n != 1 else ''}")
                b.setAccessibleName(f"{LV.GROUPS[g]} {full}")
                b.setChecked(v in on)
            self.modes[g].setCurrentIndex(int(self.choice.hide[g]))
            self.clears[g].setVisible(bool(on))
            self._strike(g)
            chips.updateGeometry()
            chips._place()
        self._fit()
