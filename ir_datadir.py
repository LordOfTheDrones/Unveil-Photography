"""Where Unveil keeps its data. On its own, so that it is known before numpy and OpenCV load."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def app_data_dir():
    """Where settings, logs and learned speeds live:
    Windows %APPDATA%\\IR Hotpixel Cleaner, Linux ~/.config/ir-hotpixel-cleaner
    (or $XDG_CONFIG_HOME), macOS ~/Library/Application Support/IR Hotpixel Cleaner."""
    if os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "IR Hotpixel Cleaner"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "IR Hotpixel Cleaner"
    if sys.platform.startswith("linux"):
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        return Path(base) / "ir-hotpixel-cleaner"
    return Path.home() / "IR Hotpixel Cleaner"
