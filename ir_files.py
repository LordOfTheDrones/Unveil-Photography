"""Reading and writing pictures with OpenCV, whatever letters their folder has in it.

On Windows cv2.imread and cv2.imwrite can't handle names with letters outside plain English
(C:\\Users\\Jose with an accent, for example): they find no file, or write one with a garbled
name. For those paths the file is read and written here, and OpenCV only decodes and encodes."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def read_picture(path, flags=cv2.IMREAD_COLOR):
    """As cv2.imread: the picture (BGR), or None if it can't be read."""
    path = Path(path)
    if str(path).isascii():
        return cv2.imread(str(path), flags)
    try:
        data = np.fromfile(str(path), np.uint8)
        return cv2.imdecode(data, flags) if data.size else None
    except (OSError, cv2.error):
        return None


def write_picture(path, bgr, options=()):
    """As cv2.imwrite: True if the picture was written; the ending of the name says how."""
    path = Path(path)
    if str(path).isascii():
        return bool(cv2.imwrite(str(path), bgr, list(options)))
    ok, data = cv2.imencode(path.suffix, bgr, list(options))
    if ok:
        try:
            data.tofile(str(path))
        except OSError:
            return False
    return bool(ok)
