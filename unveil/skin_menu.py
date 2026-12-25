"""The Skin list at the top right of the window: Unveil's colours, and what is behind the photo."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from . import skins as SK
from .widgets import COLORS, change_skin, photo_hub, set_tip

Qt = QtCore.Qt


def swatch(colour, inner=None, on=False):
    """A small round of a colour, with a smaller one of another in it; on: the one in use."""
    ic = QtGui.QIcon()
    for scale in (1, 2, 3):
        pm = QtGui.QPixmap(20 * scale, 20 * scale)
        pm.fill(Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.scale(scale, scale)
        p.setPen(QtGui.QPen(QtGui.QColor(COLORS["gold" if on else "line"]), 2 if on else 1))
        p.setBrush(QtGui.QColor(colour))
        p.drawEllipse(QtCore.QRectF(2, 2, 16, 16))
        if inner:
            p.setPen(Qt.NoPen)
            p.setBrush(QtGui.QColor(inner))
            p.drawEllipse(QtCore.QRectF(7, 7, 6, 6))
        p.end()
        pm.setDevicePixelRatio(scale)
        ic.addPixmap(pm)
    return ic


class SkinButton(QtWidgets.QPushButton):
    def __init__(self):
        super().__init__("Skin")
        self.setObjectName("skin")
        self.setFocusPolicy(Qt.TabFocus)                 # a click leaves the keys with the photo
        set_tip(self, "The colours of Unveil, and what is behind the photo. Your photos don't change.")
        menu = QtWidgets.QMenu(self)
        menu.setToolTipsVisible(True)
        self.skins, self.behind = {}, {}
        for text, names, box, pick in (
                ("Skin", SK.SKINS, self.skins, lambda k: change_skin(skin=k)),
                ("Behind the photo", SK.BEHIND, self.behind, lambda k: change_skin(behind=k))):
            if menu.actions():
                menu.addSeparator()
            menu.addAction(text).setEnabled(False)
            for key, about in names.items():
                a = menu.addAction(about[0])
                if box is self.skins:
                    a.setToolTip(about[1])
                a.triggered.connect(lambda _=False, k=key, pick=pick: pick(k))
                box[key] = a
        self.setMenu(menu)
        photo_hub().skinChanged.connect(self._show)
        self._show()

    def _show(self):
        skin, behind = SK.chosen()
        bold = QtGui.QFont(self.menu().font())
        bold.setBold(True)
        for box, now in ((self.skins, skin), (self.behind, behind)):
            for key, a in box.items():
                a.setFont(bold if key == now else self.menu().font())
                if box is self.skins:
                    c = SK.colours(key)
                    a.setIcon(swatch(c["panel"], c["accent"], key == now))
                else:
                    a.setIcon(swatch(SK.colours(skin, key)["photo"], on=key == now))
        self.setAccessibleName(f"Skin: {SK.SKINS[skin][0]}")
