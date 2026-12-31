"""The Library's large photo and its culling view, in place of the thumbnails: one photo, or a few side by side, that move on
with the arrow keys. The photo with the gold frame is the one selected in the Library, so its keys, bar and panel work on it."""
from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import core
from .compare import MOST, Panes
from .widgets import ElideLabel, WrapBar, button, set_tip

Qt = QtCore.Qt


def window_at(at, start, n, total):
    """Where a row of n photos has to start so that photo `at` is in it, moved as little as possible."""
    n = min(n, total)
    return max(0, min(total - n, max(at - n + 1, min(start, at))))


def columns(n, width, height):
    """In how many columns n photos are largest. (As if all were 4:3: they mustn't change places from one photo to the next.)"""
    def size(cols):
        w, h = width / cols - 10, height / -(-n // cols) - 46      # (a photo's name and frame)
        return min(w, h * 4 / 3)
    return max(range(1, max(1, n) + 1), key=size) if n else 1


class LookPage(Panes):
    """lib: the Library tab. one: a single photo, else self.n of them."""

    KEEP = 8
    left = QtCore.Signal()                               # back to the thumbnails

    def __init__(self, lib):
        super().__init__(lib.rate_entries)
        self.lib = lib
        self.setObjectName("panel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAccessibleName("Large photos")
        self.photos, self.only = [], None                # what the arrow keys go through; only: just the selected ones
        self.one, self.at, self.first, self.way = True, 0, 0, 1
        n = core.load_state().get("library_culling")
        self.n = n if isinstance(n, int) and 2 <= n <= MOST else 3
        self.view = None                                 # (centre x, y, zoom x long side) of a photo that was zoomed in
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = WrapBar((10, 6, 10, 6), 8)
        self.back_btn = button("Thumbnails", self.left.emit, "Back to the thumbnails ({library.grid}, or Esc)")
        self.many = QtWidgets.QComboBox()
        for k in range(2, MOST + 1):
            self.many.addItem(f"{k} photos", k)
        self.many.setCurrentIndex(self.n - 2)
        self.many.setMinimumWidth(0)
        self.many.setFixedWidth(112)
        self.many.sizeHint = lambda: QtCore.QSize(112, self.fit_btn.sizeHint().height())      # (what the bar goes by)
        self.many.setAccessibleName("Photos side by side")
        self.many.setToolTip("How many photos are side by side")
        self.many.activated.connect(lambda i: self.set_many(self.many.itemData(i)))
        self.fit_btn = button("Fit", self.fit, "Show the whole photo ({library.zoom}, or double-click)")
        self.full_btn = button("100%", lambda: self.active and self.zoom_to(1.0), "Actual size ({library.zoom}, or double-click a spot)")
        set_tip(self.link_chk, "Zoom and move all photos together. Switch it off to line one photo up with the others, then on again: "
                               "it keeps its place.")
        self.note = ElideLabel("")
        self.note.setProperty("hint", True)
        for w in (self.back_btn, self.many, self.fit_btn, self.full_btn, self.link_chk):
            bar.addWidget(w)
        bar.addWidget(self.note, 1)
        for w in (self.back_btn, self.many, self.fit_btn, self.full_btn, self.link_chk):
            w.setFocusPolicy(Qt.TabFocus)                # a click leaves the keys with the photos
        lay.addWidget(bar)
        self.grid = QtWidgets.QGridLayout()
        self.grid.setContentsMargins(6, 0, 6, 6)
        self.grid.setSpacing(6)
        lay.addLayout(self.grid, 1)
        self.setFocusPolicy(Qt.StrongFocus)

    # ---- what is shown
    def open(self, one, photos, at, only=False):
        """photos: what to go through. at: which one is first. only: they are a selection, not everything."""
        self.one, self.photos, self.at = one, photos, at
        self.only = {str(e["path"]) for e in photos} if only else None
        self.first = at
        self.view = None
        self._show()

    def set_many(self, n):
        self.n = max(2, min(MOST, n))
        self.many.setCurrentIndex(self.n - 2)
        core.save_state({"library_culling": self.n})
        self._show()

    def renew(self, view):
        """Other photos are shown in the Library, or in another order. Returns the one to select, or None if there is none."""
        old, now = str(self.photos[self.at]["path"]) if self.photos else "", self.photos
        if self.only is not None:                        # (after a rename they have other paths)
            self.only = {str(e["path"]) for e in now} | self.only
        self.photos = [e for e in view if self.only is None or str(e["path"]) in self.only]
        if not self.photos:
            self.photos, self.only = list(view), None
        if not self.photos:
            return None
        self.at = next((i for i, e in enumerate(self.photos) if str(e["path"]) == old), min(self.at, len(self.photos) - 1))
        self._show()
        return self.photos[self.at]

    def follow(self, entry):
        """Another photo was selected in the Library."""
        at = next((i for i, e in enumerate(self.photos) if e is entry), None)
        if at is not None and at != self.at:
            self.way = 1 if at > self.at else -1
            self.at = at
            self._show()

    def _show(self):
        n = 1 if self.one else self.n
        self.first = window_at(self.at, self.first, n, len(self.photos))
        want = self.photos[self.first:self.first + n]
        if self.active is not None and self.active.pane.size_img:          # another photo keeps the place that is zoomed in
            p = self.active.pane
            self.view = None if p.fit_mode else (*p.centre(), p.zoom * max(p.size_img))
        have = {str(c.entry["path"]): c for c in self.cards}
        paths = [str(e["path"]) for e in want]
        for path, c in have.items():
            if path not in paths:
                self._forget(c)
        order = []
        for e, path in zip(want, paths):
            c = have.get(path)
            if c is None:
                c = self._add(e)
                c.drop_btn.hide()
                for b in c.stars:                        # room for the name
                    b.setStyleSheet("padding: 0; min-width: 20px; max-width: 20px;")
                pm = self.lib._picture_of(path)
                if pm is not None:
                    c.pane.thumb = pm.toImage()
            c.entry = e
            c.show_rating()
            order.append(c)
        self.cards[:] = order
        self._arrange()
        self.active = order[self.at - self.first] if order else None
        for c in order:
            c.set_active(c is self.active and len(order) > 1)
        self._say()
        ahead = [self.at + self.way * k for k in range(1, n + 2)]
        self.load_ahead([self.photos[i] for i in ahead if 0 <= i < len(self.photos) and str(self.photos[i]["path"]) not in paths][:2])

    def _forget(self, card):
        """Take a photo away, but keep its picture for going back."""
        p = card.pane
        if p.small is not None and card.loaded == card.version:
            self._keep(str(card.entry["path"]), (p.small, p.size_img))
        self.cards.remove(card)
        self.shift.pop(card, None)
        self.grid.removeWidget(card)
        card.hide()
        card.deleteLater()

    def _arrange(self):
        while self.grid.count():
            self.grid.takeAt(0)
        n, cols = len(self.cards), columns(len(self.cards), self.width(), self.height() - 50)
        for i in range(MOST):
            self.grid.setRowStretch(i, int(i <= (n - 1) // cols))
            self.grid.setColumnStretch(i, int(i < cols))
        for i, c in enumerate(self.cards):
            self.grid.addWidget(c, i // cols, i % cols)
        self.many.setVisible(not self.one)
        self.link_chk.setVisible(not self.one)

    def _say(self):
        n = len(self.photos)
        self.note.setText(f"{self.at + 1} of {n}{' selected' if self.only is not None else ''}" if n else "No photos")

    def _on_loaded(self, card, version, what, img, size):
        first = card.pane.size_img is None
        super()._on_loaded(card, version, what, img, size)
        p = card.pane
        if first and p.size_img and p.fit_mode and self.view and (self.one or card is self.active or self.link_chk.isChecked()):
            x, y, zoom = self.view
            p.look_at(x, y, zoom / max(p.size_img))
            p.refresh()

    # ---- choosing: always through the Library's selection
    def _activate(self, card):
        self.setFocus()
        if card is not self.active or len(self.lib.grid.selectedItems()) != 1:
            self.lib.select_photo(card.entry)

    def _rate_card(self, card, n):
        self._activate(card)
        self.lib.rate_entries([card.entry], 0 if card.entry["rating"] == n else n)

    def drop(self, _card=None):
        pass

    def step(self, d):
        if self.photos:
            i = max(0, min(len(self.photos) - 1, self.at + d))
            if i != self.at:
                self.lib.select_photo(self.photos[i])

    def ratings(self):
        for c in self.cards:
            c.show_rating()

    def toggle_zoom(self):
        if self.active is not None:
            self.zoom_to(1.0) if self.active.pane.fit_mode else self.fit()

    def zoom_step(self, way):
        if self.active is not None:
            self.zoom_to(self.active.pane.zoom * (1.25 if way > 0 else 0.8))

    def fit(self):
        self.view = None
        if self.active is not None:
            super().fit()

    def keyPressEvent(self, e):
        k, n = e.key(), 1 if self.one else self.n
        steps = {Qt.Key_Left: -1, Qt.Key_Right: 1, Qt.Key_Up: -1, Qt.Key_Down: 1, Qt.Key_PageUp: -n, Qt.Key_PageDown: n,
                 Qt.Key_Home: -len(self.photos), Qt.Key_End: len(self.photos)}
        if e.modifiers() & ~Qt.KeypadModifier:
            super().keyPressEvent(e)
        elif k in steps:
            self.step(steps[k])
        elif k == Qt.Key_Escape:
            self.left.emit()
        elif k in (Qt.Key_Return, Qt.Key_Enter):
            self.lib.open_develop()
        else:
            super().keyPressEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._arrange()

    # ---- the threads only live while it is in sight
    def showEvent(self, e):
        super().showEvent(e)
        self.start("library-large-photo")
        for c in self.cards:
            c.asked.clear()
            if c.loaded != c.version or c.pane.small is None:
                self._want(c, "small")
            else:
                c.asked.add("small")
                c.pane.refresh()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.stop()
