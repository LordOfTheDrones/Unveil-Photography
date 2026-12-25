"""The curve editor and the colour wheels of the Develop tab."""
from __future__ import annotations

import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

import ir_grade as G

from .widgets import COLORS

Qt = QtCore.Qt
CHANNEL_COLORS = {"rgb": COLORS["dark_fg"], "r": "#ef6a63", "g": "#62c46a", "b": "#6d9cf2"}


class CurveEditor(QtWidgets.QWidget):
    """A tone curve: click to add a point, drag it, double-click or right-click to take it
    away. Tab reaches it; Left / Right choose a point, with Shift or Up / Down they move it.
    `moved` fires while dragging, `done` when a change is finished."""

    moved = QtCore.Signal()
    done = QtCore.Signal()
    PAD, GRAB, MOST = 9, 12, 16

    def __init__(self, parent=None):
        super().__init__(parent)
        self.curves, self.channel, self.sel, self._drag = {}, "rgb", None, False
        self.setMinimumSize(160, 190)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.CrossCursor)
        self.setAccessibleName("Curve")
        self.setToolTip("Click to add a point and drag it. Double-click or right-click a point to remove it.\n"
                        "Left to right: dark to bright in the photo. Up: brighter.")

    def sizeHint(self):
        return QtCore.QSize(260, 230)

    def points(self):
        return [list(p) for p in G.curve_points(self.curves.get(self.channel))]

    def set_curves(self, curves):
        """Show these curves (not while a point is being dragged: it's the source then)."""
        if not self._drag:
            self.curves = {c: [list(p) for p in v] for c, v in (curves or {}).items()}
            n = len(self.points())
            self.sel = self.sel if self.sel is not None and self.sel < n else None
            self.update()

    def set_channel(self, c):
        self.channel, self.sel = c, None
        self.update()

    def value(self):
        return G.curves_in_use(self.curves)

    # ---- places
    def _box(self):
        p = self.PAD
        return QtCore.QRectF(p, p, max(1, self.width() - 2 * p), max(1, self.height() - 2 * p))

    def _at(self, x, y):
        b = self._box()
        return QtCore.QPointF(b.left() + x / 255 * b.width(), b.bottom() - y / 255 * b.height())

    def _from(self, pos):
        b = self._box()
        return (min(255.0, max(0.0, (pos.x() - b.left()) / b.width() * 255)),
                min(255.0, max(0.0, (b.bottom() - pos.y()) / b.height() * 255)))

    def _hit(self, pos):
        best = None
        for i, (x, y) in enumerate(self.points()):
            q = self._at(x, y) - pos
            d = math.hypot(q.x(), q.y())
            if d <= self.GRAB and (best is None or d < best[0]):
                best = (d, i)
        return None if best is None else best[1]

    # ---- changes
    def _store(self, pts, final):
        self.curves[self.channel] = pts
        self.update()
        (self.done if final else self.moved).emit()

    def _move(self, i, x, y, final=False):
        pts = self.points()
        lo = pts[i - 1][0] + 2 if i > 0 else 0
        hi = pts[i + 1][0] - 2 if i < len(pts) - 1 else 255
        pts[i] = [min(hi, max(lo, x)), min(255.0, max(0.0, y))]
        self._store(pts, final)

    def remove(self, i):
        """Take a point away; the two ends go back to the corners instead."""
        pts = self.points()
        if i in (0, len(pts) - 1):
            pts[i] = [0.0, 0.0] if i == 0 else [255.0, 255.0]
        else:
            del pts[i]
        self.sel = None
        self._store(pts, True)

    def mousePressEvent(self, e):
        i = self._hit(e.position())
        if e.button() == Qt.RightButton:
            if i is not None:
                self.remove(i)
            return
        if e.button() != Qt.LeftButton:
            return
        x, y = self._from(e.position())
        if i is None:
            pts = self.points()
            if len(pts) >= self.MOST:
                return
            i = next((k for k, p in enumerate(pts) if p[0] > x), len(pts))
            if any(abs(p[0] - x) < 2 for p in pts):
                return
            pts.insert(i, [x, y])
            self.curves[self.channel] = pts
        self.sel, self._drag = i, True
        self.update()
        self.moved.emit()

    def mouseMoveEvent(self, e):
        if self._drag and self.sel is not None:
            self._move(self.sel, *self._from(e.position()))
        else:
            self.setCursor(Qt.CrossCursor if self._hit(e.position()) is None else Qt.SizeAllCursor)

    def mouseReleaseEvent(self, e):
        if self._drag and e.button() == Qt.LeftButton:
            self._drag = False
            self.done.emit()

    def mouseDoubleClickEvent(self, e):
        i = self._hit(e.position())
        if e.button() == Qt.LeftButton and i is not None:
            self._drag = False
            self.remove(i)

    def keyPressEvent(self, e):
        pts, k = self.points(), e.key()
        if k in (Qt.Key_Left, Qt.Key_Right) and not e.modifiers() & Qt.ShiftModifier:
            step = 1 if k == Qt.Key_Right else -1
            self.sel = (0 if step > 0 else len(pts) - 1) if self.sel is None else (self.sel + step) % len(pts)
            self.update()
        elif self.sel is not None and k in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            dx, dy = {Qt.Key_Left: (-2, 0), Qt.Key_Right: (2, 0), Qt.Key_Up: (0, 2), Qt.Key_Down: (0, -2)}[k]
            self._move(self.sel, pts[self.sel][0] + dx, pts[self.sel][1] + dy, True)
        elif self.sel is not None and k in (Qt.Key_Delete, Qt.Key_Backspace):
            self.remove(self.sel)
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        b = self._box()
        p.setPen(QtGui.QPen(QtGui.QColor(COLORS["mark" if self.hasFocus() else "dark_border"]), 1))
        p.setBrush(QtGui.QColor(COLORS["dark"]))
        p.drawRoundedRect(b, 3, 3)
        p.setPen(QtGui.QPen(QtGui.QColor(COLORS["dark_border"]), 1))
        for f in (64, 128, 192):
            p.drawLine(self._at(f, 0), self._at(f, 255))
            p.drawLine(self._at(0, f), self._at(255, f))
        p.setPen(QtGui.QPen(QtGui.QColor(COLORS["dark_line"]), 1, Qt.DashLine))
        p.drawLine(self._at(0, 0), self._at(255, 255))
        order = [c for c in G.CURVES if c != self.channel and not G.is_straight(self.curves.get(c))] + [self.channel]
        for c in order:
            tab = G.curve_table(self.curves.get(c), 129)
            path = QtGui.QPainterPath(self._at(0, tab[0] * 255))
            for i, v in enumerate(tab[1:], 1):
                path.lineTo(self._at(i / 128 * 255, float(v) * 255))
            col = QtGui.QColor(CHANNEL_COLORS[c])
            if c != self.channel:
                col.setAlpha(110)
            p.setBrush(Qt.NoBrush)
            p.setPen(QtGui.QPen(col, 2 if c == self.channel else 1.4))
            p.drawPath(path)
        for i, (x, y) in enumerate(self.points()):
            on = i == self.sel
            p.setPen(QtGui.QPen(QtGui.QColor(COLORS["dark"]), 1.5))
            p.setBrush(QtGui.QColor(COLORS["mark"] if on else CHANNEL_COLORS[self.channel]))
            p.drawEllipse(self._at(x, y), 5.5 if on else 4.5, 5.5 if on else 4.5)
        p.end()


class ColorWheel(QtWidgets.QWidget):
    """Hue around, strength outwards. Drag to tint; double-click for none. `picked` when it's
    clicked at all (to show its sliders)."""

    moved = QtCore.Signal(float, float)
    done = QtCore.Signal(float, float)
    picked = QtCore.Signal()
    _disc = {}

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.name, self.hue, self.strength, self.light, self.current = name, 0.0, 0.0, 0.0, False
        self._down = False
        self.setMinimumSize(76, 130)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(f"{name} colour")
        self.setToolTip(f"{name}: drag towards a colour, further out is stronger. Double-click for none.")

    def sizeHint(self):
        return QtCore.QSize(120, 130)

    def set_value(self, hue, strength, light=0.0):
        self.hue, self.strength, self.light = float(hue), float(strength), float(light)
        self.update()

    def set_current(self, on):
        self.current = bool(on)
        self.update()

    def _circle(self):
        d = min(self.width() - 8, self.height() - 26)
        return QtCore.QPointF(self.width() / 2, 4 + d / 2), d / 2

    @classmethod
    def _picture(cls, d, ratio):
        n = max(8, int(d * ratio))
        if n not in cls._disc:
            v = (np.arange(n) + 0.5) / n * 2 - 1
            x, y = np.meshgrid(v, -v)
            r = np.hypot(x, y)
            h = (np.degrees(np.arctan2(y, x)) % 360) / 60
            full = np.clip(np.dstack([np.abs(h - 3) - 1, 2 - np.abs(h - 2), 2 - np.abs(h - 4)]), 0, 1)
            k = np.clip(r, 0, 1)[..., None]
            rgb = 0.36 * (1 - k) + (0.22 + 0.62 * full) * k
            a = np.clip((1 - r) * n / 2, 0, 1)
            px = (np.dstack([rgb[..., ::-1] * a[..., None], a]) * 255 + 0.5).astype(np.uint8)
            px = np.ascontiguousarray(px)
            fmt = QtGui.QImage.Format.Format_ARGB32_Premultiplied
            if len(cls._disc) > 12:
                cls._disc.clear()
            cls._disc[n] = QtGui.QPixmap.fromImage(QtGui.QImage(px.data, n, n, 4 * n, fmt).copy())
        return cls._disc[n]

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform, True)
        c, r = self._circle()
        box = QtCore.QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r)
        pm = self._picture(2 * r, self.devicePixelRatioF())
        p.drawPixmap(box, pm, QtCore.QRectF(pm.rect()))
        p.setBrush(Qt.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QColor(COLORS["gold" if self.current else "border"]), 2 if self.current else 1))
        p.drawEllipse(c, r, r)
        a = math.radians(self.hue)
        q = QtCore.QPointF(c.x() + math.cos(a) * r * self.strength / 100, c.y() - math.sin(a) * r * self.strength / 100)
        p.setPen(QtGui.QPen(QtGui.QColor(COLORS["bg"]), 3.5))
        p.drawEllipse(q, 5, 5)
        p.setPen(QtGui.QPen(QtGui.QColor(COLORS["fg"]), 2))
        p.drawEllipse(q, 5, 5)
        used = self.strength or self.light
        p.setPen(QtGui.QColor(COLORS["gold" if used else "fg" if self.current else "muted"]))
        p.drawText(QtCore.QRectF(0, self.height() - 21, self.width(), 20), Qt.AlignCenter, self.name)
        p.end()

    def _set(self, pos):
        c, r = self._circle()
        x, y = pos.x() - c.x(), c.y() - pos.y()
        s = min(1.0, math.hypot(x, y) / max(r, 1))
        if s > 0.02:
            self.hue = math.degrees(math.atan2(y, x)) % 360
        self.strength = 100 * s if s > 0.04 else 0.0
        self.update()

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        self.picked.emit()
        c, r = self._circle()
        d = e.position() - c
        self._down = math.hypot(d.x(), d.y()) <= r + 4            # (the name only chooses the wheel)
        self._from, self._going = e.position(), False

    def mouseMoveEvent(self, e):
        if self._down:
            if not self._going and (e.position() - self._from).manhattanLength() < 3:
                return
            self._going = True
            self._set(e.position())
            self.moved.emit(self.hue, self.strength)

    def mouseReleaseEvent(self, e):
        if self._down and e.button() == Qt.LeftButton:
            self._down = False
            if self._going:
                self.done.emit(self.hue, self.strength)

    def mouseDoubleClickEvent(self, e):
        self._down = False
        self.strength = 0.0
        self.update()
        self.done.emit(self.hue, 0.0)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.picked.emit()
        else:
            super().keyPressEvent(e)


class Swatch(QtGui.QIcon):
    """A small filled square of a colour (0..255 each), for lists."""

    def __init__(self, rgb):
        pm = QtGui.QPixmap(28, 28)
        pm.fill(QtGui.QColor(*[int(min(255, max(0, round(v)))) for v in rgb]))
        super().__init__(pm)
