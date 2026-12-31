"""Look at photos large: two or more side by side with linked zoom, or one at a time, also
full screen. Photos show as in the thumbnails (your edit, or the filter's quick look).
Nothing here changes a photo; ratings go through the Library."""
from __future__ import annotations

import functools
import os
import queue
import threading
from collections import OrderedDict
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import core
from . import ir_thumbs as IT
from . import shortcuts as SC
from .widgets import (COLORS, ElideLabel, PhotoCanvas, WrapBar, accent, button, in_background, key_text, np_to_qimage, photo_hub,
                      set_style, set_tip, tool_button)

Qt = QtCore.Qt
MOST = 6                          # photos side by side
FIRST = 1600                      # long side of the picture shown first


class Pane(PhotoCanvas):
    """One photo. Draws the part in view itself: from a small copy while that is sharp
    enough, from the full-size photo (loaded when it is needed) when zoomed in."""

    clicked = QtCore.Signal()
    needFull = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.message = "Loading..."
        self.small = self.full = None
        self._less = None                 # the small copy at the size it was last shown
        self.thumb = None                 # shown, enlarged, until the small copy is there
        self.setMinimumSize(120, 90)
        self.viewChanged.connect(lambda _quick: self.refresh())

    def set_pictures(self, small=None, full=None, size=None):
        if small is not None:
            self.small, self.full = small, None
        if full is not None:
            self.full = full
        old, new = self.size_img, tuple(size)
        self.message = ""
        if old is None or self.fit_mode:
            self.set_photo_size(*new)
        else:                             # keep the same part of the photo in view
            cx, cy = self.centre()
            k = max(old) / max(new)
            self.size_img = new
            self.look_at(cx, cy, self.zoom * k)
        self.refresh()

    def soft(self):
        """Whether the small copy isn't sharp enough at this zoom."""
        if self.size_img is None or self.small is None or self.full is not None:
            return False
        shown = max(self.size_img) * min(self.zoom, 1.0) * self.devicePixelRatioF()
        have = max(self.small.width(), self.small.height())
        return shown > have * 1.05 and max(self.size_img) > have * 1.02

    def refresh(self):
        self.badge = "Loading full size..." if self.soft() else ""
        if self.badge:
            self.needFull.emit()
        self.update()

    # where the view is, in terms that mean the same on photos of another size
    def centre(self):
        w, h = self.size_img
        x, y = self.to_image(self.width() / 2, self.height() / 2)
        return x / w, y / h

    def look_at(self, cx, cy, zoom):
        """Centre the view on a point (0..1 of the photo) without telling anyone."""
        self.zoom = max(0.02, min(8.0, zoom))
        self.fit_mode = False
        self.ox = cx * self.size_img[0] - self.width() / 2 / self.zoom
        self.oy = cy * self.size_img[1] - self.height() / 2 / self.zoom
        self.clamp()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor(COLORS["photo"]))
        img = self.full if self.full is not None and self._big_enough() else self.small
        if img is not None and self.size_img:
            w, h = self.size_img
            x0, y0 = self.to_screen(0, 0)
            whole = QtCore.QRectF(x0, y0, w * self.zoom, h * self.zoom)
            if img is self.small:
                img = self._shrunk(whole.size() * self.devicePixelRatioF())
            part = whole.intersected(QtCore.QRectF(self.rect()))
            sx, sy = img.width() / whole.width(), img.height() / whole.height()
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, sx * self.devicePixelRatioF() > 0.5)
            p.drawImage(part, img, QtCore.QRectF((part.x() - x0) * sx, (part.y() - y0) * sy,
                                                 part.width() * sx, part.height() * sy))
            if self.badge:
                self._label(p, self.badge, QtCore.QPointF(self.width() / 2, 12), 0.5)
        elif self.thumb is not None and self.message:
            size = QtCore.QSizeF(self.thumb.size()).scaled(QtCore.QSizeF(self.size()), Qt.KeepAspectRatio)
            r = QtCore.QRectF(QtCore.QPointF(0, 0), size)
            r.moveCenter(QtCore.QRectF(self.rect()).center())
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
            p.drawImage(r, self.thumb, QtCore.QRectF(self.thumb.rect()))
            self._label(p, self.message, QtCore.QPointF(self.width() / 2, 12), 0.5)
        if self.message and (self.thumb is None or img is not None):
            p.setPen(QtGui.QColor(COLORS["photo_text"]))
            p.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, self.message)
        p.end()

    def _shrunk(self, size):
        """The small copy at the size it is shown, if that is much smaller: drawn straight, its grain would stand out."""
        if size.width() > 0.75 * self.small.width():
            return self.small
        key = (self.small.cacheKey(), round(size.width()), round(size.height()))
        if self._less is None or self._less[0] != key:
            self._less = key, self.small.scaled(max(1, key[1]), max(1, key[2]), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        return self._less[1]

    def _big_enough(self):
        """Use the full-size photo only where the small copy would be soft: shrinking a big
        picture this much would make fine detail shimmer."""
        shown = max(self.size_img) * self.zoom * self.devicePixelRatioF()
        return self.small is None or shown > max(self.small.width(), self.small.height()) * 1.05

    def mousePressEvent(self, e):
        self.clicked.emit()
        super().mousePressEvent(e)

    def keyPressEvent(self, e):
        e.ignore()                        # the window has the keys


class Card(QtWidgets.QFrame):
    """A pane with the photo's name, rating and a button that takes it out."""

    def __init__(self, entry, rate, drop):
        super().__init__()
        self.entry = entry
        self.setObjectName("card")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)
        self.pane = Pane()
        lay.addWidget(self.pane, 1)
        foot = QtWidgets.QHBoxLayout()
        foot.setContentsMargins(8, 2, 4, 2)
        foot.setSpacing(0)
        self.name = ElideLabel(Path(entry["path"]).name)
        foot.addWidget(self.name, 1)
        self.stars = []
        if rate is not None:
            self.reject_lbl = QtWidgets.QLabel("Rejected")
            set_style(self.reject_lbl, "color: {bad}; padding-right: 6px;")
            foot.addWidget(self.reject_lbl)
            for n in range(1, 6):
                b = QtWidgets.QToolButton()
                b.setObjectName("star")
                b.setText("★")
                b.setFocusPolicy(Qt.NoFocus)
                b.setAccessibleName(f"{n} star{'s' if n > 1 else ''}")
                set_tip(b, f"{n} star{'s' if n > 1 else ''} ({{viewer.rate{n}}})")
                b.clicked.connect(lambda _=False, n=n: rate(self, n))
                foot.addWidget(b)
                self.stars.append(b)
        self.drop_btn = tool_button("close", "Take out of the comparison (Delete); the photo isn't touched",
                                    lambda: drop(self))
        self.drop_btn.setFocusPolicy(Qt.NoFocus)
        foot.addWidget(self.drop_btn)
        lay.addLayout(foot)
        self.set_active(False)
        self.show_rating()

    def set_active(self, on):
        set_style(self, "#card { border: 2px solid " + ("{accent}" if on else "{border}") + "; background: {panel}; }")

    def show_rating(self):
        n = self.entry.get("rating") or 0
        for i, b in enumerate(self.stars):
            b.setProperty("on", i < n)
            b.style().unpolish(b)
            b.style().polish(b)
        if self.stars:
            self.reject_lbl.setVisible(n < 0)


class Panes(QtWidgets.QWidget):
    """Photos side by side that zoom together: what the window (Viewer) and the Library's own view (culling.py) share.
    rate(entries, n): saves a rating (None: no ratings here)."""

    _loaded = QtCore.Signal(object, int, str, object, object)
    KEEP = 1                                 # pictures kept for photos that aren't shown now

    def __init__(self, rate=None, parent=None, flags=Qt.WindowFlags()):
        super().__init__(parent, flags)
        self._rate = rate
        self.cards, self.active = [], None
        self.shift = {}                      # card -> how far its view is from the others' (0..1 of the photo)
        self.closed = False
        self.q = queue.PriorityQueue()
        self.count = 0
        self.ahead = OrderedDict()           # path -> (picture, size) of the next photos, loaded early
        self.looks = 0                       # goes up when photos look different
        self.soon = set()                    # the paths that are worth loading early
        self.workers = []
        self._loaded.connect(self._on_loaded)
        self.link_chk = QtWidgets.QCheckBox("Link zoom")
        self.link_chk.setChecked(True)
        self.link_chk.toggled.connect(self._link_toggled)
        photo_hub().looksChanged.connect(self._changed)

    def start(self, name):
        self.closed, self.q = False, queue.PriorityQueue()
        self.workers = [in_background(functools.partial(self._work, i, self.q), self, f"{name}-{i}") for i in range(2)]

    def stop(self):
        self.closed = True
        for _t in self.workers:
            self.q.put((-1, 0, None, 0, "", "", ()))
        self.workers = []

    # ---- the photos
    def _add(self, entry):
        c = Card(entry, self._rate_card if self._rate else None, self.drop)
        c.pane.clicked.connect(lambda c=c: self._activate(c))
        c.pane.viewChanged.connect(lambda _q, c=c: self._follow(c))
        c.pane.needFull.connect(lambda c=c: self._want(c, "full"))
        self.cards.append(c)
        self.shift[c] = (0.0, 0.0)
        c.asked = set()
        c.version, c.loaded = 0, None        # which version of its looks is wanted, and which is shown
        self._want(c, "small")
        return c

    def _activate(self, card):
        self.active = card
        for c in self.cards:
            c.set_active(c is card and len(self.cards) > 1)

    def load_ahead(self, entries):
        """The photos that probably come next, the likeliest first."""
        self.soon = {str(e["path"]) for e in entries}
        for e in entries:
            if str(e["path"]) not in self.ahead:
                self.count += 1
                self.q.put((2, self.count, None, 0, "ahead", str(e["path"]), self._others(e)))

    def _keep(self, path, got):
        self.ahead[path] = got
        while len(self.ahead) > self.KEEP:
            self.ahead.popitem(last=False)

    # ---- loading: the small copies first, a full-size photo only when zoomed in
    def _want(self, card, what):
        if what in card.asked:
            return
        card.asked.add(what)
        self.count += 1
        e = card.entry
        self.q.put((0 if what == "small" else 1, self.count, card, card.version, what, str(e["path"]), self._others(e)))

    @staticmethod
    def _others(e):
        return [str(o) for o in (e.get("twin"), *(e.get("outputs") or [])) if o]

    def _work(self, number, q):
        while True:
            job = q.get()
            stage, _n, card, version, what, path, others = job
            if self.closed or stage < 0 or q is not self.q:
                return
            if what == "ahead":
                if path in self.soon and path not in self.ahead:
                    looks = self.looks
                    try:
                        rgb, size = IT.sized(path, others, FIRST)
                        if looks == self.looks:
                            self._keep(path, (np_to_qimage(rgb), size))
                    except Exception:                # it will say so when it is opened
                        pass
                continue
            if card not in self.cards or version != card.version:
                continue
            if what == "full" and number:            # one at a time: a big RAW photo needs much memory
                q.put(job)
                threading.Event().wait(0.05)
                continue
            img = size = None
            try:
                got = self.ahead.get(path) if what == "small" else None
                if got is not None:
                    self._loaded.emit(card, version, what, *got)
                    continue
                if what == "small":
                    recipe = IT.recipe(path, others)
                    rgb = IT.cached(recipe, core.data_dir() / "thumbs") if recipe else None
                    if rgb is not None:
                        self._loaded.emit(card, version, "thumb", np_to_qimage(rgb), None)
                    rgb, size = IT.sized(path, others, FIRST)
                else:
                    rgb = IT.full_picture(path, others)
                    size = rgb.shape[1::-1]
                img = np_to_qimage(rgb)
            except RuntimeError as ex:
                if self.closed:
                    return
                core.alog(f"Viewer: can't show {path}: {ex}", "warning")
            except Exception as ex:
                core.alog(f"Viewer: can't show {path}: {ex}", "warning")
            try:
                self._loaded.emit(card, version, what, img, size)
            except RuntimeError:                     # closed meanwhile
                return

    def _on_loaded(self, card, version, what, img, size):
        if card not in self.cards or version != card.version:
            return
        p = card.pane
        if what == "thumb":
            if p.small is None:
                p.thumb = img
                p.update()
            return
        if img is None:
            if p.small is None:
                p.thumb = None
                p.set_message(f"Couldn't open {Path(card.entry['path']).name}")
            else:
                p.badge = "Full size couldn't be loaded"
                p.update()
            return
        p.set_pictures(size=size, **{what: img})
        card.loaded = version
        if what == "small" and self.link_chk.isChecked():
            lead = next((c for c in self.cards if c is not card and c.pane.size_img), None)
            if lead is not None:
                self._follow(lead)

    def _changed(self, paths):
        """A photo was edited or tagged: show it the new way."""
        same = lambda p: os.path.normcase(os.path.abspath(str(p)))
        names = None if paths is None else {same(p) for p in paths}
        self.ahead.clear()
        self.looks += 1
        for c in self.cards:
            e = c.entry
            if names is None or names & {same(f) for f in (e["path"], e.get("twin"), *(e.get("outputs") or [])) if f}:
                c.version += 1
                c.asked.clear()
                self._want(c, "small")

    # ---- zoom
    def _follow(self, lead):
        """Give the other photos the same view: the same part, at the same size on screen."""
        if not self.link_chk.isChecked() or lead not in self.cards or not lead.pane.size_img:
            return
        a = lead.pane
        cx, cy = a.centre()
        lx, ly = self.shift[lead]
        for c in self.cards:
            p = c.pane
            if c is lead or not p.size_img:
                continue
            if a.fit_mode:
                p.fit_mode, p.zoom = True, p.fit_zoom()
                p.ox = p.oy = 0.0
                p.clamp()
            else:
                sx, sy = self.shift[c]
                p.look_at(cx - lx + sx, cy - ly + sy, a.zoom * max(a.size_img) / max(p.size_img))
            p.refresh()

    def _link_toggled(self, on):
        """Linked again: photos keep the place they were given meanwhile."""
        lead = self.active.pane if self.active else None
        if not on or lead is None or not lead.size_img:
            return
        cx, cy = lead.centre()
        for c in self.cards:
            if c.pane.size_img and not c.pane.fit_mode and not lead.fit_mode:
                x, y = c.pane.centre()
                self.shift[c] = (x - cx, y - cy)
            else:
                self.shift[c] = (0.0, 0.0)
        self._follow(self.active)

    def fit(self):
        self.shift = {c: (0.0, 0.0) for c in self.cards}
        if self.active.pane.size_img:
            self.active.pane.fit()            # (the others follow if they are linked)

    def zoom_to(self, z):
        self.active.pane.set_zoom(z)

    def _rate_card(self, card, n):
        self._activate(card)
        self._rate([card.entry], n)
        card.show_rating()


class Viewer(Panes):
    """The window. entries: the photos to show ({"path", "twin", "outputs", "rating"}, as in
    the Library). more: the photos Left / Right step through when one is shown."""

    openInDevelop = QtCore.Signal(str)
    keys_place = "viewer"                            # its shortcuts, in shortcuts.py

    def __init__(self, entries, more=(), rate=None, parent=None):
        super().__init__(rate, parent, Qt.Window)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setObjectName("panel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setWindowTitle("Compare photos" if len(entries) > 1 else "Photo")
        self.more = list(more)
        self.start("viewer")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.bar = WrapBar((12, 8, 12, 8), 8)
        self.fit_btn = button("Fit", self.fit, "Show the whole photo ({viewer.fit}, or double-click)")
        self.full_btn = button("100%", lambda: self.zoom_to(1.0), "Actual size ({viewer.toggle_zoom}, or double-click a spot)")
        set_tip(self.link_chk, "Zoom and move all photos together ({viewer.link}). Switch it off to line one photo up with the "
                                 "others, then on again: it keeps its place.")
        self.note = ElideLabel("")
        self.note.setProperty("hint", True)
        self.screen_btn = button("Full screen", self.toggle_screen, "Full screen on or off ({viewer.full_screen})")
        for w in (self.fit_btn, self.full_btn, self.link_chk):
            self.bar.addWidget(w)
        self.bar.addWidget(self.note, 1)
        self.dev_btn = accent(button("Open in Develop", self._develop, "Edit the photo with the gold frame ({viewer.develop})"))
        self.close_btn = button("Close", self.close, "Close (Esc)")
        for w in (self.screen_btn, self.dev_btn, self.close_btn):
            self.bar.addWidget(w)
        for w in (self.fit_btn, self.full_btn, self.link_chk, self.screen_btn, self.dev_btn, self.close_btn):
            w.setFocusPolicy(Qt.NoFocus)     # the keys belong to the photos
        lay.addWidget(self.bar)
        self.grid = QtWidgets.QGridLayout()
        self.grid.setContentsMargins(6, 0, 6, 6)
        self.grid.setSpacing(6)
        lay.addLayout(self.grid, 1)
        self.setFocusPolicy(Qt.StrongFocus)
        for e in entries[:MOST]:
            self._add(e)
        self._arrange()
        self._activate(self.cards[0])
        self.resize(1200, 800)

    # ---- the photos
    def _arrange(self):
        while self.grid.count():
            self.grid.takeAt(0)
        for i in range(4):
            self.grid.setRowStretch(i, 0)
            self.grid.setColumnStretch(i, 0)
        n = len(self.cards)
        cols = {1: 1, 2: 2, 3: 3, 4: 2}.get(n, 3)
        for i, c in enumerate(self.cards):
            self.grid.addWidget(c, i // cols, i % cols)
            self.grid.setRowStretch(i // cols, 1)
            self.grid.setColumnStretch(i % cols, 1)
            c.drop_btn.setVisible(n > 1)
        self.link_chk.setVisible(n > 1)
        self._say()

    def _say(self):
        if len(self.cards) > 1:
            t = "Drag to move, Ctrl+wheel to zoom"
        else:
            i, n = self._place()
            t = f"{i + 1} of {n}" + SC.fill("  ({viewer.previous} / {viewer.next} for the others)") if n > 1 and i >= 0 else ""
        self.note.setText(t)

    def _place(self):
        path = str(self.cards[0].entry["path"])
        return next((i for i, e in enumerate(self.more) if str(e["path"]) == path), -1), len(self.more)

    def drop(self, card=None):
        card = card or self.active
        if len(self.cards) < 2 or card not in self.cards:
            return
        i = self.cards.index(card)
        self.cards.remove(card)
        self.shift.pop(card, None)
        self.grid.removeWidget(card)
        card.hide()
        card.deleteLater()
        self._arrange()
        self._activate(self.cards[min(i, len(self.cards) - 1)])

    def step(self, d):
        """The next photo when one is shown; the next frame when several are."""
        if len(self.cards) > 1:
            i = self.cards.index(self.active)
            self._activate(self.cards[(i + d) % len(self.cards)])
            return
        i, n = self._place()
        if i < 0 or not 0 <= i + d < n:
            return
        old = self.cards.pop()
        self.shift.clear()
        self.grid.removeWidget(old)
        old.hide()
        old.deleteLater()
        self._add(self.more[i + d])
        self._arrange()
        self._activate(self.cards[0])
        if 0 <= i + 2 * d < n:
            self.load_ahead([self.more[i + 2 * d]])

    # ---- the rest
    def toggle_screen(self):
        self.setWindowState(self.windowState() ^ Qt.WindowFullScreen)
        on = bool(self.windowState() & Qt.WindowFullScreen)
        self.screen_btn.setText("Leave full screen" if on else "Full screen")

    def _develop(self):
        path = str(self.active.entry["path"])
        self.close()
        self.openInDevelop.emit(path)

    def keyPressEvent(self, e):
        k = key_text(e)
        if k == "Esc":
            self.close()
        elif not self.run_action(SC.find(k, "viewer")):
            super().keyPressEvent(e)

    def run_action(self, action):
        """Do one of this window's shortcuts; False if it isn't one, or can't be done now."""
        do = (action or "").rpartition(".")[2]
        p = self.active.pane
        if do == "full_screen":
            self.toggle_screen()
        elif do == "fit":
            self.fit()
        elif do == "toggle_zoom":
            self.zoom_to(1.0) if p.fit_mode else self.fit()
        elif do == "zoom_in":
            self.zoom_to(p.zoom * 1.25)
        elif do == "zoom_out":
            self.zoom_to(p.zoom * 0.8)
        elif do in ("previous", "next"):
            self.step(1 if do == "next" else -1)
        elif do == "link" and len(self.cards) > 1:
            self.link_chk.toggle()
        elif do == "drop":
            self.drop()
        elif do == "develop":
            self._develop()
        elif self._rate and (do == "reject" or do.startswith("rate")):
            self._rate_card(self.active, -1 if do == "reject" else int(do[-1]))
        else:
            return False
        return True

    def closeEvent(self, e):
        self.stop()
        super().closeEvent(e)


def open_viewer(tab, entries, more, rate, develop, full_screen=False):
    """Show the window for a tab. develop(path): what 'Open in Develop' does."""
    v = Viewer(entries, more, rate, tab.window())
    v.openInDevelop.connect(develop)
    if full_screen:
        v.toggle_screen()
        v.show()
    else:
        v.showMaximized()
    v.setFocus()
    return v
