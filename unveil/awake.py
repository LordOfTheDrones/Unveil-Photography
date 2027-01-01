"""Keep the screen on while something plays, or the computer awake while it works (no GUI). Does nothing where that isn't possible."""
from __future__ import annotations

import os
import sys

from . import core

_BUS = "unveil-awake"
_STATE = {"on": "", "call": None}
_WHY = {}                                     # what asked for it -> whether the screen has to stay on too


def keep(on, why="Slideshow", screen=True):
    """Stop the computer from going to sleep by itself (True), or allow it again (False). screen: the screen
    doesn't go dark or lock either. Each reason (why) is asked for and let go on its own.
    Call it from the window's thread: Windows remembers the choice per thread."""
    if on:
        _WHY[why] = screen
    else:
        _WHY.pop(why, None)
    on = "screen" if any(_WHY.values()) else "computer" if _WHY else ""
    if on == _STATE["on"]:
        return
    was, _STATE["on"] = _STATE["on"], on
    try:
        if os.name == "nt":
            _windows(on)
        elif sys.platform.startswith("linux"):
            if was:                                  # (the request says why: ask again)
                _linux("")
            if on:
                _linux(on)
    except Exception as e:
        core.alog(f"Couldn't {'keep the computer awake' if on else 'let the computer sleep again'}: {e}", "warning")


def _windows(on):
    import ctypes
    # ES_CONTINUOUS, and with it ES_SYSTEM_REQUIRED, for the screen also ES_DISPLAY_REQUIRED
    flags = 0x80000000 | {"screen": 0x1 | 0x2, "computer": 0x1}.get(on, 0)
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
        m.setArguments([core.APP_NAME, ", ".join(_WHY)])
        _STATE["call"] = bus.asyncCall(m)
    else:
        _STATE["call"] = None
        QtDBus.QDBusConnection.disconnectFromBus(_BUS)
