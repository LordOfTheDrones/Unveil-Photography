"""Folder tree for the Library: several top-level folders, sub-folders read when opened."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6 import QtCore, QtWidgets

Qt = QtCore.Qt
PATH = Qt.UserRole + 1
LOADED = Qt.UserRole + 2


def _norm(p):
    return os.path.normcase(os.path.abspath(str(p)))


def _subdirs(path):
    try:
        with os.scandir(path) as it:
            out = [e.path for e in it if not e.name.startswith((".", "$")) and _isdir(e)]
    except OSError:
        return []
    return sorted(out, key=lambda p: os.path.basename(p).lower())


def _isdir(entry):
    try:
        return entry.is_dir()
    except OSError:
        return False


class FolderTree(QtWidgets.QTreeWidget):
    folderClicked = QtCore.Signal(str)
    removeRoot = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setColumnCount(1)
        self.setUniformRowHeights(True)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.roots = []
        self.itemExpanded.connect(self._fill)
        self.itemClicked.connect(lambda it, _c: self.folderClicked.emit(it.data(0, PATH)))
        self.customContextMenuRequested.connect(self._menu)
        self._icon = self.style().standardIcon(QtWidgets.QStyle.SP_DirIcon)

    # ------------------------------------------------------------ building
    def _item(self, path, parent=None, top=False):
        it = QtWidgets.QTreeWidgetItem([os.path.basename(path.rstrip("\\/")) or path])
        it.setData(0, PATH, str(path))
        it.setData(0, LOADED, False)
        it.setIcon(0, self._icon)
        it.setToolTip(0, str(path))
        if top:
            f = it.font(0)
            f.setBold(True)
            it.setFont(0, f)
        it.setChildIndicatorPolicy(QtWidgets.QTreeWidgetItem.ShowIndicator)
        if parent is None:
            self.addTopLevelItem(it)
        else:
            parent.addChild(it)
        return it

    def _fill(self, it):
        if it.data(0, LOADED):
            return
        it.setData(0, LOADED, True)
        subs = _subdirs(it.data(0, PATH))
        for p in subs:
            self._item(p, it)
        if not subs:
            it.setChildIndicatorPolicy(QtWidgets.QTreeWidgetItem.DontShowIndicator)

    def set_roots(self, roots):
        self.roots = [str(r) for r in roots]
        self.clear()
        for r in self.roots:
            self._item(r, top=True)

    def refresh(self, select=None):
        """Read everything again from disk, keeping open folders open and the selection."""
        keep = self.expanded_paths()
        cur = select or self.current_path()
        self.set_roots(self.roots)
        for p in keep:
            if Path(p).is_dir():
                self.reveal(p, expand=True, select=False)
        if cur and Path(cur).is_dir():
            self.reveal(cur)

    # ------------------------------------------------------------ finding
    def root_of(self, path):
        n = _norm(path)
        best = None
        for r in self.roots:
            rn = _norm(r)
            if n == rn or n.startswith(rn.rstrip("\\/") + os.sep):
                if best is None or len(rn) > len(_norm(best)):
                    best = r
        return best

    def item_for(self, path, load=True):
        """The item showing `path` (opening the folders above it), or None if it isn't in the library."""
        root = self.root_of(path)
        if root is None:
            return None
        it = next((self.topLevelItem(i) for i in range(self.topLevelItemCount())
                   if _norm(self.topLevelItem(i).data(0, PATH)) == _norm(root)), None)
        target = _norm(path)
        while it is not None and _norm(it.data(0, PATH)) != target:
            if not load and not it.data(0, LOADED):
                return None
            self._fill(it)
            nxt = None
            for i in range(it.childCount()):
                c = it.child(i)
                cn = _norm(c.data(0, PATH))
                if target == cn or target.startswith(cn.rstrip("\\/") + os.sep):
                    nxt = c
                    break
            it = nxt
        return it

    def reveal(self, path, expand=False, select=True):
        it = self.item_for(path)
        if it is None:
            return False
        p = it.parent()
        while p is not None:
            p.setExpanded(True)
            p = p.parent()
        if expand:
            it.setExpanded(True)
        if select:
            self.setCurrentItem(it)
            self.scrollToItem(it)
        return True

    def current_path(self):
        it = self.currentItem()
        return it.data(0, PATH) if it is not None else None

    def is_expanded(self, path):
        it = self.item_for(path, load=False)
        return bool(it and it.isExpanded())

    def expanded_paths(self):
        out, todo = [], [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        while todo:
            it = todo.pop()
            if it.isExpanded():
                out.append(it.data(0, PATH))
                todo += [it.child(i) for i in range(it.childCount())]
        return out

    def _menu(self, pos):
        it = self.itemAt(pos)
        if it is None or it.parent() is not None:
            return
        m = QtWidgets.QMenu(self)
        m.addAction("Remove from the library (the folder isn't touched)",
                    lambda p=it.data(0, PATH): self.removeRoot.emit(p))
        self._menu_ref = m
        m.popup(self.viewport().mapToGlobal(pos))
