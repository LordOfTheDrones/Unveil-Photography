"""Parts of the Develop tab's window: the strip of tools at the right edge, the look
browser (a thumbnail of the photo in every look) and the filmstrip below the photo."""
from __future__ import annotations

import os
import queue
import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import core
from . import develop_store as DS
from . import library as LB
from . import review_util as RU
from .widgets import COLORS, Bridge, Section, ThumbCache, icon, np_to_qimage, tool_button

Qt = QtCore.Qt

NAME, THUMB = Qt.UserRole, Qt.UserRole + 1


class ToolStrip(QtWidgets.QWidget):
    """One button per tool; picking one shows its panel."""

    picked = QtCore.Signal(str)

    def __init__(self, tools):
        """tools: [(key, name, shortcut, tooltip)]"""
        super().__init__()
        self.setObjectName("strip")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedWidth(72)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 8, 4, 8)
        lay.setSpacing(2)
        self.group = QtWidgets.QButtonGroup(self)
        self.btns = {}
        for key, name, short, tip in tools:
            b = QtWidgets.QToolButton()
            b.setObjectName("tool")
            b.setCheckable(True)
            b.setText(name)
            b.setIcon(icon(key, on=COLORS["gold"]))
            b.setIconSize(QtCore.QSize(20, 20))
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.setMinimumHeight(56)
            b.setToolTip(f"{tip} ({short})")
            b.setAccessibleName(name)
            b.clicked.connect(lambda _=False, k=key: self.picked.emit(k))
            self.group.addButton(b)
            self.btns[key] = b
            lay.addWidget(b)
        lay.addStretch(1)

    def set_current(self, key):
        self.btns[key].setChecked(True)


# ------------------------------------------------------------------ looks
class _LookDelegate(QtWidgets.QStyledItemDelegate):
    GAP, TEXT = 10, 34

    def paint(self, p, opt, index):
        grid = self.parent()
        r = QtCore.QRectF(opt.rect)
        left = index.row() % 2 == 0
        r = r.adjusted(2 if left else self.GAP / 2, 2, -self.GAP / 2 if left else -2, -6)
        pic = QtCore.QRectF(r.left(), r.top(), r.width(), r.height() - self.TEXT)
        name = index.data(NAME)
        p.save()
        p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform, True)
        path = QtGui.QPainterPath()
        path.addRoundedRect(pic, 4, 4)
        p.fillPath(path, QtGui.QColor(COLORS["field"]))
        pm = index.data(THUMB)
        if pm is not None and not pm.isNull():
            s = max(pic.width() / pm.width(), pic.height() / pm.height())
            w, h = pic.width() / s, pic.height() / s
            p.setClipPath(path)
            p.drawPixmap(pic, pm, QtCore.QRectF((pm.width() - w) / 2, (pm.height() - h) / 2, w, h))
            p.setClipping(False)
        on = name == grid.current_look
        focus = bool(opt.state & QtWidgets.QStyle.State_HasFocus)
        if on or focus or opt.state & QtWidgets.QStyle.State_MouseOver:
            col = COLORS["accent"] if on else COLORS["gold"] if focus else COLORS["line"]
            p.setPen(QtGui.QPen(QtGui.QColor(col), 3 if on else 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(pic, 4, 4)
        p.setPen(QtGui.QColor(COLORS["gold"] if on else COLORS["fg"]))
        opt_text = QtGui.QTextOption(Qt.AlignLeft | Qt.AlignTop)
        opt_text.setWrapMode(QtGui.QTextOption.WordWrap)
        box = QtCore.QRectF(r.left(), pic.bottom() + 4, r.width(), self.TEXT)
        p.drawText(box, self._two_lines(index.data(Qt.DisplayRole), p.fontMetrics(), box.width()), opt_text)
        p.restore()

    @staticmethod
    def _two_lines(text, fm, width):
        """The text cut with ... where a second line would be full."""
        first, rest = "", text.split(" ")
        while rest and fm.horizontalAdvance((first + " " + rest[0]).strip()) <= width:
            first = (first + " " + rest.pop(0)).strip()
        if not rest or not first:
            return fm.elidedText(text, Qt.ElideRight, int(width))
        return first + "\n" + fm.elidedText(" ".join(rest), Qt.ElideRight, int(width))

    def sizeHint(self, opt, index):
        return self.parent().gridSize()


class LookGrid(QtWidgets.QListWidget):
    """Thumbnails of looks, two in a row, as tall as it needs to be."""

    picked = QtCore.Signal(str)
    hovered = QtCore.Signal(str)               # "" when the mouse leaves

    def __init__(self):
        super().__init__()
        self.current_look = ""
        self.setViewMode(QtWidgets.QListView.IconMode)
        self.setMovement(QtWidgets.QListView.Static)
        self.setResizeMode(QtWidgets.QListView.Adjust)
        self.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setStyleSheet("QListWidget { background: transparent; border: none; padding: 0; }")
        self.setItemDelegate(_LookDelegate(self))
        self.itemClicked.connect(lambda it: self.picked.emit(it.data(NAME)))
        self.itemEntered.connect(lambda it: self.hovered.emit(it.data(NAME)))
        self.setAccessibleName("Looks")

    def fill(self, looks, thumbs):
        self.clear()
        for lk in looks:
            it = QtWidgets.QListWidgetItem(lk["label"])
            it.setData(NAME, lk["name"])
            it.setData(THUMB, thumbs.get(lk["name"]))
            it.setToolTip(lk["label"] + (f"\n\n{lk['about']}" if lk.get("about") else ""))
            self.addItem(it)
        self._fit()

    def _fit(self):
        w = max(80, (self.viewport().width() - 2) // 2)       # (exactly half would wrap to one a row)
        h = int(w * 0.62) + _LookDelegate.TEXT + 8
        self.setGridSize(QtCore.QSize(w, h))
        self.setFixedHeight(h * ((self.count() + 1) // 2) + 2)

    def resizeEvent(self, e):
        if e.size().width() != e.oldSize().width():
            self._fit()
        super().resizeEvent(e)

    def wheelEvent(self, e):
        e.ignore()                                # the panel scrolls

    def leaveEvent(self, e):
        self.hovered.emit("")
        super().leaveEvent(e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self.currentItem():
            self.picked.emit(self.currentItem().data(NAME))
        elif e.key() in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End):
            super().keyPressEvent(e)
        else:
            e.ignore()                            # letters are the tab's shortcuts


class LookBrowser(QtWidgets.QWidget):
    """Every look as a thumbnail of the open photo: your own, the ones made for the
    photo's filter, and the rest; with a search."""

    picked = QtCore.Signal(str)
    hovered = QtCore.Signal(str)
    GROUPS = (("mine", "My looks"), ("filter", "Made for this filter"), ("more", "More looks"))

    def __init__(self):
        super().__init__()
        self.looks, self.thumbs, self.current = [], {}, ""
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search looks")
        self.search.setAccessibleName("Search looks")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._refill)
        lay.addWidget(self.search)
        self.none_lbl = QtWidgets.QLabel("No look matches that.")
        self.none_lbl.setProperty("hint", True)
        self.none_lbl.setContentsMargins(0, 12, 0, 0)
        self.none_lbl.hide()
        lay.addWidget(self.none_lbl)
        self.sections, self.grids = {}, {}
        for key, name in self.GROUPS:
            s = Section(name, key=f"develop:looks {key}")
            g = LookGrid()
            g.picked.connect(self.picked)
            g.hovered.connect(self.hovered)
            s.row(g)
            lay.addWidget(s)
            self.sections[key], self.grids[key] = s, g

    def set_looks(self, looks, thumbs=None):
        """looks: [{"name", "label", "about", "group"}] in the order to show."""
        self.looks = looks
        if thumbs is not None:
            self.thumbs = thumbs
        self._refill()

    def _refill(self, *_):
        words = self.search.text().lower().split()
        found = 0
        for key, _name in self.GROUPS:
            items = [k for k in self.looks if k["group"] == key
                     and all(w in (k["label"] + " " + (k.get("about") or "")).lower() for w in words)]
            found += len(items)
            sec = self.sections[key]
            if key == "more":
                sec.title = "More looks" if any(k["group"] == "filter" for k in self.looks) else "Looks"
            sec._apply()
            self.grids[key].fill(items, self.thumbs)
            sec.setVisible(bool(items))
            if words and items:
                sec.body.setVisible(True)              # a match is never hidden in a closed group
        self.none_lbl.setVisible(bool(words) and not found)

    def set_current(self, name):
        self.current = name
        for g in self.grids.values():
            g.current_look = name
            g.viewport().update()

    def set_thumb(self, name, qimg):
        pm = QtGui.QPixmap.fromImage(qimg)
        self.thumbs[name] = pm
        for g in self.grids.values():
            for i in range(g.count()):
                if g.item(i).data(NAME) == name:
                    g.item(i).setData(THUMB, pm)

    def clear_thumbs(self):
        self.thumbs = {}


# ------------------------------------------------------------------ filmstrip
class _FilmDelegate(QtWidgets.QStyledItemDelegate):
    def paint(self, p, opt, index):
        strip = self.parent()
        r = QtCore.QRectF(opt.rect).adjusted(4, 3, -4, -3)
        entry = index.data(NAME)
        p.save()
        p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform, True)
        path = QtGui.QPainterPath()
        path.addRoundedRect(r, 3, 3)
        p.fillPath(path, QtGui.QColor(COLORS["field"]))
        ic = index.data(Qt.DecorationRole)
        pm = ic.pixmap(RU.TW, RU.TH) if ic else None
        if pm is not None and not pm.isNull():
            dw, dh = pm.width() / pm.devicePixelRatio(), pm.height() / pm.devicePixelRatio()
            s = max(r.width() / dw, r.height() / dh)
            w, h = r.width() / s * pm.devicePixelRatio(), r.height() / s * pm.devicePixelRatio()
            p.setClipPath(path)
            p.drawPixmap(r, pm, QtCore.QRectF((pm.width() - w) / 2, (pm.height() - h) / 2, w, h))
            p.setClipping(False)
        now = strip.current is not None and entry["key"] == strip.current
        if now or opt.state & QtWidgets.QStyle.State_MouseOver:
            p.setPen(QtGui.QPen(QtGui.QColor(COLORS["accent"] if now else COLORS["line"]), 3 if now else 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r, 3, 3)
        if entry["edited"]:
            p.setPen(QtGui.QPen(QtGui.QColor(COLORS["bg"]), 2))
            p.setBrush(QtGui.QColor(COLORS["accent"]))
            p.drawEllipse(r.bottomRight() + QtCore.QPointF(-9, -9), 5, 5)
        p.restore()

    def sizeHint(self, opt, index):
        return QtCore.QSize(104, 70)


def _norm(p):
    return os.path.normcase(os.path.abspath(str(p)))


class Filmstrip(QtWidgets.QWidget):
    """The photos in the open photo's folder. Reads the folder and the thumbnails in the
    background; a gold dot marks photos with a remembered edit."""

    picked = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("strip")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.current = None
        self.folder = None
        self.token = 0
        self.thumbs = ThumbCache(400)
        self.items = {}
        self.wanted = set()
        self.q = queue.LifoQueue()
        self.worker = None
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(4, 6, 4, 6)
        lay.setSpacing(2)
        self.prev_btn = tool_button("prev", "Previous photo (Left arrow)", lambda: self.step(-1))
        self.next_btn = tool_button("next", "Next photo (Right arrow)", lambda: self.step(1))
        self.list = QtWidgets.QListWidget()
        self.list.setViewMode(QtWidgets.QListView.IconMode)
        self.list.setFlow(QtWidgets.QListView.LeftToRight)
        self.list.setWrapping(False)
        self.list.setMovement(QtWidgets.QListView.Static)
        self.list.setUniformItemSizes(True)
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.list.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.list.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setFixedHeight(84)
        self.list.setFocusPolicy(Qt.NoFocus)           # the arrow keys belong to the whole tab
        self.list.setMouseTracking(True)
        self.list.setStyleSheet("QListWidget { background: transparent; border: none; padding: 0; }")
        self.list.setItemDelegate(_FilmDelegate(self.list))
        self.list.current = None
        self.list.itemClicked.connect(lambda it: self.picked.emit(it.data(NAME)["path"]))
        self.list.wheelEvent = self._wheel
        self.list.setAccessibleName("Photos in this folder")
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._want_visible)
        self.list.horizontalScrollBar().valueChanged.connect(lambda _: self.timer.start())
        lay.addWidget(self.prev_btn)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.next_btn)
        self._buttons()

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
        """Mark the open photo; its folder is read (again) in the background."""
        self._mark(path)
        folder = Path(path).parent
        if folder != self.folder:
            self.folder = folder
            self._fill([])
        self.token += 1
        token, pairs = self.token, bool(core.load_state().get("library_pairs", True))

        def work():
            try:
                files = LB.list_media(folder)
                groups = LB.pair_up(files) if pairs else [(f, None) for f in files]
                out = [{"path": str(a), "key": _norm(a), "twin": _norm(b) if b else None,
                        "edited": DS.exists(a) or bool(b and DS.exists(b))} for a, b in groups]
                self.bridge.message.emit("folder", (token, out))
            except Exception as e:
                core.alog(f"Develop: couldn't list {folder}: {e}", "warning")
        threading.Thread(target=work, daemon=True, name="filmstrip-folder").start()

    def _mark(self, path):
        k = _norm(path)
        for e in self.entries():
            if k == e["twin"]:
                k = e["key"]
        self.current = self.list.current = k
        self._show_current()

    def entries(self):
        return [self.list.item(i).data(NAME) for i in range(self.list.count())]

    def _index(self):
        return next((i for i, e in enumerate(self.entries()) if e["key"] == self.current), -1)

    def _fill(self, entries):
        self.list.clear()
        self.items = {}
        for e in entries:
            it = QtWidgets.QListWidgetItem()
            it.setData(NAME, e)
            it.setToolTip(Path(e["path"]).name + ("\nEdited" if e["edited"] else ""))
            it.setData(Qt.AccessibleTextRole, Path(e["path"]).name + (", edited" if e["edited"] else ""))
            ic = self.thumbs.get(e["path"])
            if ic is not None:
                it.setIcon(ic)
            self.list.addItem(it)
            self.items[e["path"]] = it
        self._mark(self.current or "")
        self.timer.start()

    def _show_current(self):
        i = self._index()
        if i >= 0:
            self.list.scrollToItem(self.list.item(i), QtWidgets.QAbstractItemView.PositionAtCenter)
        self.list.viewport().update()
        self._buttons()

    def _buttons(self):
        i, n = self._index(), self.list.count()
        self.prev_btn.setEnabled(i > 0)
        self.next_btn.setEnabled(0 <= i < n - 1)

    def step(self, d):
        i = self._index()
        if i >= 0 and 0 <= i + d < self.list.count():
            self.picked.emit(self.list.item(i + d).data(NAME)["path"])

    def set_edited(self, path, on):
        k = _norm(path)
        for i in range(self.list.count()):
            it = self.list.item(i)
            e = it.data(NAME)
            if k in (e["key"], e["twin"]) and e["edited"] != on:
                it.setData(NAME, dict(e, edited=on))
                it.setToolTip(Path(e["path"]).name + ("\nEdited" if on else ""))

    # --- thumbnails
    def _want_visible(self):
        if not self.isVisible():
            return
        vis = self.list.viewport().rect().adjusted(-200, 0, 400, 0)
        for i in range(self.list.count()):
            it = self.list.item(i)
            p = it.data(NAME)["path"]
            if p in self.wanted or p in self.thumbs or not vis.intersects(self.list.visualItemRect(it)):
                continue
            self.wanted.add(p)
            self.q.put(p)
        if self.wanted and self.worker is None:
            self.worker = threading.Thread(target=self._work, daemon=True, name="filmstrip-thumbs")
            self.worker.start()

    def showEvent(self, e):
        self.timer.start()
        super().showEvent(e)

    def _work(self):
        d = core.data_dir() / "thumbs"
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            d = None
        while True:
            p = self.q.get()
            if p is None:
                return
            try:
                self.bridge.message.emit("thumb", (p, np_to_qimage(RU.thumbnail(p, d))))
            except Exception as e:
                core.alog(f"Develop: thumbnail failed for {p}: {e}", "warning")

    def close_strip(self):
        self.q.put(None)

    def _on_message(self, kind, payload):
        if kind == "folder":
            token, entries = payload
            if token == self.token and entries != self.entries():
                self._fill(entries)
            else:
                self._buttons()
        elif kind == "thumb":
            p, img = payload
            self.wanted.discard(p)
            ic = QtGui.QIcon(QtGui.QPixmap.fromImage(img))
            for gone in self.thumbs.put(p, ic):
                if gone in self.items:
                    self.items[gone].setIcon(QtGui.QIcon())
            if p in self.items:
                self.items[p].setIcon(ic)
