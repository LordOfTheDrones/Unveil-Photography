"""The Library's list of albums, under the folders: open one, drop photos on one, and make,
rename or delete them."""
from __future__ import annotations

import json

from PySide6 import QtCore, QtGui, QtWidgets

from . import albums as AL
from . import smart_albums as SA
from .widgets import COLORS, button, flat, hbox, hint, icon, set_style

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
        it = self.itemAt(e.position().toPoint()) if e.mimeData().hasFormat(PHOTOS) else None
        return None if it is not None and SA.store().has(it.data(0, ID)) else it      # (a smart album fills itself)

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
    createSmart = QtCore.Signal()
    change = QtCore.Signal(str)                   # a smart album's name and where it looks
    saveChanges = QtCore.Signal()                 # the filters of the smart album that is open
    useFilters = QtCore.Signal(str)               # a smart album's filters for the folder that is open

    def __init__(self):
        super().__init__()
        self.setObjectName("albumList")
        self.setAttribute(Qt.WA_StyledBackground, True)
        set_style(self, "#albumList { background: {panel}; }")
        self.missing = {}                         # album -> photos not found when it was last opened
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(0)
        self.changed = False                      # the open smart album isn't shown with its own filters
        self.place = False                        # a folder or an ordinary album is open
        self.new_btn = flat(button("New...", self.create.emit, "Make an empty album"))
        self.smart_btn = flat(button("New smart...", self.createSmart.emit, "Make an album that fills itself: it always shows the photos "
                                     "that fit the filters, the search and the Show list as they are now"))
        name = QtWidgets.QLabel("Albums")
        name.setStyleSheet("font-weight: 600;")
        head = hbox(name, None, self.new_btn, self.smart_btn, spacing=0)
        head.setContentsMargins(12, 0, 6, 0)
        lay.addWidget(head)
        self.note = hint("Select photos, then click 'Add to album...' or drag them onto an album here. "
                         "The photos stay in their folders. A smart album fills itself from the filters you choose.")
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

    def fill(self, current=None, together=True, counts=None):
        """The albums there are now, with how many photos each has. counts: {smart album: how many it had when last opened}."""
        store = AL.store()
        self.tree.clear()
        for id_, name in store.all():
            n = store.count(id_, together)
            it = QtWidgets.QTreeWidgetItem([name, str(n)])
            it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            it.setData(0, ID, id_)
            it.setIcon(0, icon("album", 16))
            it.setToolTip(0, f"{name}: {n} photo{'s' if n != 1 else ''}. Right-click to rename or delete it.")
            self.tree.addTopLevelItem(it)
        for id_, name in SA.store().all():
            n = (counts or {}).get(id_)
            it = QtWidgets.QTreeWidgetItem([name, "" if n is None else str(n)])
            it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            it.setData(0, ID, id_)
            it.setIcon(0, icon("smart", 16, on="accent"))
            it.setToolTip(0, f"{name}, a smart album: it fills itself." + ("" if n is None else
                          f" {n} photo{'s' if n != 1 else ''} when it was last opened.") + " Right-click to change or delete it.")
            self.tree.addTopLevelItem(it)
        self.note.setVisible(not self.tree.topLevelItemCount())
        self.select(current)

    def item_for(self, id_):
        return next((it for it in map(self.tree.topLevelItem, range(self.tree.topLevelItemCount()))
                     if it.data(0, ID) == id_), None)

    def set_count(self, id_, n):
        it = self.item_for(id_)
        if it is not None:
            it.setText(1, str(n))

    def select(self, id_):
        self.tree.setCurrentItem(self.item_for(id_) if id_ else None)

    def _menu(self, pos):
        it = self.tree.itemAt(pos)
        menu = QtWidgets.QMenu(self)
        if it is None:
            menu.addAction("New album...", self.create.emit)
            menu.addAction("New smart album...", self.createSmart.emit)
        elif SA.store().has(it.data(0, ID)):
            id_ = it.data(0, ID)
            menu.addAction("Open", lambda: self.opened.emit(id_))
            menu.addAction("Name and folder...", lambda: self.change.emit(id_))
            if it is self.tree.currentItem() and self.changed:
                menu.addAction("Save the filters as they are now", self.saveChanges.emit)
            elif self.place:
                menu.addAction("Use its filters on the open photos", lambda: self.useFilters.emit(id_))
            menu.addSeparator()
            menu.addAction("Delete album...", lambda: self.delete.emit(id_))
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
