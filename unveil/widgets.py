"""Widgets shared by Unveil's tabs: dark theme, collapsible sections, labelled
sliders, a zoomable photo canvas and small helpers."""
from __future__ import annotations

import functools
import math
import os
import queue
import re
import threading
import time
from pathlib import Path

import numpy as np
import shiboken6
from PySide6 import QtCore, QtGui, QtWidgets

from . import core
from . import shortcuts as SC
from . import skins as SK

Qt = QtCore.Qt

COLORS = SK.colours(SK.DEFAULT)              # the skin in use: changed in place by apply_theme
ICON_DIR = Path(__file__).resolve().parent / "icons"

# line icons in a 24 x 24 box, drawn for Unveil
ICONS = {
    "look": "M3 4h8v7H3zM13 4h8v7h-8zM3 13h8v7H3zM13 13h8v7h-8z",
    "adjust": "M4 7h9M17 7h3M15 5v4M4 12h3M11 12h9M9 10v4M4 17h7M15 17h5M13 15v4",
    "crop": "M7 2v15h15M2 7h15v15",
    "retouch": "M12 3v4M12 17v4M3 12h4M17 12h4M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6",
    "masks": "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 3v18M12 8h8M12 12h9M12 16h8",
    "history": "M4 13a8 8 0 1 0 2.4-6.6L3 9M3 4v5h5M12 8v5l3.5 2",
    "export": "M12 15V3M7 8l5-5 5 5M4 14v6h16v-6",
    "undo": "M8 5 3 10l5 5M3 10h11a5 5 0 0 1 0 10h-3",
    "redo": "m16 5 5 5-5 5M21 10H10a5 5 0 0 0 0 10h3",
    "prev": "m15 5-7 7 7 7", "next": "m9 5 7 7-7 7",
    "close": "M6 6l12 12M18 6 6 18",
    "sort_up": "M12 20V4M6 10l6-6 6 6", "sort_down": "M12 4v16M6 14l6 6 6-6",
    "panel_left": "M3 5h18v14H3zM9 5v14", "panel_right": "M3 5h18v14H3zM15 5v14",
    "warn": "M12 4 2.5 20h19zM12 10v5M12 17.6v.2",
    "small": "M8 8h8v8H8z", "large": "M4 4h16v16H4z", "few": "M3 5h5v14H3zM9.5 5h5v14h-5zM16 5h5v14h-5z",
    "album": "M6 7h15v13H6zM3 17V4h15", "smart": "M4 5h16l-6.5 7.5V19l-3-2v-4.5z",
    "chev_right": "m9 5 7 7-7 7", "chev_down": "m5 9 7 7 7-7",
}


def icon(name, size=20, width=1.8, on="soft", usual="soft"):
    """One of ICONS as a QIcon, sharp on high-resolution screens. usual: the name of its colour, on: that
    while the button is checked. Use set_icon for a button, so that it follows the skin."""
    return _icon(name, size, width, COLORS[usual], COLORS[on], COLORS["off"])


@functools.lru_cache(maxsize=None)
def _icon(name, size, width, usual, checked, disabled):
    from PySide6 import QtSvg

    def pix(col, scale):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{col}" '
               f'stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"><path d="{ICONS[name]}"/></svg>')
        pm = QtGui.QPixmap(size * scale, size * scale)
        pm.fill(Qt.transparent)
        p = QtGui.QPainter(pm)
        QtSvg.QSvgRenderer(svg.encode()).render(p)
        p.end()
        pm.setDevicePixelRatio(scale)
        return pm
    ic = QtGui.QIcon()
    for scale in (1, 2, 3):
        ic.addPixmap(pix(usual, scale), QtGui.QIcon.Normal, QtGui.QIcon.Off)
        ic.addPixmap(pix(checked, scale), QtGui.QIcon.Normal, QtGui.QIcon.On)
        ic.addPixmap(pix(disabled, scale), QtGui.QIcon.Disabled, QtGui.QIcon.Off)
    return ic


def set_icon(b, name, **how):
    """icon() on a button, in the colours of the skin, also after another one is chosen."""
    b.setProperty("skinIcon", [name, how])
    b.setIcon(icon(name, **how))


def set_style(w, style):
    """A style sheet for one widget in which {gold} stands for that colour of the skin."""
    w.setProperty("skinStyle", style)
    w.setStyleSheet(SK.fill(style, COLORS))


def _dress(w):
    """The skin's colours for a widget with a style (set_style) or an icon (set_icon) of its own."""
    if w.property("skinStyle"):
        w.setStyleSheet(SK.fill(w.property("skinStyle"), COLORS))
    if w.property("skinIcon"):
        name, how = w.property("skinIcon")
        w.setIcon(icon(name, **how))


class _SkinChange(QtCore.QObject):
    """Puts another style sheet to work, on what can be seen first.

    Qt goes over every widget of the window twice for that, and nearly all of the time goes into
    telling each one about it (StyleChange), although only about one in twenty is on screen. So the
    hidden ones are left out at first, by taking away Qt's mark that they have a style, and get it in
    short turns afterwards, or when they are shown before their turn."""

    MARK, TURN = Qt.WA_WState_Polished, 0.008          # seconds at a time

    def __init__(self):
        super().__init__()
        self.left, self.changing, self.emptied = [], False, False
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.turn)

    def take_off(self, app):
        """The old sheet goes. Nobody is told yet."""
        self.back()
        # (one with a style sheet of its own passes the new colours on to what is in it)
        self.finish_later([w for w in app.allWidgets()
                           if not w.isVisible() and not w.styleSheet() and w.testAttribute(self.MARK)])
        for w in self.left:
            w.setAttribute(self.MARK, False)
        self.changing = self.emptied = True
        app.installEventFilter(self)
        try:
            app.setStyleSheet("")
        finally:
            self.emptied = False

    def put_on(self, app, sheet):
        try:
            app.setStyleSheet(sheet)
        finally:
            self.changing = False
            for w in app.allWidgets():
                if w.isVisible() or w.styleSheet():
                    _dress(w)

    def back(self):
        """Those still waiting from the change before: they count as hidden ones again."""
        for w in self.left:
            if shiboken6.isValid(w):
                w.setAttribute(self.MARK, True)

    def finish_later(self, widgets):
        self.left = widgets
        app = QtWidgets.QApplication.instance()
        if widgets:
            self.timer.start(0)
        else:
            self.timer.stop()
            app.removeEventFilter(self)

    def eventFilter(self, w, e):
        if self.changing:                              # (only news of colours and styles comes now)
            return w.isWidgetType() and (not w.testAttribute(self.MARK)
                                         or self.emptied and e.type() == QtCore.QEvent.StyleChange)
        if e.type() == QtCore.QEvent.Show and w.isWidgetType():
            self.do(w)
        return False

    def do(self, w):
        if w.testAttribute(self.MARK):
            return
        w.setAttribute(self.MARK, True)
        w.style().polish(w)
        QtCore.QCoreApplication.sendEvent(w, QtCore.QEvent(QtCore.QEvent.StyleChange))
        _dress(w)

    def turn(self, secs=TURN):
        end = time.perf_counter() + secs
        while self.left and time.perf_counter() < end:
            w = self.left.pop()
            if shiboken6.isValid(w):
                self.do(w)
        if not self.left:
            self.finish_later([])

    def finish(self):
        self.turn(math.inf)


_SKIN_CHANGE = None


def skin_change():
    global _SKIN_CHANGE
    if _SKIN_CHANGE is None:
        _SKIN_CHANGE = _SkinChange()
    return _SKIN_CHANGE


def change_skin(skin=None, behind=None):
    """Choose another skin, another colour behind the photo, or both, for the whole program."""
    was = dict(COLORS)
    SK.choose(skin, behind)
    now = SK.colours(*SK.chosen())
    if now == was:
        return
    app = QtWidgets.QApplication.instance()
    QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        if {k for k, v in now.items() if v != was[k]} <= {"photo", "photo_text"}:
            COLORS.update(now)                               # nothing else changes
            for w in app.allWidgets():
                _dress(w)
        else:
            apply_theme(app, skin_change())
        photo_hub().skinChanged.emit()
        for w in app.allWidgets():
            if w.isVisible():
                w.update()
    finally:
        QtWidgets.QApplication.restoreOverrideCursor()


def apply_theme(app, change=None):
    """The chosen skin for everything that doesn't have a style of its own. change: the _SkinChange
    that does it for what can be seen first; without it, everything is done at once."""
    if not app.property("unveilStyle"):
        app.setProperty("unveilStyle", True)
        app.setStyle("Fusion")
    COLORS.update(SK.colours(*SK.chosen()))
    c = COLORS
    if change:                                 # (replacing one sheet by another takes Qt far longer)
        change.take_off(app)
    else:
        app.setStyleSheet("")
    pal = QtGui.QPalette()
    for role, col in ((QtGui.QPalette.Window, c["bg"]), (QtGui.QPalette.WindowText, c["fg"]),
                      (QtGui.QPalette.Base, c["bg"]), (QtGui.QPalette.AlternateBase, c["strip"]),
                      (QtGui.QPalette.Text, c["fg"]), (QtGui.QPalette.Button, c["field"]),
                      (QtGui.QPalette.ButtonText, c["fg"]), (QtGui.QPalette.Highlight, c["accent"]),
                      (QtGui.QPalette.HighlightedText, c["on_accent"]), (QtGui.QPalette.ToolTipBase, c["field"]),
                      (QtGui.QPalette.ToolTipText, c["fg"]), (QtGui.QPalette.PlaceholderText, c["muted"]),
                      (QtGui.QPalette.Link, c["gold"])):
        pal.setColor(role, QtGui.QColor(col))
    for role in (QtGui.QPalette.ButtonText, QtGui.QPalette.Text, QtGui.QPalette.WindowText):
        pal.setColor(QtGui.QPalette.Disabled, role, QtGui.QColor(c["faint"]))
    app.setPalette(pal)
    # (style sheets take pictures from files only: one for light and one for dark surfaces)
    drawn = {n: "_dark" if SK.light_of(c["fg"]) < 0.18 else "" for n in ("down", "up")}
    drawn |= {n: "_light" if SK.light_of(c["on_accent"]) > 0.5 else "" for n in ("check", "dot")}
    ic = {n: (ICON_DIR / f"{n}{which}.svg").as_posix() for n, which in drawn.items()}
    sheet = f"""
        QWidget {{ font-size: 10pt; }}
        QToolTip {{ background: {c['field']}; color: {c['fg']}; border: 1px solid {c['pressed']}; padding: 5px; }}

        QPushButton {{ background: {c['field']}; border: 1px solid {c['field']}; border-radius: 6px;
                       padding: 6px 12px; }}
        QPushButton:hover {{ background: {c['hover']}; border-color: {c['hover']}; }}
        QPushButton:pressed {{ background: {c['pressed']}; border-color: {c['pressed']}; }}
        QPushButton:checked {{ background: {c['pressed']}; border-color: {c['pressed']}; color: {c['gold']}; }}
        QPushButton:focus {{ border-color: {c['gold']}; }}
        QPushButton:disabled {{ color: {c['faint']}; background: {c['strip']}; border-color: {c['strip']}; }}
        QPushButton::menu-indicator {{ image: url("{ic['down']}"); width: 12px; height: 12px;
            subcontrol-origin: padding; subcontrol-position: center right; right: 8px; }}
        QPushButton#skin {{ padding-right: 26px; }}
        QPushButton[accent="true"] {{ background: {c['accent']}; color: {c['on_accent']};
                                      border-color: {c['accent']}; font-weight: 600; }}
        QPushButton[accent="true"]:hover {{ background: {c['accent_hover']}; border-color: {c['accent_hover']}; }}
        QPushButton[accent="true"]:focus {{ border-color: {c['fg']}; }}
        QPushButton[accent="true"]:disabled {{ background: {c['field']}; border-color: {c['field']};
                                               color: {c['faint']}; }}
        QPushButton[flat2="true"] {{ background: transparent; border-color: transparent; color: {c['soft']};
                                     padding: 3px 6px; }}
        QPushButton[flat2="true"]:hover {{ color: {c['fg']}; background: {c['hover']}; }}
        QPushButton[flat2="true"]:focus {{ border-color: {c['gold']}; }}
        QPushButton[flat2="true"]:disabled {{ color: {c['faint']}; }}

        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ background: {c['field']}; border: 1px solid {c['field']};
            border-radius: 6px; padding: 5px 8px; selection-background-color: {c['accent']};
            selection-color: {c['on_accent']}; }}
        QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ background: {c['hover']}; }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {c['gold']}; }}
        QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
            background: {c['strip']}; border-color: {c['strip']}; color: {c['faint']}; }}
        QComboBox::drop-down {{ border: none; width: 24px; }}
        QComboBox::down-arrow {{ image: url("{ic['down']}"); width: 14px; height: 14px; }}
        QComboBox QAbstractItemView {{ background: {c['field']}; border: 1px solid {c['pressed']}; outline: 0;
            selection-background-color: {c['pressed']}; selection-color: {c['gold']}; }}
        QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{
            border: none; width: 20px; background: transparent; }}
        QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url("{ic['up']}"); width: 10px; height: 10px; }}
        QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url("{ic['down']}"); width: 10px; height: 10px; }}
        QLineEdit#sliderValue {{ background: transparent; border-color: transparent; padding: 1px 4px;
                                 color: {c['fg']}; border-radius: 4px; }}
        QLineEdit#sliderValue:hover {{ background: {c['field']}; }}
        QLineEdit#sliderValue:focus {{ background: {c['bg']}; border-color: {c['gold']}; }}
        QLineEdit#sliderValue:disabled {{ color: {c['faint']}; }}
        QLineEdit#search {{ background: {c['bg']}; border-color: {c['pressed']}; }}
        QLineEdit#search:focus {{ border-color: {c['gold']}; }}

        QCheckBox, QRadioButton {{ spacing: 8px; background: transparent; }}
        QCheckBox:disabled, QRadioButton:disabled {{ color: {c['faint']}; }}
        QCheckBox::indicator, QRadioButton::indicator, QListView::indicator, QTreeView::indicator {{
            width: 14px; height: 14px; border: 1px solid {c['faint']}; background: {c['bg']}; border-radius: 4px; }}
        QRadioButton::indicator {{ border-radius: 8px; }}
        QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {c['fg']}; }}
        QCheckBox:focus, QRadioButton:focus {{ color: {c['gold']}; }}
        QCheckBox::indicator:checked, QListView::indicator:checked, QTreeView::indicator:checked {{
            background: {c['accent']}; border-color: {c['accent']}; image: url("{ic['check']}"); }}
        QRadioButton::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']};
                                           image: url("{ic['dot']}"); }}
        QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{ border-color: {c['track']}; }}
        QCheckBox::indicator:checked:disabled, QRadioButton::indicator:checked:disabled {{
            background: {c['line']}; border-color: {c['line']}; }}

        QPlainTextEdit, QTextEdit, QListWidget, QTreeWidget, QListView, QTreeView {{ background: {c['bg']};
            border: 1px solid {c['border']}; border-radius: 6px; padding: 3px; }}
        QListWidget::item:selected, QTreeWidget::item:selected {{ background: {c['pressed']}; color: {c['fg']}; }}
        QListWidget::item:hover:!selected, QTreeWidget::item:hover:!selected {{ background: {c['panel']}; }}
        QListWidget:focus, QTreeWidget:focus, QPlainTextEdit:focus {{ border-color: {c['track']}; }}
        QListWidget#photoGrid {{ padding: 8px; }}
        QListWidget#roomy::item, QTreeWidget#roomy::item {{ padding: 4px 4px; }}
        QToolButton#star {{ background: transparent; border: none; border-radius: 6px; color: {c['faint']};
                            font-size: 15pt; min-width: 28px; min-height: 30px; }}
        QToolButton#star[on="true"] {{ color: {c['accent']}; }}
        QToolButton#star:hover {{ background: {c['field']}; }}
        QToolButton#star:focus {{ background: {c['pressed']}; }}
        QListWidget#photoGrid, QTreeWidget#folders {{ border: none; border-radius: 0; }}
        QTreeWidget#folders {{ background: {c['panel']}; padding: 8px 4px; }}
        QTreeWidget#folders::item {{ padding: 3px 0; }}
        QHeaderView::section {{ background: {c['strip']}; color: {c['muted']}; border: none; padding: 5px 8px; }}
        QMenu {{ background: {c['field']}; border: 1px solid {c['pressed']}; padding: 4px; }}
        QMenu::item {{ padding: 6px 24px 6px 12px; border-radius: 4px; }}
        QMenu::item:selected {{ background: {c['pressed']}; color: {c['gold']}; }}
        QMenu::item:disabled {{ color: {c['faint']}; }}

        QTabWidget::pane {{ border: none; }}
        QTabWidget#main > QTabBar {{ background: {c['panel']}; }}
        QTabWidget#main {{ background: {c['panel']}; }}
        QTabBar {{ qproperty-drawBase: 0; }}
        QTabBar::tab {{ background: transparent; color: {c['soft']}; padding: 9px 14px; border: none;
                        border-bottom: 2px solid transparent; }}
        QTabWidget#main > QTabBar::tab {{ padding: 13px 16px 11px 16px; }}
        QTabBar::tab:hover {{ color: {c['fg']}; }}
        QTabBar::tab:selected {{ color: {c['tab']}; font-weight: 600; border-bottom: 2px solid {c['accent']}; }}
        QTabBar::tab:focus {{ color: {c['gold']}; }}

        QWidget#panel, QScrollArea#panel {{ background: {c['panel']}; }}
        QWidget#strip {{ background: {c['strip']}; }}
        QWidget#bar {{ background: {c['bg']}; }}
        QLabel, QFrame#sectionBody {{ background: transparent; }}
        QToolButton#sectionHead {{ border: 1px solid transparent; border-radius: 4px; font-size: 10.5pt;
                                   font-weight: 600; text-align: left; padding: 8px 0; color: {c['fg']};
                                   background: transparent; }}
        QToolButton#sectionHead:hover {{ color: {c['gold']}; }}
        QToolButton#sectionHead:focus {{ border-color: {c['gold']}; }}
        QFrame#rule {{ background: {c['border']}; border: none; max-height: 1px; min-height: 1px; }}
        QToolButton#tool {{ border: 1px solid transparent; border-radius: 6px; background: transparent;
                            color: {c['soft']}; font-size: 9pt; padding: 6px 0 4px 0; }}
        QToolButton#tool:hover {{ background: {c['panel']}; color: {c['fg']}; }}
        QToolButton#tool:checked {{ background: {c['border']}; color: {c['gold']}; }}
        QToolButton#tool:focus {{ border-color: {c['gold']}; }}
        QToolButton#plain {{ border: 1px solid transparent; border-radius: 6px; background: transparent;
                             padding: 5px; }}
        QToolButton#plain:hover {{ background: {c['field']}; }}
        QToolButton#plain:focus {{ border-color: {c['gold']}; }}

        QLabel[hint="true"] {{ color: {c['muted']}; }}
        QLabel[warn="true"] {{ color: {c['warn']}; }}
        QLabel[mark="true"] {{ color: {c['gold']}; font-size: 9pt; }}
        QLabel[title="true"] {{ font-size: 14pt; font-weight: 600; }}
        QLabel[strong="true"] {{ font-weight: 600; }}
        QStatusBar {{ background: {c['strip']}; color: {c['muted']}; }}
        QStatusBar::item {{ border: none; }}
        QStatusBar QLabel {{ color: {c['muted']}; padding: 2px 6px; }}
        QSplitter::handle {{ background: {c['bg']}; }}
        QSplitter::handle:hover {{ background: {c['track']}; }}
        QSplitter::handle:horizontal {{ width: 5px; }}
        QSplitter::handle:vertical {{ height: 5px; }}
        QProgressBar {{ border: none; border-radius: 4px; text-align: center; background: {c['field']};
                        min-height: 18px; }}
        QProgressBar::chunk {{ background: {c['accent']}; border-radius: 4px; }}
        QScrollArea {{ border: none; background: transparent; }}
        QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
        QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
        QScrollBar::handle {{ background: {c['track']}; border-radius: 3px; margin: 2px; }}
        QScrollBar::handle:vertical {{ min-height: 30px; }}
        QScrollBar::handle:horizontal {{ min-width: 30px; }}
        QScrollBar::handle:hover {{ background: {c['line']}; }}
        QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
            background: transparent; border: none; width: 0; height: 0; }}
    """
    if change:
        change.put_on(app, sheet)
    else:
        app.setStyleSheet(sheet)


apply_dark_theme = apply_theme                 # its name before there were skins


class _WheelGuard(QtCore.QObject):
    """Scrolling over a slider, list box or number box scrolls the panel instead
    of changing the value, unless that control was clicked first."""

    def eventFilter(self, obj, ev):
        if ev.type() == QtCore.QEvent.Wheel and not obj.hasFocus():
            ev.ignore()
            return True
        return False


WHEEL_GUARD = None


def guard_wheel(*widgets):
    global WHEEL_GUARD
    if WHEEL_GUARD is None:
        WHEEL_GUARD = _WheelGuard()
    for w in widgets:
        w.setFocusPolicy(Qt.StrongFocus)
        w.installEventFilter(WHEEL_GUARD)


def guard_all(root):
    """Apply guard_wheel to every slider, combo box and spin box under root, and let
    combo boxes with long entries shrink (their list still shows the full names), so
    they never force a panel or the window wider."""
    combos = root.findChildren(QtWidgets.QComboBox)
    for c in combos:
        c.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        c.setMinimumContentsLength(14)
        c.view().setTextElideMode(Qt.ElideNone)
        if c.toolTip() == "":
            c.currentTextChanged.connect(lambda txt, c=c: c.setToolTip(txt if len(txt) > 20 else ""))
    guard_wheel(*root.findChildren(QtWidgets.QSlider), *combos, *root.findChildren(QtWidgets.QAbstractSpinBox))


# ------------------------------------------------------------------ keyboard shortcuts (shortcuts.py)
_MODIFIER_KEYS = {Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr, Qt.Key_CapsLock, Qt.Key_NumLock,
                  Qt.Key_ScrollLock, Qt.Key_Super_L, Qt.Key_Super_R, Qt.Key_Mode_switch, Qt.Key_Multi_key,
                  Qt.Key_unknown}


def key_text(e):
    """A key press the way shortcuts.py writes it, or "" for Shift, Ctrl and so on alone."""
    k, m = Qt.Key(e.key()), e.modifiers()
    if not k or k in _MODIFIER_KEYS:
        return ""
    ctrl, alt, shift = (bool(m & x) for x in (Qt.ControlModifier | Qt.MetaModifier, Qt.AltModifier, Qt.ShiftModifier))
    char = chr(k) if 0x20 < k < 0x100 else ""
    if char and ctrl and alt and e.text().upper() == char.upper():
        ctrl = alt = False                    # AltGr: how [ ] and \ are typed on many keyboards
    if char and not char.isalpha():
        shift = False                         # Shift is only how the sign is typed: + on most keyboards
    if k == Qt.Key_Enter:
        k = Qt.Key_Return                     # the number pad's
    mods = Qt.NoModifier
    for on, mod in ((ctrl, Qt.ControlModifier), (alt, Qt.AltModifier), (shift, Qt.ShiftModifier)):
        if on:
            mods |= mod
    return QtGui.QKeySequence(QtCore.QKeyCombination(mods, k)).toString(QtGui.QKeySequence.PortableText)


def bind_key(parent, action, fn):
    """Run fn for an action's keys while the keyboard is anywhere in parent."""
    sc = QtGui.QShortcut(parent)
    sc.setContext(Qt.WidgetWithChildrenShortcut)
    sc.setProperty("action", action)
    sc.setKeys([QtGui.QKeySequence(k) for k in SC.current()[action]])
    sc.activated.connect(fn)
    return sc


def set_tip(w, tip):
    """A tooltip in which {library.compare} stands for that action's key."""
    w.setProperty("keyTip", tip if SC.has_marks(tip) else None)
    w.setToolTip(SC.fill(tip))


def set_key_text(w, text):
    """The same for the text of a button."""
    w.setProperty("keyText", text)
    w.setText(SC.fill(text))


def refresh_keys():
    """After a change of shortcuts: put the new keys to work and into the tooltips."""
    now = SC.current()
    for w in QtWidgets.QApplication.allWidgets():
        if w.property("keyTip"):
            w.setToolTip(SC.fill(w.property("keyTip")))
        if w.property("keyText"):
            w.setText(SC.fill(w.property("keyText")))
        for sc in w.findChildren(QtGui.QShortcut, options=Qt.FindDirectChildrenOnly):
            if sc.property("action"):
                sc.setKeys([QtGui.QKeySequence(k) for k in now[sc.property("action")]])


def hint(text, wrap=True):
    lab = QtWidgets.QLabel(text)
    lab.setProperty("hint", True)
    lab.setWordWrap(wrap)
    return lab


def accent(btn):
    btn.setProperty("accent", True)
    return btn


def flat(btn):
    """A quiet button: no background until the mouse is on it."""
    btn.setProperty("flat2", True)
    return btn


def title(text):
    lab = QtWidgets.QLabel(text)
    lab.setProperty("title", True)
    return lab


def rule():
    f = QtWidgets.QFrame()
    f.setObjectName("rule")
    return f


def tool_button(name, tip, slot=None, size=20):
    """A small icon-only button."""
    b = QtWidgets.QToolButton()
    b.setObjectName("plain")
    set_icon(b, name, size=size)
    b.setIconSize(QtCore.QSize(size, size))
    set_tip(b, tip)
    b.setAccessibleName(tip.split(" (")[0])
    if slot:
        b.clicked.connect(lambda *_: slot())
    return b


def choose_wb(box, name):
    """Select a RAW white balance in a list, filling the list with what is saved now."""
    from . import library as LB
    names = LB.wb_choices(name)
    if [box.itemText(i) for i in range(box.count())] != names:
        keep = box.currentText()
        was = box.blockSignals(True)
        box.clear()
        box.addItems(names)
        box.setCurrentText(keep if keep in names else names[0])
        box.blockSignals(was)
    if name in names:
        box.setCurrentText(name)


def even(cols, *widgets, spacing=6):
    """Buttons in a grid of equally wide columns (a widget may be (widget, span))."""
    w = QtWidgets.QWidget()
    g = QtWidgets.QGridLayout(w)
    g.setContentsMargins(0, 0, 0, 0)
    g.setSpacing(spacing)
    r = c = 0
    for x in widgets:
        x, span = x if isinstance(x, tuple) else (x, 1)
        if c + span > cols:
            r, c = r + 1, 0
        if isinstance(x, QtWidgets.QPushButton):
            x.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        g.addWidget(x, r, c, 1, span)
        c += span
    for i in range(cols):
        g.setColumnStretch(i, 1)
        g.setColumnMinimumWidth(i, 1)
    return w


class WrapBar(QtWidgets.QWidget):
    """A row of controls that breaks into more rows when there is no room for it, so it
    never keeps its neighbours from being made wider. The stretch item takes the space
    left over in its row (STRETCH_MIN at least); so does an empty space (addStretch)."""

    STRETCH_MIN = 140

    def __init__(self, margins=(16, 4, 16, 10), spacing=6):
        super().__init__()
        self._m, self._gap, self._items, self._stretch = margins, spacing, [], None
        sp = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
        sp.setHeightForWidth(True)
        self.setSizePolicy(sp)

    def addWidget(self, w, stretch=0):
        w.setParent(self)
        self._items.append(w)
        if stretch:
            self._stretch = w
        self.updateGeometry()

    def addStretch(self):
        self.addWidget(QtWidgets.QWidget(), 1)
        self.STRETCH_MIN = 0

    def _size(self, w):
        s = w.sizeHint().expandedTo(w.minimumSize())
        return QtCore.QSize(self.STRETCH_MIN, s.height()) if w is self._stretch else s

    def _rows(self, width):
        room = width - self._m[0] - self._m[2]
        rows, used = [[]], 0
        for w in self._items:
            if w.isHidden():
                continue
            need = self._size(w).width()
            if rows[-1] and used + self._gap + need > room:
                rows.append([])
                used = 0
            used += need + (self._gap if rows[-1] else 0)
            rows[-1].append((w, need))
        return [r for r in rows if r], room

    def heightForWidth(self, width):
        rows, _room = self._rows(width)
        return self._m[1] + self._m[3] + sum(max(self._size(w).height() for w, _n in r) for r in rows) \
            + self._gap * max(0, len(rows) - 1)

    def hasHeightForWidth(self):
        return True

    def minimumSizeHint(self):
        wide = max([self._size(w).width() for w in self._items if not w.isHidden()] or [0])
        return QtCore.QSize(wide + self._m[0] + self._m[2], self.heightForWidth(max(self.width(), 1)))

    def sizeHint(self):
        ws = [self._size(w).width() for w in self._items if not w.isHidden()]
        return QtCore.QSize(sum(ws) + self._gap * max(0, len(ws) - 1) + self._m[0] + self._m[2],
                            self.heightForWidth(max(self.width(), 1)))

    def _place(self):
        rows, room = self._rows(self.width())
        y = self._m[1]
        for r in rows:
            h = max(self._size(w).height() for w, _n in r)
            spare = max(0, room - sum(n for _w, n in r) - self._gap * (len(r) - 1))
            x = self._m[0]
            for w, n in r:
                n = min(n + (spare if w is self._stretch else 0), room)
                wh = min(h, self._size(w).height())
                w.setGeometry(x, y + (h - wh) // 2, n, wh)
                x += n + self._gap
            y += h + self._gap

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place()
        if e.size().width() != e.oldSize().width():
            self.updateGeometry()

    def event(self, e):
        if e.type() == QtCore.QEvent.LayoutRequest:          # a control changed size, came or went
            self._place()
            self.updateGeometry()
        return super().event(e)


def wrap(*widgets):
    """Like hbox, but it breaks into more rows when there is no room (None: empty space)."""
    b = WrapBar((0, 0, 0, 0))
    for w in widgets:
        if w is None:
            b.addStretch()
        else:
            b.addWidget(w)
    return b


class ElideLabel(QtWidgets.QLabel):
    """One line of text that is cut with ... instead of pushing its neighbours away; the
    whole text is the tooltip."""

    def __init__(self, text=""):
        super().__init__()
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.setMinimumWidth(60)
        self.setText(text)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setPen(self.palette().color(QtGui.QPalette.WindowText))
        p.drawText(self.rect(), int(Qt.AlignLeft | Qt.AlignVCenter),
                   p.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width()))
        p.end()


def button(text, slot=None, tip=None):
    b = QtWidgets.QPushButton(text)
    if slot:
        b.clicked.connect(slot)
    if tip:
        set_tip(b, tip)
    return b


def hbox(*widgets, stretch_last=False, spacing=6):
    w = QtWidgets.QWidget()
    lay = QtWidgets.QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    for x in widgets:
        if x is None:
            lay.addStretch(1)
        elif isinstance(x, QtWidgets.QLayout):
            lay.addLayout(x)
        elif isinstance(x, (QtWidgets.QLineEdit, QtWidgets.QComboBox, QtWidgets.QSlider)):
            lay.addWidget(x, 1)
        else:
            lay.addWidget(x)
    if stretch_last:
        lay.addStretch(1)
    return w


# ------------------------------------------------------------------ sections
class Section(QtWidgets.QWidget):
    """A titled block that can be hidden with one click. Hiding only hides the
    controls; their values stay in use. The open/closed state is remembered.
    collapsible=False: always open, without the heading (a panel's main controls)."""

    toggled = QtCore.Signal(bool)

    def __init__(self, title, key=None, open_=True, parent=None, collapsible=True):
        super().__init__(parent)
        self.key = key or title
        self.collapsible = collapsible
        state = core.load_state().get("sections", {})
        self._open = bool(state.get(self.key, open_)) if collapsible else True
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.head = QtWidgets.QToolButton()
        self.head.setObjectName("sectionHead")
        self.head.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.head.setIconSize(QtCore.QSize(14, 14))
        self.head.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.head.setFocusPolicy(Qt.TabFocus)
        self.head.clicked.connect(self.toggle)
        self.title = title
        self.mark = QtWidgets.QLabel("Changed")
        self.mark.setProperty("mark", True)
        self.reset_btn = None
        self.head_row = QtWidgets.QWidget()
        self._hl = QtWidgets.QHBoxLayout(self.head_row)
        self._hl.setContentsMargins(0, 0, 0, 0)
        self._hl.setSpacing(4)
        self._hl.addWidget(self.head, 1)
        self._hl.addWidget(self.mark)
        self.mark.hide()
        lay.addWidget(self.head_row)
        self.body = QtWidgets.QFrame()
        self.body.setObjectName("sectionBody")
        self.form = QtWidgets.QGridLayout(self.body)
        self.form.setContentsMargins(0, 2, 0, 12)
        self.form.setHorizontalSpacing(10)
        self.form.setVerticalSpacing(7)
        self.form.setColumnStretch(1, 1)
        lay.addWidget(self.body)
        self.rule = rule()
        lay.addWidget(self.rule)
        if not collapsible:
            self.head_row.hide()
            self.rule.hide()
        self._apply()

    def _apply(self):
        set_icon(self.head, "chev_down" if self._open else "chev_right", size=14, width=2.4)
        self.head.setText(self.title)
        self.head.setAccessibleName(f"{self.title}, {'open' if self._open else 'closed'}")
        self.head.setToolTip("Hide these controls (what they do stays)" if self._open else "Show these controls")
        self.body.setVisible(self._open)

    def toggle(self):
        self.set_open(not self._open)

    def set_open(self, v):
        if not self.collapsible:
            return
        self._open = bool(v)
        self._apply()
        st = dict(core.load_state().get("sections", {}))
        st[self.key] = self._open
        core.save_state({"sections": st})
        self.toggled.emit(self._open)

    def is_open(self):
        return self._open

    def on_reset(self, slot):
        """A Reset button in the heading, there while the section is marked as changed."""
        self.reset_btn = flat(button("Reset", slot, f"Put '{self.title}' back to neutral"))
        self.reset_btn.setAccessibleName(f"Reset {self.title}")
        self.reset_btn.hide()
        self._hl.addWidget(self.reset_btn)

    def set_changed(self, on):
        self.mark.setVisible(bool(on))
        if self.reset_btn is not None:
            self.reset_btn.setVisible(bool(on))

    def row(self, *widgets, label=None):
        """Add a row: optional label in column 0, widgets spanning the rest."""
        r = self.form.rowCount()
        if label is not None:
            lab = QtWidgets.QLabel(label)
            lab.setProperty("hint", True)
            self.form.addWidget(lab, r, 0)
            col = 1
        else:
            col = 0
        if len(widgets) == 1:
            self.form.addWidget(widgets[0], r, col, 1, 3 - col)
        else:
            self.form.addWidget(hbox(*widgets), r, col, 1, 3 - col)
        return r


class FillSlider(QtWidgets.QSlider):
    """A slider that shows how far the value is from where it starts: the gold part runs
    from `origin` (zero, usually) to the handle. colors: a coloured track instead.
    Clicking the track jumps there; a double-click asks for a reset."""

    resetRequested = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.origin = None
        self.colors = None
        self.setMinimumHeight(20)
        self.setCursor(Qt.PointingHandCursor)

    def sizeHint(self):
        return QtCore.QSize(140, 20)

    def minimumSizeHint(self):
        return QtCore.QSize(60, 20)

    R = 7

    def _x(self, v):
        span = max(1, self.maximum() - self.minimum())
        return self.R + 1 + (self.width() - 2 * self.R - 2) * (v - self.minimum()) / span

    def _value_at(self, x):
        t = (x - self.R - 1) / max(1, self.width() - 2 * self.R - 2)
        return int(round(self.minimum() + min(1.0, max(0.0, t)) * (self.maximum() - self.minimum())))

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        c, on = COLORS, self.isEnabled()
        y = self.height() / 2
        x = self._x(self.sliderPosition())
        bar = QtCore.QRectF(1, y - 2, self.width() - 2, 4)
        p.setPen(Qt.NoPen)
        if self.colors and on:
            g = QtGui.QLinearGradient(bar.left(), 0, bar.right(), 0)
            for i, col in enumerate(self.colors):
                g.setColorAt(i / (len(self.colors) - 1), QtGui.QColor(col))
            p.setBrush(g)
            p.drawRoundedRect(bar, 2, 2)
        else:
            p.setBrush(QtGui.QColor(c["track"] if on else c["border"]))
            p.drawRoundedRect(bar, 2, 2)
            if on:
                x0 = self._x(min(max(self.origin, self.minimum()), self.maximum())) if self.origin is not None else 1
                p.setBrush(QtGui.QColor(c["accent"]))
                p.drawRoundedRect(QtCore.QRectF(min(x, x0), y - 2, abs(x - x0), 4), 2, 2)
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(c["gold"]), 1.5))
            p.drawEllipse(QtCore.QPointF(x, y), self.R + 1.5, self.R + 1.5)
        p.setBrush(QtGui.QColor(c["panel"]))
        p.setPen(QtGui.QPen(QtGui.QColor(c["fg"] if on else c["line"]), 2))
        p.drawEllipse(QtCore.QPointF(x, y), self.R - 1, self.R - 1)
        p.end()

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            e.ignore()
            return
        x = e.position().x()
        hx = self._x(self.sliderPosition())
        self._grab = x - hx if abs(x - hx) <= self.R + 2 else 0.0    # on the handle: no jump
        self.setSliderDown(True)
        self.setSliderPosition(self._value_at(x - self._grab))
        self.setFocus(Qt.MouseFocusReason)
        e.accept()

    def mouseMoveEvent(self, e):
        if self.isSliderDown():
            self.setSliderPosition(self._value_at(e.position().x() - self._grab))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.isSliderDown():
            self.setSliderDown(False)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.resetRequested.emit()


class _ValueEdit(QtWidgets.QLineEdit):
    """A slider's number: click it and type another one."""

    typed = QtCore.Signal(float)

    def __init__(self):
        super().__init__()
        self.setObjectName("sliderValue")
        self.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.setToolTip("Click to type a value")
        self.setFixedWidth(76)
        self._shown = ""
        self.returnPressed.connect(self._enter)

    def show_text(self, t):
        self._shown = t
        self.setText(t)

    @staticmethod
    def parse(text):
        m = re.search(r"[-+\u2212]?\s*\d*[.,]?\d+", text)
        return float(m.group(0).replace("\u2212", "-").replace(",", ".").replace(" ", "")) if m else None

    def focusInEvent(self, e):
        super().focusInEvent(e)
        QtCore.QTimer.singleShot(0, self.selectAll)

    def _commit(self):
        t = self.text()
        v = self.parse(t) if t != self._shown else None
        self.setText(self._shown)
        if v is not None:
            self.typed.emit(v)

    def _enter(self):
        self._commit()
        self.selectAll()

    def focusOutEvent(self, e):
        self._commit()
        self.deselect()
        super().focusOutEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.setText(self._shown)
            self.clearFocus()
            return
        super().keyPressEvent(e)


class SliderRow(QtCore.QObject):
    """Name and value above a slider. Float values via an integer slider. The value can be
    typed; double-click the name or the slider to reset. `moved` fires while dragging,
    `done` on release/reset."""

    moved = QtCore.Signal(float)
    done = QtCore.Signal(float)

    def __init__(self, section_or_grid, label, lo, hi, value=0.0, fmt="{:+.0f}", default=None, step=None,
                 colors=None):
        super().__init__()
        self.lo, self.hi, self.fmt = float(lo), float(hi), fmt
        self.default = float(value if default is None else default)
        self.res = 100.0 if (hi - lo) <= 10 else 1.0
        if step:
            self.res = 1.0 / step
        grid = section_or_grid.form if isinstance(section_or_grid, Section) else section_or_grid
        r = grid.rowCount()
        self.label = QtWidgets.QLabel(label)
        self.label.setToolTip("Double-click to reset")
        self.slider = FillSlider()
        self.slider.setRange(int(round(lo * self.res)), int(round(hi * self.res)))
        self.slider.colors = colors
        if default is not None:
            self.slider.origin = int(round(self.default * self.res))
        elif lo < 0 < hi:
            self.slider.origin = 0
        name = label.strip()
        self.slider.setAccessibleName(name)
        self.slider.resetRequested.connect(self.reset)
        self.value_lbl = _ValueEdit()
        self.value_lbl.setAccessibleName(f"{name} value")
        self.value_lbl.typed.connect(self._typed)
        self.label.mouseDoubleClickEvent = lambda e: self.reset()
        self.box = QtWidgets.QWidget()
        g = QtWidgets.QGridLayout(self.box)
        g.setContentsMargins(0, 0, 0, 0)
        g.setVerticalSpacing(0)
        g.addWidget(self.label, 0, 0)
        g.addWidget(self.value_lbl, 0, 1)
        g.addWidget(self.slider, 1, 0, 1, 2)
        g.setColumnStretch(0, 1)
        grid.addWidget(self.box, r, 0, 1, 3)
        self._quiet = False
        self.slider.valueChanged.connect(self._changed)
        self.slider.sliderReleased.connect(lambda: self.done.emit(self.value()))
        self.set_value(value)

    def widgets(self):
        return (self.label, self.slider, self.value_lbl)

    def value(self):
        return self.slider.value() / self.res

    def set_value(self, v, quiet=True):
        self._quiet = quiet
        try:
            self.slider.setValue(int(round(float(v) * self.res)))
            self.value_lbl.show_text(self.fmt.format(float(v)))
        finally:
            self._quiet = False

    def reset(self):
        self.set_value(self.default, quiet=False)
        self.done.emit(self.value())

    def _typed(self, v):
        self.set_value(min(self.hi, max(self.lo, v)), quiet=False)      # emits moved and done

    def _changed(self, _):
        v = self.value()
        self.value_lbl.show_text(self.fmt.format(v))
        if not self._quiet:
            self.moved.emit(v)
            if not self.slider.isSliderDown():          # keyboard
                self.done.emit(v)

    def set_visible(self, on):
        self.box.setVisible(on)


def scroll_panel(width=380):
    """A vertical scroll area for a column of sections; returns (area, layout)."""
    area = QtWidgets.QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QtWidgets.QFrame.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setObjectName("panel")
    inner = QtWidgets.QWidget()
    inner.setObjectName("panel")
    lay = QtWidgets.QVBoxLayout(inner)
    lay.setContentsMargins(16, 6, 12, 14)       # (the scroll bar takes the rest on the right)
    lay.setSpacing(0)
    area.setWidget(inner)
    area.setMinimumWidth(width)
    return area, lay


def path_row(edit, title, folder=True, parent=None, filters=""):
    def browse():
        start = edit.text() or ""
        if folder:
            d = QtWidgets.QFileDialog.getExistingDirectory(parent, title, start)
        else:
            d, _ = QtWidgets.QFileDialog.getOpenFileName(parent, title, start, filters)
        if d:
            edit.setText(d)
    return hbox(edit, button("Browse...", browse))


# the enum's short name went away in some PySide6 builds; the scoped name works everywhere
_RGB888 = getattr(getattr(QtGui.QImage, "Format", QtGui.QImage), "Format_RGB888", None) or QtGui.QImage.Format_RGB888

def np_to_qimage(rgb):
    """uint8 RGB numpy array -> QImage (copied, safe to keep)."""
    rgb = np.ascontiguousarray(rgb)
    h, w = rgb.shape[:2]
    img = QtGui.QImage(rgb.data, w, h, 3 * w, _RGB888)
    return img.copy()


# ------------------------------------------------------------------ photo canvas
class PhotoCanvas(QtWidgets.QWidget):
    """Shows a rendered part of a photo. The owner renders; this widget keeps
    the view (zoom, pan offset) and turns mouse input into view changes.
    Signals: viewChanged(quick: bool), picked(x, y) in image pixels."""

    viewChanged = QtCore.Signal(bool)
    picked = QtCore.Signal(float, float)
    toolChanged = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(200, 150)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(False)
        self.img = None                # QImage being shown
        self.img_pos = QtCore.QPoint(0, 0)
        self.size_img = None           # (w, h) of the photo, pixels
        self.zoom = 1.0
        self.ox = self.oy = 0.0        # top-left of the view, image pixels
        self.fit_mode = True
        self.picking = False
        self.message = "Open a photo, or drag one here."
        self.overlay = None            # (x0, y0, x1, y1) in image fractions, drawn as a box
        self.fit_margin = 0            # empty pixels kept around the photo at "fit"
        self.badge = ""                # a short note over the photo (which look is being tried)
        self.before = None             # QImage of the same view before the edit: the divider is shown
        self.divider = 0.5             # where it is, 0..1 of the visible part of the photo
        self._divider_grab = None
        self.tool = None               # an editing tool (spots, crop): gets mouse input first, draws on top
        self._drag = None
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)

    # --- geometry
    def set_photo_size(self, w, h, keep=False):
        self.size_img = (w, h)
        if not keep:
            self.fit()
        else:
            self.clamp()

    def fit_zoom(self):
        if not self.size_img:
            return 1.0
        w, h = self.size_img
        m = 2 * self.fit_margin if min(self.width(), self.height()) > 300 else 0
        return max(0.02, min((self.width() - m) / w, (self.height() - m) / h, 1.0))

    def fit(self):
        self.fit_mode = True
        self.zoom = self.fit_zoom()
        self.ox = self.oy = 0.0
        self.clamp()
        self.viewChanged.emit(False)

    def set_zoom(self, z, at=None):
        if not self.size_img:
            return
        z = max(0.02, min(8.0, z))
        cx, cy = (at if at is not None else (self.width() / 2, self.height() / 2))
        ix, iy = self.to_image(cx, cy)
        self.zoom = z
        self.fit_mode = abs(z - self.fit_zoom()) < 1e-6
        self.ox = ix - cx / z
        self.oy = iy - cy / z
        self.clamp()
        self.viewChanged.emit(False)

    def clamp(self):
        if not self.size_img:
            return
        w, h = self.size_img
        vw, vh = self.width() / self.zoom, self.height() / self.zoom
        self.ox = 0.0 if vw >= w else max(0.0, min(w - vw, self.ox))
        self.oy = 0.0 if vh >= h else max(0.0, min(h - vh, self.oy))

    def view(self):
        """(zoom, ox, oy, width, height) for the renderer."""
        return self.zoom, self.ox, self.oy, max(1, self.width()), max(1, self.height())

    def to_image(self, x, y):
        if not self.size_img:
            return 0.0, 0.0
        w, h = self.size_img
        dx = max(0.0, (self.width() - w * self.zoom) / 2)
        dy = max(0.0, (self.height() - h * self.zoom) / 2)
        return self.ox + (x - dx) / self.zoom, self.oy + (y - dy) / self.zoom

    def to_screen(self, ix, iy):
        """Image pixels -> widget position (inverse of to_image)."""
        if not self.size_img:
            return 0.0, 0.0
        w, h = self.size_img
        dx = max(0.0, (self.width() - w * self.zoom) / 2)
        dy = max(0.0, (self.height() - h * self.zoom) / 2)
        return dx + (ix - self.ox) * self.zoom, dy + (iy - self.oy) * self.zoom

    def set_tool(self, tool):
        """An object with press(ix, iy, event) -> bool, move(ix, iy, event),
        release(ix, iy, event), hover(ix, iy), paint(painter, canvas), key(event) -> bool
        (any may be missing), or None."""
        self.tool = tool
        self.setMouseTracking(tool is not None or self.before is not None)
        self.setCursor(Qt.CrossCursor if tool is not None else Qt.ArrowCursor)
        self.toolChanged.emit()
        self.update()

    # --- drawing
    def show_frame(self, qimg, dx, dy, before=None):
        self.img, self.before = qimg, before
        self.img_pos = QtCore.QPoint(int(dx), int(dy))
        self.message = ""
        self.setMouseTracking(before is not None or self.tool is not None)
        self.update()

    def set_message(self, text):
        self.message = text
        if text:
            self.img = self.before = None
        self.update()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor(COLORS["photo"]))
        if self.img is not None:
            p.drawImage(self.img_pos, self.img)
            if self.before is not None:
                self._paint_before(p)
            if self.overlay and self.size_img:
                w, h = self.size_img
                dx = max(0.0, (self.width() - w * self.zoom) / 2)
                dy = max(0.0, (self.height() - h * self.zoom) / 2)
                boxes = self.overlay
                if len(boxes) == 4 and all(isinstance(v, (int, float)) for v in boxes):
                    boxes = [(tuple(boxes), "sharpest area", COLORS["mark"])]
                for box, label, color in boxes:
                    x0, y0, x1, y1 = box
                    r = QtCore.QRectF(dx + (x0 * w - self.ox) * self.zoom, dy + (y0 * h - self.oy) * self.zoom,
                                      (x1 - x0) * w * self.zoom, (y1 - y0) * h * self.zoom)
                    p.setPen(QtGui.QPen(QtGui.QColor(color), 2))
                    p.drawRect(r)
                    p.drawText(r.topLeft() + QtCore.QPointF(4, 14), label)
            if self.tool is not None and hasattr(self.tool, "paint") and self.size_img:
                p.setRenderHint(QtGui.QPainter.Antialiasing, True)
                try:
                    self.tool.paint(p, self)
                except Exception:
                    pass
            if self.before is not None:
                self._paint_divider(p)
            if self.badge:
                self._label(p, self.badge, QtCore.QPointF(self.width() / 2, 18), 0.5)
        if self.message:
            p.setPen(QtGui.QColor(COLORS["photo_text"]))
            p.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, self.message)
        p.end()

    # --- before / after: two pictures of the same view with a divider that can be dragged
    HANDLE = 20

    def _shown(self):
        return QtCore.QRectF(self.img_pos.x(), self.img_pos.y(), self.img.width(), self.img.height())

    def divider_x(self):
        r = self._shown()
        return r.left() + r.width() * self.divider

    def set_divider(self, v):
        self.divider = min(1.0, max(0.0, float(v)))
        self.update()

    def _on_divider(self, x, y):
        """Whether the mouse is on the divider: anywhere along it, or only on its round
        handle while an editing tool needs the clicks."""
        if self.before is None or self.img is None:
            return False
        dx = abs(x - self.divider_x())
        if math.hypot(dx, y - self._shown().center().y()) <= self.HANDLE + 2:
            return True
        return dx <= 8 and self.tool is None and not self.picking and self._shown().adjusted(-9, 0, 9, 0).contains(x, y)

    def _label(self, p, text, at, align):
        """Text on a dark rounded patch; at: top, at `align` (0 left, 0.5 centre, 1 right)."""
        fm = p.fontMetrics()
        w, h = fm.horizontalAdvance(text) + 20, fm.height() + 8
        r = QtCore.QRectF(at.x() - w * align, at.y(), w, h)
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(COLORS["dark"]))
        p.drawRoundedRect(r, 4, 4)
        p.setPen(QtGui.QColor(COLORS["dark_fg"]))
        p.drawText(r, Qt.AlignCenter, text)

    def _paint_before(self, p):
        r = self._shown()
        p.save()
        p.setClipRect(QtCore.QRectF(r.left(), r.top(), r.width() * self.divider, r.height()))
        p.drawImage(self.img_pos, self.before)
        p.restore()

    def _paint_divider(self, p):
        r, x = self._shown(), self.divider_x()
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        if self.divider > 0.18:
            self._label(p, "Before", QtCore.QPointF(r.left() + 12, r.top() + 12), 0)
        if self.divider < 0.82:
            self._label(p, "After", QtCore.QPointF(r.right() - 12, r.top() + 12), 1)
        p.fillRect(QtCore.QRectF(x - 1, r.top(), 2, r.height()), QtGui.QColor("#ffffff"))
        c, k = QtCore.QPointF(x, r.center().y()), self.HANDLE
        p.setBrush(QtGui.QColor(COLORS["dark"]))
        p.setPen(QtGui.QPen(QtGui.QColor(COLORS["mark"] if self._divider_grab is not None else "#ffffff"), 2))
        p.drawEllipse(c, k, k)
        p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for d in (-1, 1):
            p.drawPolyline(QtGui.QPolygonF([c + QtCore.QPointF(d * 5, -5), c + QtCore.QPointF(d * 10, 0),
                                            c + QtCore.QPointF(d * 5, 5)]))

    # --- input
    def resizeEvent(self, e):
        if self.size_img:
            if self.fit_mode:
                self.zoom = self.fit_zoom()
            self.clamp()
            # redraw once the window has stopped changing size, not at every pixel of a drag
            if not hasattr(self, "_resize_timer"):
                self._resize_timer = QtCore.QTimer(self)
                self._resize_timer.setSingleShot(True)
                self._resize_timer.setInterval(120)
                self._resize_timer.timeout.connect(lambda: self.viewChanged.emit(True))
            self._resize_timer.start()
        super().resizeEvent(e)

    def mousePressEvent(self, e):
        if not self.size_img:
            return
        pos = e.position()
        if e.button() == Qt.LeftButton and self._on_divider(pos.x(), pos.y()):
            self._divider_grab = pos.x() - self.divider_x()
            self.setCursor(Qt.SplitHCursor)
            self.update()
            return
        if self.picking and e.button() == Qt.LeftButton:
            ix, iy = self.to_image(pos.x(), pos.y())
            self.picking = False
            self.setCursor(Qt.ArrowCursor)
            self.picked.emit(ix, iy)
            return
        if self.tool is not None and hasattr(self.tool, "press"):
            ix, iy = self.to_image(pos.x(), pos.y())
            if self.tool.press(ix, iy, e):
                self._tool_drag = True
                self.update()
                return
        if e.button() == Qt.LeftButton or (e.button() == Qt.MiddleButton and self.tool is not None):
            self._drag = (pos.x(), pos.y(), self.ox, self.oy)
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._divider_grab is not None:
            r = self._shown()
            self.set_divider((e.position().x() - self._divider_grab - r.left()) / max(1.0, r.width()))
            return
        if self.before is not None and not self._drag and not self.picking and not getattr(self, "_tool_drag", False):
            on = self._on_divider(e.position().x(), e.position().y())
            self.setCursor(Qt.SplitHCursor if on else Qt.CrossCursor if self.tool is not None else Qt.ArrowCursor)
        if getattr(self, "_tool_drag", False) and self.tool is not None:
            pos = e.position()
            if hasattr(self.tool, "move"):
                self.tool.move(*self.to_image(pos.x(), pos.y()), e)
            self.update()
            return
        if self.tool is not None and not self._drag and hasattr(self.tool, "hover"):
            pos = e.position()
            self.tool.hover(*self.to_image(pos.x(), pos.y()))
            self.update()
            return
        if self._drag:
            x0, y0, ox, oy = self._drag
            pos = e.position()
            self.ox = ox - (pos.x() - x0) / self.zoom
            self.oy = oy - (pos.y() - y0) / self.zoom
            self.clamp()
            self.viewChanged.emit(True)

    def mouseReleaseEvent(self, e):
        if self._divider_grab is not None:
            self._divider_grab = None
            self.setCursor(Qt.CrossCursor if self.tool is not None or self.picking else Qt.ArrowCursor)
            self.update()
            return
        if getattr(self, "_tool_drag", False):
            self._tool_drag = False
            if self.tool is not None and hasattr(self.tool, "release"):
                pos = e.position()
                self.tool.release(*self.to_image(pos.x(), pos.y()), e)
            self.update()
            return
        if self._drag:
            self._drag = None
            self.setCursor(Qt.CrossCursor if self.tool is not None else Qt.ArrowCursor)
            self.viewChanged.emit(False)

    def mouseDoubleClickEvent(self, e):
        pos = e.position()
        if self.size_img and self._on_divider(pos.x(), pos.y()):
            self.set_divider(0.5)
            return
        if not self.size_img or self.tool is not None:
            return
        if self.zoom < 0.999:
            self.set_zoom(1.0, at=(pos.x(), pos.y()))
        else:
            self.fit()

    def wheelEvent(self, e):
        if not self.size_img:
            return
        d = e.angleDelta()
        pix = e.pixelDelta()
        pos = e.position()
        if e.modifiers() & Qt.ControlModifier:
            step = d.y() / 120.0 if d.y() else pix.y() / 60.0
            self.set_zoom(self.zoom * (1.25 ** step), at=(pos.x(), pos.y()))
            return
        # trackpads send pixel deltas; mouse wheels send angle deltas
        dx = pix.x() if not pix.isNull() else d.x() / 120.0 * 60
        dy = pix.y() if not pix.isNull() else d.y() / 120.0 * 60
        if e.modifiers() & Qt.ShiftModifier and not dx:
            dx, dy = dy, 0
        self.ox -= dx / self.zoom
        self.oy -= dy / self.zoom
        self.clamp()
        self.viewChanged.emit(True)

    def leaveEvent(self, e):
        if self.tool is not None and hasattr(self.tool, "hover"):
            self.tool.hover(None, None)
            self.update()
        super().leaveEvent(e)

    def keyPressEvent(self, e):
        if self.tool is not None and hasattr(self.tool, "key") and self.tool.key(e):
            self.update()
            return
        if not self.zoom_key(SC.find(key_text(e), "photo")):
            super().keyPressEvent(e)

    def zoom_key(self, action):
        """Do one of the Zoom shortcuts; False if it isn't one."""
        if action == "photo.fit":
            self.fit()
        elif action == "photo.full":
            self.set_zoom(1.0)
        elif action == "photo.zoom_in":
            self.set_zoom(self.zoom * 1.25)
        elif action == "photo.zoom_out":
            self.set_zoom(self.zoom * 0.8)
        else:
            return False
        return True

    def start_pick(self):
        self.picking = True
        self.setCursor(Qt.CrossCursor)

    def stop_pick(self):
        self.picking = False
        self.setCursor(Qt.CrossCursor if self.tool is not None else Qt.ArrowCursor)


class Toast(QtWidgets.QFrame):
    """A message over the photo that goes away by itself (click it to close it sooner).
    kind: "ok", "warn" or "busy" (stays until the next message or hide())."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(16, 10, 16, 12)
        lay.setSpacing(2)
        self.title, self.text = QtWidgets.QLabel(), QtWidgets.QLabel()
        for lab, look in ((self.title, "color: {fg}; font-weight: 600; border: none;"),
                          (self.text, "color: {soft}; border: none;")):
            lab.setWordWrap(True)
            lab.setTextFormat(Qt.PlainText)
            set_style(lab, look + " background: transparent;")
            lab.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            lay.addWidget(lab)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)
        parent.installEventFilter(self)
        self.hide()

    def say(self, title, text="", kind="ok", secs=8):
        self.title.setText(title)
        self.text.setText(text)
        self.text.setVisible(bool(text))
        edge = "{warn}" if kind == "warn" else "{gold}"
        set_style(self, "Toast { background: {panel}; border: 1px solid {line}; "
                        "border-left: 4px solid " + edge + "; border-radius: 6px; }")
        self.timer.stop()
        if kind != "busy":
            self.timer.start(int(secs * 1000))
        self.show()
        self._place()
        self.raise_()

    def _place(self):
        room = self.parentWidget().width()
        w = max(120, min(420, room - 32))
        self.setFixedWidth(w)
        self.setFixedHeight(max(self.layout().heightForWidth(w), 1))
        self.move((room - w) // 2, 16)

    def eventFilter(self, obj, e):
        if e.type() == QtCore.QEvent.Resize and self.isVisible():
            self._place()
        return False

    def mousePressEvent(self, e):
        self.hide()
        e.accept()


class Bridge(QtCore.QObject):
    """Carries results from worker threads to the GUI thread."""
    message = QtCore.Signal(str, object)


_KEPT = []                       # (thread, what it uses): see in_background
_let_go = None                   # the timer that looks which threads are over


def in_background(work, owner, name):
    """Start work() in a thread that uses a window which may be closed meanwhile (owner: the window). A thread
    lets go of what it used when it ends. If it is the last to do so, Qt's objects are deleted outside the
    window's thread, and Unveil crashes. So the window is kept here until the thread is over, and let go of in
    the window's own thread. Call it from there."""
    global _let_go
    if _let_go is None or not shiboken6.isValid(_let_go):
        _let_go = QtCore.QTimer(QtCore.QCoreApplication.instance())
        _let_go.setInterval(250)
        _let_go.timeout.connect(_look_over)
    t = threading.Thread(target=work, daemon=True, name=name)
    _KEPT.append((t, owner))
    t.start()
    _let_go.start()
    return t


def _look_over():
    _KEPT[:] = [k for k in _KEPT if k[0].is_alive()]
    if not _KEPT:
        _let_go.stop()


class ThumbCache:
    """Thumbnails in memory, at most `cap` of them (oldest-used go first; they
    reload from the disk cache when scrolled back into view)."""

    def __init__(self, cap=1500):
        from collections import OrderedDict
        self.cap = cap
        self.d = OrderedDict()
        self.stale = set()          # still shown, but to be made again
        self._ph = None

    def placeholder(self):
        if self._ph is None or self._ph_colour != COLORS["panel"]:
            self._ph_colour = COLORS["panel"]
            from .review_util import TW, TH
            pm = QtGui.QPixmap(TW, TH)
            pm.fill(QtGui.QColor(COLORS["panel"]))
            self._ph = QtGui.QIcon(pm)
        return self._ph

    def __contains__(self, key):
        return key in self.d

    def get(self, key, default=None):
        return self.d.get(key, default)

    def touch(self, key):
        if key in self.d:
            self.d.move_to_end(key)

    def put(self, key, icon):
        """Store; returns the keys dropped to stay under the cap."""
        self.d[key] = icon
        self.d.move_to_end(key)
        dropped = []
        while len(self.d) > self.cap:
            k, _ = self.d.popitem(last=False)
            self.stale.discard(k)
            dropped.append(k)
        return dropped

    def renamed(self, moved):
        """Photos have other names now, {old path: new path}: their pictures go with them."""
        had = {b: self.d.pop(a, None) for a, b in moved.items()}
        for b, icon in had.items():
            self.d.pop(b, None)
            if icon is not None:
                self.d[b] = icon

    def clear(self):
        self.d.clear()
        self.stale.clear()


class PhotoHub(QtCore.QObject):
    """Tells every tab that photos look different now: an edit was saved, or a filter tag or
    saved white balance changed. looksChanged carries the photos' paths, or None for all.
    Also that the program's own colours changed: skinChanged."""
    looksChanged = QtCore.Signal(object)
    skinChanged = QtCore.Signal()                # after another skin was chosen (skins.py)


_HUB = None


def photo_hub():
    global _HUB
    if _HUB is None:
        _HUB = PhotoHub()
    return _HUB


class ThumbLoader(QtCore.QObject):
    """Loads a tab's thumbnails in the background. A photo with an infrared picture that
    hasn't been made yet shows the camera's picture first. cache: the tab's ThumbCache.
    ready(path, QImage) for each picture; again() when some shown ones are out of date (the
    tab then asks for the visible ones with want())."""

    ready = QtCore.Signal(str, object)
    again = QtCore.Signal()
    _done = QtCore.Signal(str, object, int, bool)

    def __init__(self, cache, workers=2, newest_first=True, name="thumbs"):
        super().__init__()
        self.cache, self.name, self.n = cache, name, workers
        self.scale = 1                 # how many times the usual size
        self.order = -1 if newest_first else 1
        self.q = queue.PriorityQueue()
        self.count = 0
        self.others = {}               # path -> other files of the same photo
        self.pending = {}              # path -> which version of it is being made
        self.version = {}
        self.threads = []
        self.closed = False
        self.dir = core.data_dir() / "thumbs"
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            core.alog(f"No thumbnail cache ({e})", "warning")
            self.dir = None
        self._done.connect(self._on_done)
        photo_hub().looksChanged.connect(self.changed)

    def want(self, path, others=()):
        """Make this photo's thumbnail unless there is an up-to-date one."""
        if path in self.pending:
            return
        fresh = path not in self.cache
        if not fresh and path not in self.cache.stale:
            self.cache.touch(path)
            return
        self.others[path] = tuple(str(o) for o in others if o)
        v = self.pending[path] = self.version.get(path, 0)
        self._put(0 if fresh else 1, path, v)
        while len(self.threads) < self.n:
            t = threading.Thread(target=self._work, daemon=True, name=f"{self.name}-{len(self.threads)}")
            self.threads.append(t)
            t.start()

    def set_scale(self, scale):
        """Make them this many times the usual size from now on."""
        if scale != self.scale:
            self.scale = scale
            self.cache.clear()
            for p in self.pending:                     # those are made again after this
                self.version[p] = self.version.get(p, 0) + 1

    def _put(self, stage, path, v):
        self.count += 1
        self.q.put((stage, self.order * self.count, path, v))

    def changed(self, paths):
        """These photos (None: all) look different now."""
        same = lambda p: os.path.normcase(os.path.abspath(str(p)))
        names = None if paths is None else {same(p) for p in paths}
        hit = [p for p in {*self.cache.d, *self.pending}
               if names is None or names & {same(f) for f in (p, *self.others.get(p, ()))}]
        for p in hit:
            self.version[p] = self.version.get(p, 0) + 1
            if p in self.cache:
                self.cache.stale.add(p)
        if hit:
            self.again.emit()

    def _work(self):
        from . import ir_thumbs as IT
        from . import review_util as RU
        while True:
            stage, _n, path, v = self.q.get()
            if self.closed or stage < 0:
                return
            try:
                got = IT.recipe(path, self.others.get(path, ()))
                more = () if self.scale == 1 else (self.scale,)
                rgb, last = None, True
                if got is not None:
                    try:
                        rgb = IT.cached(got, self.dir, *more) if stage == 0 else IT.thumbnail(got, self.dir, *more)
                        last = rgb is not None
                    except Exception as e:                    # the camera's picture is better than none
                        core.alog(f"No infrared thumbnail of {path}: {e}", "warning")
                if rgb is None:
                    rgb = RU.thumbnail(path, self.dir, *more)
                img = np_to_qimage(rgb)
            except Exception as e:
                core.alog(f"Thumbnail failed for {path}: {e}", "warning")
                img, last = None, True
            try:
                self._done.emit(path, img, v, last)
            except RuntimeError:                              # the program is closing
                return
            if not last:                                      # only now: another worker may be quick, and the
                self._put(1, path, v)                         # camera's picture mustn't replace the infrared one

    def _on_done(self, path, img, v, last):
        now = v == self.version.get(path, 0)
        if last:
            self.pending.pop(path, None)
        if img is not None and (now or path not in self.cache):
            self.ready.emit(path, img)
        if last and now:
            self.cache.stale.discard(path)
        elif last:
            if path in self.cache:
                self.cache.stale.add(path)
            self.again.emit()                                 # changed again while it was being made

    def close(self):
        self.closed = True
        for _t in self.threads:
            self.q.put((-1, 0, "", 0))


class GridDelegate(QtWidgets.QStyledItemDelegate):
    """Photos in a grid: a selected one gets a gold frame, its colours stay as they are."""

    def sizeHint(self, option, index):
        return self.parent().gridSize()

    def paint(self, p, option, index):
        opt = QtWidgets.QStyleOptionViewItem(option)
        on = bool(opt.state & QtWidgets.QStyle.State_Selected)
        over = bool(opt.state & QtWidgets.QStyle.State_MouseOver)
        focus = bool(opt.state & QtWidgets.QStyle.State_HasFocus)
        if on or over or focus:
            p.save()
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            r = QtCore.QRectF(opt.rect).adjusted(2, 2, -2, -2)
            p.setPen(QtGui.QPen(QtGui.QColor(COLORS["accent"] if on else COLORS["track"]), 2 if on else 1)
                     if on or focus else Qt.NoPen)
            p.setBrush(QtGui.QColor(COLORS["field"] if on else COLORS["panel"]))
            p.drawRoundedRect(r, 6, 6)
            p.restore()
        opt.state &= ~(QtWidgets.QStyle.State_Selected | QtWidgets.QStyle.State_MouseOver
                       | QtWidgets.QStyle.State_HasFocus)
        opt.rect = opt.rect.adjusted(6, 7, -6, -4)
        super().paint(p, opt, index)


def photo_grid(size):
    """The thumbnail grid of the Library and Review tabs."""
    g = QtWidgets.QListWidget()
    g.setObjectName("photoGrid")
    g.setViewMode(QtWidgets.QListView.IconMode)
    g.setIconSize(size)
    g.setGridSize(QtCore.QSize(size.width() + 20, size.height() + 54))
    g.setResizeMode(QtWidgets.QListView.Adjust)
    g.setMovement(QtWidgets.QListView.Static)
    g.setUniformItemSizes(True)
    g.setWordWrap(True)
    g.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
    g.setItemDelegate(GridDelegate(g))
    return g


def bar(*rows, name="strip"):
    """A strip across the top of a tab: each row a list of widgets (None = stretch, a
    number = space)."""
    w = QtWidgets.QWidget()
    w.setObjectName(name)
    w.setAttribute(Qt.WA_StyledBackground, True)
    lay = QtWidgets.QVBoxLayout(w)
    lay.setContentsMargins(16, 10, 16, 10)
    lay.setSpacing(8)
    for row in rows:
        if isinstance(row, QtWidgets.QWidget):
            lay.addWidget(row)
            continue
        if None not in row and sum(isinstance(x, ElideLabel) for x in row) <= 1:
            h = WrapBar((0, 0, 0, 0), 12)             # breaks into more rows in a narrow window
            for x in row:
                if not isinstance(x, int):
                    h.addWidget(x, 1 if isinstance(x, ElideLabel) else 0)
            lay.addWidget(h)
            continue
        h = QtWidgets.QHBoxLayout()
        h.setSpacing(8)
        for x in row:
            if x is None:
                h.addStretch(1)
            elif isinstance(x, int):
                h.addSpacing(x)
            else:
                h.addWidget(x, 1 if isinstance(x, ElideLabel) else 0)
        lay.addLayout(h)
    return w


def scrolled(widget, horizontal=True):
    """`widget` inside a scroll area that grows with it (scrollbars appear only when
    the space is smaller than the widget needs)."""
    area = QtWidgets.QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QtWidgets.QFrame.NoFrame)
    if not horizontal:
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setWidget(widget)
    return area


def splitter(orientation, key, default_sizes, *widgets):
    """A splitter whose sizes are remembered under `key`; handles are easy to grab."""
    s = QtWidgets.QSplitter(orientation)
    s.setHandleWidth(7)
    s.setChildrenCollapsible(False)
    for w in widgets:
        s.addWidget(w)
    sizes = core.load_state().get(key)
    s.setSizes(sizes if isinstance(sizes, list) and len(sizes) == len(widgets) else default_sizes)
    s.splitterMoved.connect(lambda *_: core.save_state({key: s.sizes()}))
    return s


class FileList(QtWidgets.QListWidget):
    """Picked files; accepts files and folders dropped from the file manager."""
    dropped = QtCore.Signal(list)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.setMinimumHeight(90)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.dropped.emit(paths)
            e.acceptProposedAction()


class ScaledImage(QtWidgets.QLabel):
    """A picture that fits its space and never stops the space from shrinking
    (a plain QLabel with a pixmap insists on the pixmap's size)."""

    def __init__(self, min_h=120):
        super().__init__()
        self._pm = None
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(80, min_h)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._fit)

    def set_image(self, pm):
        self._pm = pm
        self._fit()

    def clear(self):
        self._pm = None
        super().clear()

    def _fit(self):
        if self._pm is None or self._pm.isNull():
            return
        super().setPixmap(self._pm.scaled(max(1, self.width()), max(1, self.height()), Qt.KeepAspectRatio,
                                          Qt.SmoothTransformation))

    def resizeEvent(self, e):
        self._timer.start()                     # rescale when resizing pauses
        super().resizeEvent(e)
