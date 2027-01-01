"""The bar under the Library's photos: stars and labels for the selected ones, their order, and how large they are."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from . import library as LB
from . import library_grid as LG
from . import library_view as LV
from . import shortcuts as SC
from .skins import readable
from .widgets import COLORS, ElideLabel, WrapBar, button, guard_wheel, hbox, hint, set_icon, set_style, set_tip, tool_button

Qt = QtCore.Qt


class BottomBar(QtWidgets.QWidget):
    """lib: the Library tab. The choices themselves are kept there (lib.look)."""

    def __init__(self, lib):
        super().__init__()
        self.lib = lib
        self.setObjectName("strip")
        self.setAttribute(Qt.WA_StyledBackground, True)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(12, 6, 12, 6)
        line = WrapBar((0, 0, 0, 0), 7)
        line.STRETCH_MIN = 50
        lay.addWidget(line)

        self.left_btn = tool_button("panel_left", "Show or hide the folders, albums and dates ({library.left})", lambda: lib.show_side("left"))
        self.right_btn = tool_button("panel_right", "Show or hide the panel on the right ({library.right})", lambda: lib.show_side("right"))
        self.stars = []
        for n in range(1, 6):
            b = QtWidgets.QToolButton()
            b.setObjectName("star")
            b.setText("★")
            b.setAccessibleName(f"{n} star{'s' if n > 1 else ''}, bar below the photos")
            set_tip(b, f"{n} star{'s' if n > 1 else ''} ({{library.rate{n}}})")
            b.clicked.connect(lambda _=False, n=n: lib.rate(0 if n == self.shown else n))
            self.stars.append(b)
        self.reject = button("Reject", lambda: lib.rate(0 if self.shown == -1 else -1), "Darktable's 'rejected' ({library.reject})")
        self.reject.setCheckable(True)
        self.labels = {}
        for lab in LB.LABELS:
            b = QtWidgets.QToolButton()
            b.setObjectName("plain")
            b.setText("●")
            b.setCheckable(True)
            b.setAccessibleName(f"{lab.title()} label, bar below the photos")
            set_tip(b, f"{lab.title()} label ({{library.{lab}}})")
            b.clicked.connect(lambda _=False, lab=lab: lib.toggle_label(lab))
            self.labels[lab] = b
        self.shown = 0
        self.view_btn = button("View", self._menu, "Headings, names and marks on the photos, a second order, and going to the next photo "
                                                   "after a rating")
        self.count = ElideLabel()
        self.count.setProperty("hint", True)
        self.slider = QtWidgets.QSlider(Qt.Horizontal)
        self.slider.setRange(LG.SMALLEST, LG.LARGEST)
        self.slider.setFixedWidth(100)
        self.slider.setAccessibleName("Size of the photos")
        self.slider.setFocusPolicy(Qt.TabFocus)
        set_tip(self.slider, "How large the photos are ({library.larger}, {library.smaller}, or Ctrl+mouse wheel)")
        guard_wheel(self.slider)
        self.slider.valueChanged.connect(lib.resize_photos)
        self.views = {}
        for name, ic, tip in (("grid", "look", "Thumbnails ({library.grid})"), ("one", "large", "One large photo ({library.one})"),
                              ("few", "few", "Culling: a few photos side by side; Left and Right go on to the next one. With several "
                                             "selected: only those ({library.few})")):
            b = self.views[name] = tool_button(ic, tip, lambda name=name: lib.show_view(name), size=18)
            b.setAccessibleName({"grid": "Thumbnails", "one": "One large photo", "few": "Culling"}[name])
            b.setCheckable(True)
            set_icon(b, ic, size=18, on="accent")
        self.views["grid"].setChecked(True)
        for w in (self.left_btn, hbox(*self.views.values(), spacing=0), hbox(*self.stars, spacing=0), self.reject, hbox(*self.labels.values(), spacing=0),
                  hbox(hint("Sort", wrap=False), lib.sort_box, lib.sort_btn, spacing=4), self.view_btn):
            line.addWidget(w)
        line.addWidget(self.count, 1)
        line.addWidget(self.slider)
        line.addWidget(self.right_btn)
        self.skin()

    def skin(self):
        for lab, b in self.labels.items():
            c = readable(LB.LABEL_COLORS[lab], COLORS["strip"])
            set_style(b, f"QToolButton {{ color: {c}; font-size: 15px; padding: 3px 4px; border: 1px solid transparent; border-radius: 4px; }}"
                         " QToolButton:hover { background: {hover}; } QToolButton:checked { border-color: {line}; background: {field}; }"
                         " QToolButton:disabled { color: {off}; }")

    def show_for(self, e):
        """The stars and labels of the photo that was clicked last (None: nothing is selected)."""
        self.shown = e["rating"] if e else 0
        for i, b in enumerate(self.stars):
            b.setProperty("on", i < self.shown)
            b.style().unpolish(b)
            b.style().polish(b)
        self.reject.setChecked(self.shown < 0)
        for lab, b in self.labels.items():
            b.setChecked(bool(e) and lab in e["labels"])
        for b in (*self.stars, self.reject, *self.labels.values()):
            b.setEnabled(bool(e))

    def show_view(self, name):
        """Which view is shown: "grid", "one", "few" or "map"."""
        for k, b in self.views.items():
            b.setChecked(k == name)
        self.slider.setEnabled(name == "grid")

    def set_size(self, side):
        self.slider.blockSignals(True)
        self.slider.setValue(side)
        self.slider.blockSignals(False)

    def menu(self):
        lib, m = self.lib, QtWidgets.QMenu(self)

        def tick(menu, text, key, value=None, tip=""):
            a = menu.addAction(text)
            a.setCheckable(True)
            a.setChecked(lib.look[key] is True if value is None else lib.look[key] == value)
            a.setToolTip(tip)
            a.triggered.connect(lambda on: lib.set_look(key, on if value is None else value))
            return a
        m.setToolTipsVisible(True)
        tick(m, "Headings between groups", "heads", tip="A heading for every day, filter, lens and so on, whichever the photos are sorted by. "
                                                         "Click one to select its photos")
        dates = m.addMenu("Group dates by")
        for k, name in LV.STEPS.items():
            tick(dates, name, "step", k)
        then = m.addMenu("Then sort by")
        tick(then, "Nothing else", "then", "")
        for k, name in LV.sorts(False)[1:]:
            tick(then, name, "then", k).setEnabled(k != lib._sort)
        m.addSeparator()
        tick(m, "Stacks as one photo", "stacks", tip=SC.fill("Photos in a stack, such as a burst, show as one until you click its number "
                                                             "({library.open_stack}). Off: every photo by itself"))
        a = m.addAction("Open or close all stacks", lib.toggle_stacks)
        a.setEnabled(lib.look["stacks"] and any(e.get("stack") for e in lib.view))
        m.addSeparator()
        tick(m, "File names and filters", "names")
        tick(m, "Stars and marks", "marks")
        m.addSeparator()
        tick(m, "Next photo after a rating", "next", tip="With one photo selected, a star, Reject or label key goes on to the next one")
        return m

    def _menu(self):
        self.lib._popup(self.menu(), self.view_btn)
