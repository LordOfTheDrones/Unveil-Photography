"""The photo on the whole screen, brighter than white where it is HDR. Ordinary windows can't
show that, so this is a Qt Quick window that asks for an HDR surface; on a screen that has
none it shows the photo as usual and says so."""
from __future__ import annotations

import sys
import time

import numpy as np
from PySide6 import QtCore, QtGui, QtQml, QtQuick

import ir_hdr as HD

from . import shortcuts as SC
from .widgets import key_text

Qt = QtCore.Qt
NO_HDR = "This screen isn't showing HDR, so this is the ordinary photo.\n" + (
    "If the screen can do it, switch it on in Windows: Settings > System > Display > HDR." if sys.platform == "win32"
    else "Save the photo as JPEG and open it on a phone or computer with an HDR screen.")

_QML = b"""
import QtQuick
Rectangle {
    id: root
    color: "black"
    property string picture: ""
    property string note: ""
    property real ink: 1
    onNoteChanged: fade.restart()
    Image { anchors.fill: parent; fillMode: Image.PreserveAspectFit; cache: false
            mipmap: true                    // or Qt puts a small photo in a texture that stops at white
            source: root.picture }
    Rectangle {
        id: box
        visible: root.note !== ""
        anchors { bottom: parent.bottom; bottomMargin: 28; horizontalCenter: parent.horizontalCenter }
        width: label.implicitWidth + 32; height: label.implicitHeight + 20; radius: 6
        color: Qt.rgba(0, 0, 0, 0.7)
        Text {
            id: label
            anchors.centerIn: parent
            horizontalAlignment: Text.AlignHCenter
            text: root.note
            font.pixelSize: 15
            color: Qt.rgba(root.ink, root.ink, root.ink, 1)
        }
        SequentialAnimation {
            id: fade
            PropertyAction { target: box; property: "opacity"; value: 1 }
            PauseAnimation { duration: 5000 }
            NumberAnimation { target: box; property: "opacity"; to: 0; duration: 700 }
        }
    }
}
"""


# ---- how bright white is. On Windows an HDR surface counts in units of 80 nits, and
# "SDR content brightness" says how bright ordinary programs' white is.
def white_level(hwnd=0, user32=None):
    """The value that looks as bright as ordinary white on an HDR surface."""
    if sys.platform == "darwin":
        return 1.0
    if user32 is None and sys.platform != "win32":
        return 203 / 80                              # the usual white of HDR video
    try:
        level = _windows_white(hwnd, user32)
    except Exception:
        level = None
    return level or 203 / 80


def _windows_white(hwnd, user32=None):
    import ctypes as ct

    class Header(ct.Structure):
        _fields_ = [("type", ct.c_uint32), ("size", ct.c_uint32), ("adapter", ct.c_uint32 * 2), ("id", ct.c_uint32)]

    class Source(ct.Structure):
        _fields_ = [("header", Header), ("name", ct.c_uint16 * 32)]

    class White(ct.Structure):
        _fields_ = [("header", Header), ("level", ct.c_uint32)]

    class Monitor(ct.Structure):
        _fields_ = [("size", ct.c_uint32), ("rects", ct.c_int32 * 8), ("flags", ct.c_uint32), ("name", ct.c_uint16 * 32)]
    if user32 is None:
        user32 = ct.WinDLL("user32")
    user32.MonitorFromWindow.restype = ct.c_void_p
    mon = Monitor(size=ct.sizeof(Monitor))
    user32.GetMonitorInfoW(ct.c_void_p(user32.MonitorFromWindow(ct.c_void_p(int(hwnd)), 2)), ct.byref(mon))
    n_paths, n_modes = ct.c_uint32(), ct.c_uint32()
    if user32.GetDisplayConfigBufferSizes(2, ct.byref(n_paths), ct.byref(n_modes)):      # 2: screens in use
        return None
    paths, modes = (ct.c_uint32 * (18 * n_paths.value))(), (ct.c_uint64 * (8 * n_modes.value))()
    if user32.QueryDisplayConfig(2, ct.byref(n_paths), paths, ct.byref(n_modes), modes, None):
        return None
    first = None
    for i in range(n_paths.value):
        p = paths[i * 18:i * 18 + 18]                # source: adapter, id...; target from the sixth: adapter, id...
        src = Source(Header(1, ct.sizeof(Source), (ct.c_uint32 * 2)(*p[0:2]), p[2]))
        white = White(Header(11, ct.sizeof(White), (ct.c_uint32 * 2)(*p[5:7]), p[7]))
        if user32.DisplayConfigGetDeviceInfo(ct.byref(white)) or not white.level:
            continue
        if not user32.DisplayConfigGetDeviceInfo(ct.byref(src)) and list(src.name) == list(mon.name):
            return white.level / 1000
        first = first or white.level / 1000
    return first


# ---- the picture
def to_image(final, gain=None, white=None):
    """A finished photo (RGB float32, 0..1) as a QImage: with white given, as light for an HDR
    surface (gain: its stops, or None for the ordinary photo); otherwise for an ordinary one."""
    h, w = final.shape[:2]
    if white is None:
        a = np.full((h, w, 4), 255, np.uint8)
        a[..., :3] = np.clip(final, 0, 1) * 255 + 0.5
        return QtGui.QImage(a.data, w, h, w * 4, QtGui.QImage.Format_RGBA8888).copy()
    a = np.ones((h, w, 4), np.float16)
    a[..., :3] = HD.linear(final, gain if gain is not None else np.zeros((h, w), np.float32)) * white
    return QtGui.QImage(a.data, w, h, w * 8, QtGui.QImage.Format_RGBA16FPx4).copy()


class _Pictures(QtQuick.QQuickImageProvider):
    def __init__(self):
        super().__init__(QtQml.QQmlImageProviderBase.ImageType.Image)
        self.img = QtGui.QImage()

    def requestImage(self, _id, _size, _wanted):
        return self.img


class HdrView(QtQuick.QQuickView):
    """final, gain: the photo as large as it is shown, and its stops at that size."""

    closed = QtCore.Signal()
    keys_place = "hdr"                               # its shortcuts, in shortcuts.py

    def __init__(self, final, gain, screen=None):
        self.pictures = _Pictures()
        self.engine_ = QtQml.QQmlEngine()
        self.engine_.addImageProvider("photo", self.pictures)
        super().__init__(self.engine_, None)
        self.final, self.gain = final, gain
        self.hdr = None                              # whether the screen shows HDR; None: not known yet
        self.with_gain, self._n = True, 0
        self.setProperty("_qt_sg_hdr_format", "scrgb")          # (what QSG_RHI_HDR sets, for this window only)
        self.setColor(QtGui.QColor("black"))
        self.setTitle("HDR view")
        part = QtQml.QQmlComponent(self.engine_, self)
        part.setData(_QML, QtCore.QUrl())
        self.page = part.create()
        if self.page is None:
            raise RuntimeError(part.errorString().strip())
        self.setContent(QtCore.QUrl(), part, self.page)
        self.setResizeMode(QtQuick.QQuickView.SizeRootObjectToView)
        if screen is not None:
            self.setScreen(screen)
            self.setGeometry(screen.geometry())
        self._t0 = time.monotonic()
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._look_at_screen)
        self._timer.start()

    def _look_at_screen(self):
        """The surface exists a moment after the window is shown; only then is it known what it can do."""
        chain = self.swapChain()
        ready = chain is not None and not chain.currentPixelSize().isEmpty()
        if not ready and time.monotonic() - self._t0 < 1.5:
            return
        self._timer.stop()
        self.start(ready and chain.format() == QtGui.QRhiSwapChain.Format.HDRExtendedSrgbLinear)

    def start(self, hdr, white=None):
        self.hdr = bool(hdr)
        self.white = (white or white_level(int(self.winId()))) if self.hdr else None
        if self.hdr:
            self.page.setProperty("ink", 0.7 * self.white)
        self._show()

    def _show(self):
        on = self.hdr and self.with_gain
        self.pictures.img = to_image(self.final, self.gain if on else None, self.white)
        self._n += 1
        self.page.setProperty("picture", f"image://photo/{self._n}")
        self.page.setProperty("note", NO_HDR if not self.hdr else f"{'HDR' if on else 'Without HDR'}\n{self._keys()}")

    @staticmethod
    def _keys():
        key = SC.shown("hdr.on_off")
        return (f"{key}: with and without HDR     " if key else "") + "Esc: close"

    def keyPressEvent(self, e):
        k = key_text(e)
        if k == "Esc":
            self.close()
        elif e.isAutoRepeat() or not self.run_action(SC.find(k, "hdr")):
            super().keyPressEvent(e)

    def run_action(self, action):
        """Do one of this window's shortcuts; False if it isn't one, or can't be done now."""
        if action == "hdr.close":
            self.close()
        elif action == "hdr.on_off" and self.hdr:
            self.with_gain = not self.with_gain
            self._show()
        else:
            return False
        return True

    def closeEvent(self, e):
        self._timer.stop()
        super().closeEvent(e)
        self.closed.emit()
