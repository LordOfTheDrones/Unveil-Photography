"""The Library's list of albums, under the folders: open one, drop photos on one, and make,
rename or delete them."""
from __future__ import annotations

import json

from PySide6 import QtCore, QtGui, QtWidgets

from . import albums as AL
from .widgets import COLORS, button, flat, hbox, hint

Qt = QtCore.Qt
ID = Qt.UserRole + 1
PHOTOS = "application/x-unveil-photos"       # not file links: other programs and tabs must not take the photos


def drag_photos(source, files, n):
    """Let photos be dragged from `source` onto an album."""
    data = QtCore.QMimeData()
    data.setData(PHOTOS, json.dumps([str(f) for f in files]).encode("utf-8"))
    text = f"{n} photo{'s' if n != 1 else ''}"
    fm, scale = source.fontMetrics(), source.devicePixelRatioF()
    size = QtCore.QSize(fm.horizontalAdvance(text) + 24, fm.height() + 12)
    pm = QtGui.QPixmap(size * scale)
    pm.setDevicePixelRatio(scale)
    pm.fill(Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setFont(source.font())
    p.setPen(QtGui.QColor(COLORS["accent"]))
    p.setBrush(QtGui.QColor(COLORS["panel"]))
    p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, size.width() - 1, size.height() - 1), 6, 6)
    p.setPen(QtGui.QColor(COLORS["fg"]))
    p.drawText(QtCore.QRect(QtCore.QPoint(0, 0), size), Qt.AlignCenter, text)
    p.end()
    drag = QtGui.QDrag(source)
    drag.setMimeData(data)
    drag.setPixmap(pm)
    drag.setHotSpot(QtCore.QPoint(-12, -8))
    drag.exec(Qt.CopyAction)


class _Tree(QtWidgets.QTreeWidget):
    dropped = QtCore.Signal(str, list)
    deleteKey = QtCore.Signal(str)

    def event(self, e):
        if e.type() == QtCore.QEvent.ShortcutOverride and e.key() == Qt.Key_Delete:
            e.accept()                            # the album, not the photos selected in the grid
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        it = self.currentItem()
        if it is not None and e.key() == Qt.Key_Delete:
            self.deleteKey.emit(it.data(0, ID))
        elif it is not None and e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.itemClicked.emit(it, 0)
        else:
            super().keyPressEvent(e)

    def _target(self, e):
        return self.itemAt(e.position().toPoint()) if e.mimeData().hasFormat(PHOTOS) else None

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(PHOTOS):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        it = self._target(e)
        self._mark(it)
        if it is None:
            e.ignore()
        else:
            e.acceptProposedAction()

    def dragLeaveEvent(self, _e):
        self._mark(None)

    def dropEvent(self, e):
        it = self._target(e)
        self._mark(None)
        if it is None:
            return
        e.acceptProposedAction()
        try:
            files = json.loads(bytes(e.mimeData().data(PHOTOS)).decode("utf-8"))
        except ValueError:
            return
        self.dropped.emit(it.data(0, ID), files)

    def _mark(self, target):
        """Show which album the photos would go to."""
        for i in range(self.topLevelItemCount()):
            it = self.topLevelItem(i)
            for col in (0, 1):
                it.setBackground(col, QtGui.QColor(COLORS["pressed"]) if it is target else QtGui.QBrush())


class AlbumList(QtWidgets.QWidget):
    opened = QtCore.Signal(str)
    dropped = QtCore.Signal(str, list)            # album, files
    create = QtCore.Signal()
    rename = QtCore.Signal(str)
    delete = QtCore.Signal(str)
    removeMissing = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("albumList")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"#albumList {{ background: {COLORS['panel']}; }}")
        self.missing = {}                         # album -> photos not found when it was last opened
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(0)
        self.new_btn = flat(button("New album...", self.create.emit, "Make an empty album"))
        name = QtWidgets.QLabel("Albums")
        name.setStyleSheet("font-weight: 600;")
        head = hbox(name, None, self.new_btn)
        head.setContentsMargins(12, 0, 6, 0)
        lay.addWidget(head)
        self.note = hint("Select photos, then click 'Add to album...' or drag them onto an album here. "
                         "The photos stay in their folders.")
        self.note.setContentsMargins(12, 6, 8, 6)
        lay.addWidget(self.note)
        self.tree = _Tree()
        self.tree.setObjectName("folders")        # (looks like the folders above it)
        self.tree.setAccessibleName("Albums")
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(2)               # name, how many photos
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setMinimumSectionSize(20)
        self.tree.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.tree.setAllColumnsShowFocus(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setAcceptDrops(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.itemClicked.connect(lambda it, _c: self.opened.emit(it.data(0, ID)))
        self.tree.dropped.connect(self.dropped)
        self.tree.deleteKey.connect(self.delete)
        lay.addWidget(self.tree, 1)

    def fill(self, current=None, together=True):
        """The albums there are now, with how many photos each has."""
        store = AL.store()
        self.tree.clear()
        for id_, name in store.all():
            n = store.count(id_, together)
            it = QtWidgets.QTreeWidgetItem([name, str(n)])
            it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            it.setData(0, ID, id_)
            it.setToolTip(0, f"{name}: {n} photo{'s' if n != 1 else ''}. Right-click to rename or delete it.")
            self.tree.addTopLevelItem(it)
        self.note.setVisible(not self.tree.topLevelItemCount())
        self.select(current)

    def item_for(self, id_):
        return next((it for it in map(self.tree.topLevelItem, range(self.tree.topLevelItemCount()))
                     if it.data(0, ID) == id_), None)

    def select(self, id_):
        self.tree.setCurrentItem(self.item_for(id_) if id_ else None)

    def _menu(self, pos):
        it = self.tree.itemAt(pos)
        menu = QtWidgets.QMenu(self)
        if it is None:
            menu.addAction("New album...", self.create.emit)
        else:
            id_ = it.data(0, ID)
            menu.addAction("Open", lambda: self.opened.emit(id_))
            menu.addAction("Rename...", lambda: self.rename.emit(id_))
            n = self.missing.get(id_, 0)
            if n:
                menu.addAction(f"Remove {n} photo{'s' if n != 1 else ''} that can't be found...",
                               lambda: self.removeMissing.emit(id_))
            menu.addSeparator()
            menu.addAction("Delete album...", lambda: self.delete.emit(id_))
        self.menu = menu                          # kept for the self-test
        menu.popup(self.tree.viewport().mapToGlobal(pos))
