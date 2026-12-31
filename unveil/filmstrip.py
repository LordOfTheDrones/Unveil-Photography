"""The filmstrip below the photo in Develop: the photos of the Library as they are shown there (same order, same lenses
and filters, also an album), or else those in the open photo's folder."""
from __future__ import annotations

import os
import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import core
from . import develop_store as DS
from . import keywords as KW
from . import library as LB
from . import lenses as LN
from . import review_util as RU
from .widgets import (COLORS, Bridge, ElideLabel, ThumbCache, ThumbLoader, hint, set_icon, tool_button)

Qt = QtCore.Qt
NAME = Qt.UserRole
LOWEST, USUAL, HIGHEST = 64, 84, 126            # how high it can be: the thumbnails are no larger


def norm(p):
    return os.path.normcase(os.path.abspath(str(p)))


def _about(e):
    """A photo's name and what is known about it, for its tooltip."""
    bits = [Path(e["path"]).name]
    if e.get("tag"):
        bits.append(LB.FILTERS.get(e["tag"], ("",))[0])
    if e.get("rating"):
        bits.append("Rejected" if e["rating"] < 0 else f"{e['rating']} star{'s' if e['rating'] != 1 else ''}")
    return bits + (["Edited"] if e["edited"] else [])


class _Photos(QtCore.QAbstractListModel):
    """The photos: {"path", "key", "twin", "edited", "tag", "rating"}. (Not a QListWidget: that needs an item for each,
    which takes a while for thousands.)"""

    def __init__(self, parent, thumbs):
        super().__init__(parent)
        self.thumbs, self.rows, self.at = thumbs, [], {}

    def rowCount(self, parent=QtCore.QModelIndex()):  # noqa: B008
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        e = self.rows[index.row()]
        if role == NAME:
            return e
        if role == Qt.DecorationRole:
            return self.thumbs.get(e["path"])
        if role == Qt.ToolTipRole:
            return "\n".join(_about(e))
        if role == Qt.AccessibleTextRole:
            return ", ".join(_about(e))
        return None

    def set_rows(self, rows):
        """Returns whether they are other photos, or in another order."""
        other = [e["key"] for e in rows] != [e["key"] for e in self.rows]
        if other:
            self.beginResetModel()
        self.rows = rows
        self.at = {e["twin"]: i for i, e in enumerate(rows) if e["twin"]}
        self.at.update((e["key"], i) for i, e in enumerate(rows))
        if other:
            self.endResetModel()
        elif rows:
            self.dataChanged.emit(self.index(0), self.index(len(rows) - 1))
        return other


class _Delegate(QtWidgets.QStyledItemDelegate):
    def paint(self, p, opt, index):
        r = QtCore.QRectF(opt.rect).adjusted(4, 3, -4, -3)
        e = index.data(NAME)
        p.save()
        p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform, True)
        path = QtGui.QPainterPath()
        path.addRoundedRect(r, 3, 3)
        p.fillPath(path, QtGui.QColor(COLORS["field"]))
        ic = index.data(Qt.DecorationRole)
        pm = ic.pixmap(RU.TW, RU.TH) if ic else None
        p.setClipPath(path)
        if pm is not None and not pm.isNull():
            dw, dh = pm.width() / pm.devicePixelRatio(), pm.height() / pm.devicePixelRatio()
            s = max(r.width() / dw, r.height() / dh)
            w, h = r.width() / s * pm.devicePixelRatio(), r.height() / s * pm.devicePixelRatio()
            p.setOpacity(0.35 if (e.get("rating") or 0) < 0 else 1)       # a rejected one is faint
            p.drawPixmap(r, pm, QtCore.QRectF((pm.width() - w) / 2, (pm.height() - h) / 2, w, h))
            p.setOpacity(1)
        self._words(p, r, e, opt.font)
        p.setClipping(False)
        strip = self.parent()
        now = strip.current is not None and strip.current in (e["key"], e["twin"])
        if now or opt.state & QtWidgets.QStyle.State_MouseOver:
            p.setPen(QtGui.QPen(QtGui.QColor(COLORS["accent"] if now else COLORS["line"]), 3 if now else 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r, 3, 3)
        if e["edited"]:
            p.setPen(QtGui.QPen(QtGui.QColor(COLORS["bg"]), 2))
            p.setBrush(QtGui.QColor(COLORS["accent"]))
            p.drawEllipse(r.bottomRight() + QtCore.QPointF(-9, -9), 5, 5)
        p.restore()

    @staticmethod
    def _words(p, r, e, font):
        """The filter and the stars, on a dark band at the bottom."""
        n = e.get("rating") or 0
        tag, stars = LN.filter_name(e.get("tag") or "").removesuffix("nm"), "★" * n if n > 0 else ""
        if not (tag or stars):
            return
        f = QtGui.QFont(font)
        f.setPixelSize(11)
        p.setFont(f)
        fm = QtGui.QFontMetrics(f)
        band = QtCore.QRectF(r.left(), r.bottom() - fm.height() - 2, r.width(), fm.height() + 2)
        dark = QtGui.QColor(COLORS["dark"])
        dark.setAlpha(170)
        p.fillRect(band, dark)
        box = band.adjusted(7, 0, -20, 0)                     # (the dot of an edit is at the right)
        if stars:
            p.setPen(QtGui.QColor(COLORS["mark"]))
            p.drawText(box, int(Qt.AlignVCenter | Qt.AlignLeft), stars)
            box.setLeft(box.left() + fm.horizontalAdvance(stars) + 5)
        if tag and (not stars or fm.horizontalAdvance(tag) <= box.width()):
            p.setPen(QtGui.QColor(COLORS["dark_fg"]))
            p.drawText(box, int(Qt.AlignVCenter | Qt.AlignLeft), fm.elidedText(tag, Qt.ElideRight, int(box.width())))

    def sizeHint(self, opt, index):
        h = self.parent().height() - 14
        return QtCore.QSize(round(h * 104 / 70), h)


class _Head(QtWidgets.QWidget):
    """The line above the photos. Dragging it makes them larger or smaller."""
    dragged = QtCore.Signal(int)                             # how far up
    let_go = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.at = None

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.at = e.globalPosition().y()

    def mouseMoveEvent(self, e):
        if self.at is not None:
            self.dragged.emit(round(self.at - e.globalPosition().y()))

    def mouseReleaseEvent(self, e):
        if self.at is not None:
            self.at = None
            self.let_go.emit()


class Filmstrip(QtWidgets.QWidget):
    """Reads a folder and the thumbnails in the background; a gold dot marks photos with a remembered edit.
    library: the Library tab, if there is one."""

    picked = QtCore.Signal(str)

    def __init__(self, library=None):
        super().__init__()
        self.setObjectName("strip")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.library = library
        self.path = self.current = self.folder = None
        self.way = 1                             # which way the user is going through the photos
        self.token = 0
        self.thumbs = ThumbCache(400)
        self.model = _Photos(self, self.thumbs)
        self.loader = ThumbLoader(self.thumbs, 2, name="filmstrip-thumbs")
        self.loader.ready.connect(self._thumb_ready)
        self.loader.again.connect(lambda: self.isVisible() and self.timer.start())
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 0, 4, 4)
        lay.setSpacing(0)

        self.head = _Head()
        self.head.setToolTip("Drag up or down to make the photos larger or smaller")
        self.head.dragged.connect(self._drag)
        self.head.let_go.connect(self._keep_height)
        hl = QtWidgets.QHBoxLayout(self.head)
        hl.setContentsMargins(12, 2, 0, 0)
        hl.setSpacing(8)
        self.title = ElideLabel()
        self.title.setProperty("hint", True)
        self.title.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.count = hint("", wrap=False)
        self.count.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide_btn = tool_button("chev_down", "Show or hide the filmstrip ({develop.filmstrip})", self.toggle, size=14)
        self.hide_btn.setFocusPolicy(Qt.TabFocus)
        hl.addWidget(self.title, 1)
        hl.addWidget(self.count)
        hl.addWidget(self.hide_btn)
        lay.addWidget(self.head)

        self.row = QtWidgets.QWidget()
        rl = QtWidgets.QHBoxLayout(self.row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(2)
        self.prev_btn = tool_button("prev", "Previous photo ({develop.previous})", lambda: self.step(-1))
        self.next_btn = tool_button("next", "Next photo ({develop.next})", lambda: self.step(1))
        self.list = QtWidgets.QListView()
        self.list.setModel(self.model)
        self.list.setFlow(QtWidgets.QListView.LeftToRight)
        self.list.setWrapping(False)
        self.list.setUniformItemSizes(True)
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.list.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.list.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setFocusPolicy(Qt.NoFocus)           # the arrow keys belong to the whole tab
        self.list.setMouseTracking(True)
        self.list.setStyleSheet("QListView { background: transparent; border: none; padding: 0; }")
        self.list.setItemDelegate(_Delegate(self.list))
        self.list.current = None
        self.list.clicked.connect(lambda i: self.picked.emit(i.data(NAME)["path"]))
        self.list.wheelEvent = self._wheel
        self.list.setAccessibleName("Photos in the filmstrip")
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._want_visible)
        self.list.horizontalScrollBar().valueChanged.connect(lambda _: self.timer.start())
        rl.addWidget(self.prev_btn)
        rl.addWidget(self.list, 1)
        rl.addWidget(self.next_btn)
        lay.addWidget(self.row)
        self.later = QtCore.QTimer(self)               # the Library may change many times in a row
        self.later.setSingleShot(True)
        self.later.setInterval(150)
        self.later.timeout.connect(self._again)
        st = core.load_state()
        h = st.get("filmstrip_height")
        self._height(h if isinstance(h, int) else USUAL)
        self.set_open(st.get("filmstrip_open", True) is not False, keep=False)
        self._buttons()

    # --- its size
    def _height(self, h):
        self.list.setFixedHeight(max(LOWEST, min(HIGHEST, h)))
        self.list.scheduleDelayedItemsLayout()
        self._from = None
        self.timer.start()

    def _drag(self, up):
        if self.row.isHidden():
            return
        start = self._from if self._from is not None else self.list.height()
        self._height(start + up)
        self._from = start

    def _keep_height(self):
        if self._from is not None:
            self._from = None
            core.save_state({"filmstrip_height": self.list.height()})
            self._show_current()

    def toggle(self):
        self.set_open(self.row.isHidden())

    def set_open(self, on, keep=True):
        self.row.setVisible(on)
        self.head.setCursor(Qt.SizeVerCursor if on else Qt.ArrowCursor)
        self.hide_btn.setCursor(Qt.ArrowCursor)
        set_icon(self.hide_btn, "chev_down" if on else "chev_right", size=14)
        if keep:
            core.save_state({"filmstrip_open": on})
        if on:
            QtCore.QTimer.singleShot(0, self._show_current)
            self.timer.start()

    def _wheel(self, e):
        d = e.angleDelta().y() or e.angleDelta().x()
        sb = self.list.horizontalScrollBar()
        sb.setValue(sb.value() - d)
        e.accept()

    def resizeEvent(self, e):
        self.timer.start()
        super().resizeEvent(e)

    # --- which photos
    def show_photo(self, path):
        """Mark the open photo, among the photos of the Library or else of its folder, which is read (again) in the
        background."""
        before, self.path = self._index(), str(path)
        self.current = self.list.current = norm(path)
        self.token += 1                                # a folder still being read comes too late
        self.later.stop()
        got = self.library.film_rows(path) if self.library is not None else None
        folder = Path(path).parent
        if got is not None:
            self.folder = folder
            self._fill(*got)
        else:
            if folder != self.folder or self.current not in self.model.at:
                self._fill([], folder.name)
            self.folder = folder
            self._read(folder)
        now = self._index()
        if before >= 0 and now >= 0 and now != before:
            self.way = 1 if now > before else -1
        self._show_current()

    def library_changed(self):
        """The Library shows other photos, or in another order."""
        if self.path:
            self.later.start()

    def _again(self):
        if self.path is None:
            return
        got = self.library.film_rows(self.path) if self.library is not None else None
        if got is not None:
            self.token += 1
            self._fill(*got)

    def _read(self, folder):
        token, pairs = self.token, bool(core.load_state().get("library_pairs", True))

        def work():
            try:
                files = LB.list_media(folder)
                groups = LB.pair_up(files) if pairs else [(f, None) for f in files]
                out = [{"path": str(a), "key": norm(a), "twin": norm(b) if b else None, "tag": LB.tags().get(a), "rating": 0,
                        "edited": DS.exists(a) or bool(b and DS.exists(b))} for a, b in groups]
                self.bridge.message.emit("folder", (token, out))
                stars = {}
                for e, (a, b) in zip(out, groups):     # (slower: they may be inside the photo)
                    if token != self.token:
                        return
                    both = [a, b] if b else [a]
                    n = KW.rating(both, [LB.sidecar_text(f) for f in both])
                    if n:
                        stars[e["key"]] = n
                self.bridge.message.emit("stars", (token, stars))
            except Exception as e:
                core.alog(f"Develop: couldn't list {folder}: {e}", "warning")
        threading.Thread(target=work, daemon=True, name="filmstrip-folder").start()

    def entries(self):
        return self.model.rows

    def _index(self):
        return self.model.at.get(self.current, -1)

    def neighbour(self):
        """The photo that is probably opened next, or None."""
        i, rows = self._index(), self.model.rows
        for j in (i + self.way, i - self.way):
            if i >= 0 and 0 <= j < len(rows):
                return rows[j]["path"]
        return None

    def _fill(self, rows, title):
        self.title.setText(title)
        if rows != self.model.rows:
            if self.model.set_rows(rows):
                self._show_current()
            self.timer.start()
        self._buttons()

    def _show_current(self):
        i = self._index()
        if i >= 0:
            self.list.scrollTo(self.model.index(i), QtWidgets.QAbstractItemView.PositionAtCenter)
        self.list.viewport().update()
        self._buttons()

    def _buttons(self):
        i, n = self._index(), len(self.model.rows)
        self.prev_btn.setEnabled(i > 0)
        self.next_btn.setEnabled(i < n - 1)
        self.count.setText(f"{i + 1} of {n}" if i >= 0 else f"{n} photo{'s' if n != 1 else ''}" if n else "")

    def step(self, d):
        """The next or previous photo; the first, if the open one isn't among them."""
        i = self._index() + d
        if 0 <= i < len(self.model.rows):
            self.picked.emit(self.model.rows[i]["path"])

    def set_edited(self, path, on):
        i = self.model.at.get(norm(path), -1)
        if i >= 0 and self.model.rows[i]["edited"] != on:
            self.model.rows[i] = dict(self.model.rows[i], edited=on)
            self.model.dataChanged.emit(self.model.index(i), self.model.index(i))

    # --- thumbnails
    def _want_visible(self):
        if not self.isVisible() or self.row.isHidden() or not self.model.rows:
            return
        w, x = max(1, self.list.sizeHintForIndex(self.model.index(0)).width()), self.list.horizontalScrollBar().value()
        first, last = x // w - 2, (x + self.list.viewport().width()) // w + 4
        for i in range(min(last, len(self.model.rows) - 1), max(0, first) - 1, -1):      # (the last one asked for comes first)
            e = self.model.rows[i]
            ic = self.library.film_picture(e["path"]) if self.library is not None and e["path"] not in self.thumbs else None
            if ic is not None:
                self._keep(e["path"], ic)
            self.loader.want(e["path"], (e["twin"],))

    def showEvent(self, e):
        self.timer.start()
        if self.later.isActive():
            self.later.stop()
            self._again()
        super().showEvent(e)

    def close_strip(self):
        self.token += 1
        self.loader.close()

    def _keep(self, path, icon):
        self.thumbs.put(path, icon)
        self.list.viewport().update()

    def _thumb_ready(self, p, img):
        self._keep(p, QtGui.QIcon(QtGui.QPixmap.fromImage(img)))

    def _on_message(self, kind, payload):
        token, what = payload
        if token != self.token:
            return
        if kind == "folder":
            old = {e["key"]: e["rating"] for e in self.model.rows}          # shown until they are read again
            self._fill([dict(e, rating=old.get(e["key"], 0)) for e in what], self.folder.name)
        elif kind == "stars":
            self._fill([dict(e, rating=what.get(e["key"], 0)) for e in self.model.rows], self.folder.name)
