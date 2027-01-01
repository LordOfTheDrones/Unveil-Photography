"""The Library's photos: as large as you like, under headings, with their stars and marks. The Library fills the list; the
places, the headings and the drawing are done here, so thousands of photos stay quick."""
from __future__ import annotations

from bisect import bisect_right

from PySide6 import QtCore, QtGui, QtWidgets

from . import lenses as LN
from . import library as LB
from . import review_util as RU
from .skins import readable
from .widgets import COLORS

Qt = QtCore.Qt
WORDS = Qt.UserRole + 1                  # what has been done with the photo: "cleaned, edited"
SMALLEST, USUAL, LARGEST = 110, 210, 480
EDGE, LINE, HEAD = 10, 22, 38            # the space around everything, a line of text, a heading
STAR = 15


class LibraryGrid(QtWidgets.QListWidget):
    starClicked = QtCore.Signal(int, int)            # row, stars
    stackClicked = QtCore.Signal(int)                # row: the number on a stack
    headClicked = QtCore.Signal(list, bool)          # the rows under it, and whether they join the selection
    larger = QtCore.Signal(int)                      # Ctrl+wheel: 1 or -1
    opened = QtCore.Signal(int)                      # Enter: a row
    laidOut = QtCore.Signal()

    def __init__(self, entry, picture):
        """entry(row): the photo as the Library keeps it. picture(row): its thumbnail as a QPixmap, or None."""
        super().__init__()
        self.entry, self.picture = entry, picture
        self.colour = lambda e: COLORS["fg"]
        self.side, self.names, self.marks = USUAL, True, True
        self.heads = []                              # [(row, text)]
        self._firsts = []
        self._parts, self._cols, self._cell, self._pic, self._high = [], 1, QtCore.QSize(1, 1), QtCore.QSize(1, 1), 0
        self._over = self._star = self._head_over = None
        self._badge_over = False
        self._from = None                            # where a rubber band was started
        self.setObjectName("photoGrid")
        self.setStyleSheet("QListWidget#photoGrid { padding: 0; }")
        self.setViewMode(QtWidgets.QListView.IconMode)
        self.setMovement(QtWidgets.QListView.Static)
        self.setResizeMode(QtWidgets.QListView.Adjust)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSelectionRectVisible(False)          # (drawn here)
        self.setMouseTracking(True)
        self.setAccessibleName("Photos")

    # ================================================================ places
    def set_heads(self, heads):
        self.heads = heads

    def set_side(self, side):
        """How wide a photo is, at least."""
        side = max(SMALLEST, min(LARGEST, round(side)))
        if side != self.side:
            self.side = side
            self._keep_in_sight()

    def show_words(self, names, marks):
        if (names, marks) != (self.names, self.marks):
            self.names, self.marks = names, marks
            self._keep_in_sight()

    def _keep_in_sight(self):
        """Lay out again; what was in the middle, or the photo that is selected, stays there."""
        row = self.currentRow()
        if row < 0 or not self.visualRect(self.model().index(row, 0)).intersects(self.viewport().rect()):
            rows = self.rows_between(0, self.viewport().height())
            row = rows[len(rows) // 2] if rows else -1
        self.doItemsLayout()
        if row >= 0:
            self.scrollTo(self.model().index(row, 0), QtWidgets.QAbstractItemView.PositionAtCenter)

    def _lay(self):
        n, wide = self.count(), max(1, self.viewport().width() - 2 * EDGE)
        self._cols = max(1, wide // self.side)
        w = min(wide // self._cols, round(self.side * 1.6))              # they fill the width
        self._pic = QtCore.QSize(w - 16, round((w - 16) * 0.72))
        self._cell = QtCore.QSize(w, self._pic.height() + 14 + LINE * (self.names + self.marks))
        self._parts, y = [], EDGE                    # (first row, photos, top of the heading, top of the photos)
        starts = [r for r, _t in self.heads if r < n] or [0]
        for i, first in enumerate(starts):
            many = (starts[i + 1] if i + 1 < len(starts) else n) - first
            top = y + (HEAD if self.heads else 0)
            self._parts.append((first, many, y, top))
            y = top + -(-many // self._cols) * self._cell.height() + (8 if self.heads else 0)
        self._high = y + EDGE
        self._firsts = [p[0] for p in self._parts]

    def cell(self):
        return self._cell

    def picture_size(self):
        return self._pic

    def _rect(self, row):
        """A photo's place in the whole list."""
        first, _n, _y, top = self._parts[bisect_right(self._firsts, row) - 1]
        line, col = divmod(row - first, self._cols)
        return QtCore.QRect(QtCore.QPoint(EDGE + col * self._cell.width(), top + line * self._cell.height()), self._cell)

    def _row_at(self, x, y):
        """The photo at a place in the whole list, or None."""
        if not self._parts or not EDGE <= x < EDGE + self._cols * self._cell.width():
            return None
        i = bisect_right([p[3] for p in self._parts], y) - 1
        if i < 0:
            return None
        first, many, _y, top = self._parts[i]
        k = (y - top) // self._cell.height() * self._cols + (x - EDGE) // self._cell.width()
        return first + k if k < many and first + k < self.count() else None

    def rows_between(self, y0, y1):
        """The photos that can be seen between two heights of the window."""
        off, out = self.verticalOffset(), []
        y0, y1, h, n = y0 + off, y1 + off, self._cell.height(), self.count()
        for first, many, _y, top in self._parts:
            if top > y1:
                break
            a, b = max(0, (y0 - top) // h), (y1 - top) // h
            out += range(first + a * self._cols, min(first + many, first + (b + 1) * self._cols, n))
        return out

    def _head_at(self, pos):
        y = pos.y() + self.verticalOffset()
        if self.heads:
            for i, (_first, _n, top, _t) in enumerate(self._parts):
                if top <= y < top + HEAD:
                    return i
        return None

    # ---- what Qt asks for
    def doItemsLayout(self):
        self._lay()
        QtWidgets.QAbstractItemView.doItemsLayout(self)
        self.laidOut.emit()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if e.size().width() != e.oldSize().width():
            self._keep_in_sight()
        else:
            self.updateGeometries()
            self.laidOut.emit()

    def updateGeometries(self):
        bar, vh = self.verticalScrollBar(), self.viewport().height()
        bar.setPageStep(vh)
        bar.setSingleStep(max(20, self._cell.height() // 3))
        bar.setRange(0, max(0, self._high - vh))
        self.horizontalScrollBar().setRange(0, 0)

    def verticalOffset(self):
        return self.verticalScrollBar().value()

    def horizontalOffset(self):
        return 0

    def scrollContentsBy(self, _dx, _dy):
        self.viewport().update()
        self._point(self.viewport().mapFromGlobal(QtGui.QCursor.pos()))

    def visualRect(self, index):
        if not index.isValid() or not self._parts or index.row() >= self.count():
            return QtCore.QRect()
        return self._rect(index.row()).translated(0, -self.verticalOffset())

    def indexAt(self, pos):
        row = self._row_at(pos.x(), pos.y() + self.verticalOffset())
        return QtCore.QModelIndex() if row is None else self.model().index(row, 0)

    def visualRegionForSelection(self, _selection):
        return QtGui.QRegion(self.viewport().rect())

    def scrollTo(self, index, hint=QtWidgets.QAbstractItemView.EnsureVisible):
        if not index.isValid():
            return
        if sum(p[1] for p in self._parts) != self.count():       # just filled
            self.doItemsLayout()
        r, bar, vh = self._rect(index.row()), self.verticalScrollBar(), self.viewport().height()
        top, bottom, y = r.top() - EDGE, r.bottom() + EDGE, bar.value()
        if any(p[0] == index.row() for p in self._parts) and self.heads:
            top -= HEAD                                          # its heading too
        views = QtWidgets.QAbstractItemView
        if hint == views.PositionAtCenter:
            y = r.center().y() - vh // 2
        elif hint == views.PositionAtTop or top < y:
            y = top
        elif hint == views.PositionAtBottom or bottom > y + vh:
            y = bottom - vh
        bar.setValue(y)

    def moveCursor(self, action, _modifiers):
        n, row = self.count(), self.currentIndex().row()
        if not n:
            return QtCore.QModelIndex()
        A = QtWidgets.QAbstractItemView
        if row < 0:
            row = 0
        elif action in (A.MoveLeft, A.MovePrevious):
            row -= 1
        elif action in (A.MoveRight, A.MoveNext):
            row += 1
        elif action == A.MoveHome:
            row = 0
        elif action == A.MoveEnd:
            row = n - 1
        else:
            down = action in (A.MoveDown, A.MovePageDown)
            lines = max(1, self.viewport().height() // self._cell.height()) if action in (A.MovePageUp, A.MovePageDown) else 1
            for _ in range(lines):
                row = self._line(row, down)
        return self.model().index(max(0, min(n - 1, row)), 0)

    def _line(self, row, down):
        """The photo a line further down or up, also under another heading."""
        i = bisect_right(self._firsts, row) - 1
        first, many = self._parts[i][:2]
        line, col = divmod(row - first, self._cols)
        line += 1 if down else -1
        if line < 0:
            if not i:
                return row
            first, many = self._parts[i - 1][:2]
            line = (many - 1) // self._cols
        elif line > (many - 1) // self._cols:
            if i + 1 == len(self._parts):
                return row
            first, many, line = *self._parts[i + 1][:2], 0
        return first + min(line * self._cols + col, many - 1)

    def setSelection(self, rect, command):
        m, sel = self.model(), QtCore.QItemSelection()
        if self.state() == QtWidgets.QAbstractItemView.DragSelectingState:          # a rubber band
            r = rect.normalized()
            rows = [i for i in self.rows_between(r.top(), r.bottom()) if self.visualRect(m.index(i, 0)).intersects(r)]
            start = None
            for a, b in zip(rows, rows[1:] + [None]):            # in runs: they are quicker to select
                start = a if start is None else start
                if b != a + 1:
                    sel.select(m.index(start, 0), m.index(a, 0))
                    start = None
        else:                                                    # from the photo it began at to this one, in their order
            now = self.currentIndex()
            ends = [(rect.topLeft(), rect.bottomRight()), (rect.topRight(), rect.bottomLeft())]
            ends = [(self.indexAt(a), self.indexAt(b)) for pair in ends for a, b in (pair, pair[::-1])]
            other = next((b for a, b in ends if b.isValid() and a == now), None)
            at = self.indexAt(rect.topLeft())
            if (rect.width(), rect.height()) != (1, 1):           # (it may run backwards)
                at = now
            if at.isValid():
                a, b = sorted((at.row(), other.row() if other is not None else at.row()))
                sel.select(m.index(a, 0), m.index(b, 0))
        self.selectionModel().select(sel, command)

    # ================================================================ the mouse and keys
    def _star_at(self, pos, row):
        """The star of a photo under the mouse, 1 to 5, or None."""
        if row is None or not self.marks:
            return None
        r = self._rect(row).translated(0, -self.verticalOffset())
        n = (pos.x() - r.left() - 8) // STAR + 1
        return n if r.bottom() - LINE - 5 <= pos.y() <= r.bottom() - 4 and 1 <= n <= 5 else None

    def _badge(self, r, e):
        """Where the number of a stack is, on its top photo in the cell r. None: there is none."""
        s = e.get("stack") if e else None
        if not s or s["at"]:
            return None
        return QtCore.QRect(r.left() + 12, r.top() + 10 + LINE * self.names, 30 + 8 * len(str(s["n"])), 22)

    def _badge_at(self, pos, row):
        """Is the mouse on the number of a stack?"""
        b = None if row is None else self._badge(self._rect(row).translated(0, -self.verticalOffset()), self.entry(row))
        return b is not None and b.contains(pos)

    def _point(self, pos):
        inside = self.viewport().rect().contains(pos) and self.viewport().underMouse()
        row = self._row_at(pos.x(), pos.y() + self.verticalOffset()) if inside else None
        now = (row, self._star_at(pos, row), self._head_at(pos) if inside and row is None else None, self._badge_at(pos, row))
        if now != (self._over, self._star, self._head_over, self._badge_over):
            self._over, self._star, self._head_over, self._badge_over = now
            hand = self._star is not None or self._head_over is not None or self._badge_over
            self.viewport().setCursor(Qt.PointingHandCursor if hand else Qt.ArrowCursor)
            self.viewport().update()

    def mouseMoveEvent(self, e):
        super().mouseMoveEvent(e)
        self._point(e.position().toPoint())
        if self.state() == QtWidgets.QAbstractItemView.DragSelectingState:
            self.viewport().update()

    def mousePressEvent(self, e):
        pos = e.position().toPoint()
        if e.button() == Qt.LeftButton:
            row = self.indexAt(pos).row()
            star, head = self._star_at(pos, row if row >= 0 else None), self._head_at(pos)
            if star is not None:
                self.starClicked.emit(row, star)
                return
            if self._badge_at(pos, row if row >= 0 else None):
                self.stackClicked.emit(row)
                return
            if head is not None:
                first, many = self._parts[head][:2]
                self.headClicked.emit(list(range(first, first + many)), bool(e.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)))
                return
        self._from = pos + QtCore.QPoint(0, self.verticalOffset())
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        self._from = None
        self.viewport().update()

    def mouseDoubleClickEvent(self, e):
        pos = e.position().toPoint()
        row = self.indexAt(pos).row()
        at = row if row >= 0 else None
        if self._head_at(pos) is not None or self._star_at(pos, at) is not None or self._badge_at(pos, at):
            self.mousePressEvent(e)                              # two quick clicks on the stars
        else:
            super().mouseDoubleClickEvent(e)

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self._over = self._star = self._head_over = None
        self._badge_over = False
        self.viewport().update()

    def wheelEvent(self, e):
        d = e.angleDelta().y()
        if e.modifiers() & Qt.ControlModifier:
            if d:
                self.larger.emit(1 if d > 0 else -1)
            e.accept()
        else:
            super().wheelEvent(e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.currentRow() >= 0:
            self.opened.emit(self.currentRow())
        else:
            super().keyPressEvent(e)

    def viewportEvent(self, e):
        if e.type() == QtCore.QEvent.ToolTip and self._head_over is not None:
            QtWidgets.QToolTip.showText(e.globalPos(), "Click to select these photos; Ctrl+click adds them", self)
            return True
        s = (self.entry(self._over) or {}).get("stack") if self._badge_over and self._over is not None else None
        if s and e.type() == QtCore.QEvent.ToolTip:          # (it may have been taken apart under the mouse)
            QtWidgets.QToolTip.showText(e.globalPos(), f"A stack of {s['n']} photos: click to {'close' if s['open'] else 'open'} it", self)
            return True
        return super().viewportEvent(e)

    # ================================================================ drawing
    def paintEvent(self, e):
        p = QtGui.QPainter(self.viewport())
        p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform | QtGui.QPainter.TextAntialiasing, True)
        area, off, m, picked = e.rect(), self.verticalOffset(), self.model(), self.selectionModel()
        small = QtGui.QFont(self.font())
        small.setPixelSize(12)
        now = self.currentIndex().row() if self.hasFocus() else -1
        for row in self.rows_between(area.top(), area.bottom()):
            self._photo(p, self._rect(row).translated(0, -off), row, picked.isSelected(m.index(row, 0)), row == now, small)
        if self.heads:
            bold = QtGui.QFont(self.font())
            bold.setWeight(QtGui.QFont.DemiBold)
            for i, (_first, many, top, _t) in enumerate(self._parts):
                r = QtCore.QRect(EDGE + 6, top - off, self.viewport().width() - 2 * EDGE - 12, HEAD)
                if r.intersects(area):
                    p.setFont(bold)
                    p.setPen(QtGui.QColor(COLORS["gold" if i == self._head_over else "fg"]))
                    count = f"{many} photo{'s' if many != 1 else ''}"
                    text = p.fontMetrics().elidedText(self.heads[i][1], Qt.ElideRight, r.width() - 110)
                    used = p.fontMetrics().horizontalAdvance(text)
                    p.drawText(r, int(Qt.AlignVCenter | Qt.AlignLeft), text)
                    p.setFont(small)
                    p.setPen(QtGui.QColor(COLORS["muted"]))
                    p.drawText(r.adjusted(used + 12, 1, 0, 1), int(Qt.AlignVCenter | Qt.AlignLeft), count)
        if self._from is not None and self.state() == QtWidgets.QAbstractItemView.DragSelectingState:
            band = QtCore.QRect(self._from - QtCore.QPoint(0, off), self.viewport().mapFromGlobal(QtGui.QCursor.pos())).normalized()
            fill = QtGui.QColor(COLORS["accent"])
            p.setPen(QtGui.QPen(fill, 1))
            fill.setAlpha(40)
            p.setBrush(fill)
            p.drawRect(band)
        p.end()

    def _photo(self, p, r, row, picked, now, font):
        e = self.entry(row)
        if e is None:
            return
        over, away, stack = row == self._over, e["rating"] < 0, e.get("stack")
        if stack:
            self._behind(p, r, stack)
        box = QtCore.QRectF(r).adjusted(3, 3, -3, -3)
        ground = QtGui.QColor(COLORS["field"] if picked else COLORS["panel"])
        if e["labels"]:                                          # a hint of its colour
            c, k = QtGui.QColor(LB.LABEL_COLORS[e["labels"][0]]), 0.14
            ground = QtGui.QColor(*(round(a * (1 - k) + b * k) for a, b in zip(ground.getRgb()[:3], c.getRgb()[:3])))
        line, width = ("accent", 2.5) if picked else ("line", 1) if now or over else (None, 0)
        p.setPen(QtGui.QPen(QtGui.QColor(COLORS[line]), width) if line else Qt.NoPen)
        p.setBrush(ground)
        p.drawRoundedRect(box, 5, 5)
        text = lambda c: QtGui.QColor(readable(c, ground.name()))  # noqa: E731
        p.setFont(font)
        fm, left, wide, y = p.fontMetrics(), r.left() + 8, r.width() - 16, r.top() + 6
        middle = int(Qt.AlignVCenter | Qt.AlignLeft)
        if self.names:
            tag = LN.filter_name(e.get("tag") or "").removesuffix("nm")
            room = wide
            if tag and wide > 110:
                tw = min(fm.horizontalAdvance(tag) + 3, wide // 2)
                p.setPen(text(COLORS["accent"]))
                p.drawText(QtCore.QRect(left + wide - tw, y, tw, LINE - 4), middle, fm.elidedText(tag, Qt.ElideRight, tw))
                room -= tw + 8
            name = e["path"].name + (" +JPG" if e["twin"] else "")
            p.setPen(text(self.colour(e)))
            p.drawText(QtCore.QRect(left, y, room, LINE - 4), middle, fm.elidedText(name, Qt.ElideMiddle, room))
            y += LINE
        pic, pm = QtCore.QRectF(QtCore.QPointF(left, y), QtCore.QSizeF(self._pic)), self.picture(row)
        if pm is not None and not pm.isNull():
            s = min(pic.width() / pm.width(), pic.height() / pm.height())
            w, h = pm.width() * s, pm.height() * s
            p.setOpacity(0.35 if away else 1)
            p.drawPixmap(QtCore.QRectF(pic.center().x() - w / 2, pic.center().y() - h / 2, w, h), pm, QtCore.QRectF(pm.rect()))
            p.setOpacity(1)
        else:
            p.fillRect(pic, QtGui.QColor(COLORS["bg"]))
        if stack and not stack["at"]:
            self._number(p, self._badge(r, e), stack, over and self._badge_over, font)
        if not self.marks:
            return
        y = r.bottom() - LINE - 3
        lit = self._star if over and self._star else max(0, e["rating"])
        x = left
        if away and not (over and self._star):
            p.setPen(text(COLORS["bad"]))
            p.drawText(QtCore.QRect(x, y, wide, LINE), middle, "Rejected")
            x += fm.horizontalAdvance("Rejected") + 8
        elif lit or over:
            big = QtGui.QFont(font)
            big.setPixelSize(14)
            p.setFont(big)
            for n in range(5 if over else lit):
                p.setPen(text(COLORS["accent"]) if n < lit else QtGui.QColor(COLORS["line"]))
                p.drawText(QtCore.QRect(x + n * STAR, y, STAR, LINE), int(Qt.AlignCenter), "★")
            p.setFont(font)
            x += (5 if over else lit) * STAR + 6
        p.setPen(QtGui.QPen(QtGui.QColor(COLORS["bg"]), 1))
        for lab in e["labels"]:
            p.setBrush(QtGui.QColor(LB.LABEL_COLORS[lab]))
            p.drawEllipse(QtCore.QRectF(x, y + LINE / 2 - 5, 10, 10))
            x += 13
        words, room = self.item(row).data(WORDS) or "", left + wide - x - 4
        while words and fm.horizontalAdvance(words) > room and ", " in words:
            words = words.rsplit(", ", 1)[0] + "…" if not words.endswith("…") else words[:-1].rsplit(", ", 1)[0] + "…"
        if words and fm.horizontalAdvance(words) <= room:
            p.setPen(text(COLORS["muted"]))
            p.drawText(QtCore.QRect(x, y, left + wide - x, LINE), int(Qt.AlignVCenter | Qt.AlignRight), words)


    def _behind(self, p, r, stack):
        """What shows that photos are a stack: a band that joins an open one, more photos peeping out behind a closed one."""
        p.setPen(Qt.NoPen)
        if stack["open"]:
            p.setBrush(QtGui.QColor(COLORS["line"]))
            first, last = not stack["at"], stack["at"] == stack["n"] - 1
            p.save()
            p.setClipRect(r)
            p.drawRoundedRect(QtCore.QRectF(r).adjusted(0 if first else -9, 0, 0 if last else 9, 0), 7, 7)
            p.restore()
        else:
            p.setPen(QtGui.QPen(QtGui.QColor(COLORS["muted"]), 1))
            p.setBrush(QtGui.QColor(COLORS["line"]))
            p.drawRoundedRect(QtCore.QRectF(r).adjusted(9, 0.5, -0.5, -9), 5, 5)
            p.drawRoundedRect(QtCore.QRectF(r).adjusted(6, 2, -2, -6), 5, 5)

    def _number(self, p, b, stack, over, font):
        """How many photos a stack has, with an arrow: click it to open or close the stack."""
        p.setPen(QtGui.QPen(QtGui.QColor(COLORS["accent" if over else "line"]), 1.5))
        p.setBrush(QtGui.QColor(COLORS["panel"]))
        p.drawRoundedRect(QtCore.QRectF(b), 5, 5)
        c = QtGui.QColor(readable(COLORS["fg"], COLORS["panel"]))
        bold = QtGui.QFont(font)
        bold.setWeight(QtGui.QFont.DemiBold)
        p.setFont(bold)
        p.setPen(c)
        p.drawText(b.adjusted(8, 0, 0, 0), int(Qt.AlignVCenter | Qt.AlignLeft), str(stack["n"]))
        p.setFont(font)
        x, y = b.right() - 11, b.center().y() + 0.5
        p.setPen(QtGui.QPen(c, 1.6))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(x - 4, y - 2), QtCore.QPointF(x, y + 2), QtCore.QPointF(x + 4, y - 2)] if stack["open"]
                                       else [QtCore.QPointF(x - 2, y - 4), QtCore.QPointF(x + 2, y), QtCore.QPointF(x - 2, y + 4)]))


def scale_for(size, ratio):
    """How many times the usual thumbnail (RU.SCALES) is needed for pictures of this size on a screen."""
    need = max(size.width() / RU.TW, size.height() / RU.TH) * ratio
    return next((n for n in RU.SCALES if need <= n * 1.15), RU.SCALES[-1])
