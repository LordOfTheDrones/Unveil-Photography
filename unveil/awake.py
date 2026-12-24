"""Keep the screen on while something plays (no GUI). Does nothing where that isn't possible."""
from __future__ import annotations

import os
import sys

from . import core

_BUS = "unveil-awake"
_STATE = {"on": False, "call": None}


def keep(on):
    """Stop the screen from going dark or locking (True), or allow it again (False).
    Call it from the window's thread: Windows remembers the choice per thread."""
    if on == _STATE["on"]:
        return
    _STATE["on"] = on
    try:
        if os.name == "nt":
            _windows(on)
        elif sys.platform.startswith("linux"):
            _linux(on)
    except Exception as e:
        core.alog(f"Couldn't {'keep the screen on' if on else 'let the screen go off again'}: {e}", "warning")


def _windows(on):
    import ctypes
    # ES_CONTINUOUS, and with it ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
    flags = 0x80000000 | (0x1 | 0x2 if on else 0)
    ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags))


def _linux(on):
    from PySide6 import QtDBus
    if on:
        # a connection of its own: the desktop drops the request when this is closed
        bus = QtDBus.QDBusConnection.connectToBus(QtDBus.QDBusConnection.SessionBus, _BUS)
        if not bus.isConnected():
            return
        m = QtDBus.QDBusMessage.createMethodCall("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver",
                                                 "org.freedesktop.ScreenSaver", "Inhibit")
        m.setArguments([core.APP_NAME, "Slideshow"])
        _STATE["call"] = bus.asyncCall(m)
    else:
        _STATE["call"] = None
        QtDBus.QDBusConnection.disconnectFromBus(_BUS)
