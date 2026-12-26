"""Reading and writing pictures with OpenCV, whatever letters their folder has in it, and
saying in plain words why a file couldn't be used; and Unveil's own small files (settings, tags,
edits), which must survive a crash or a full disk.

On Windows cv2.imread and cv2.imwrite can't handle names with letters outside plain English
(C:\\Users\\Jose with an accent, for example): they find no file, or write one with a garbled
name. For those paths the file is read and written here, and OpenCV only decodes and encodes."""
from __future__ import annotations

import errno
import json
import os
import shutil
import time
from pathlib import Path

import cv2
import numpy as np


def read_picture(path, flags=cv2.IMREAD_COLOR):
    """As cv2.imread: the picture (BGR), or None if it can't be read."""
    path = Path(path)
    try:
        if str(path).isascii():
            return cv2.imread(str(path), flags)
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


def patiently(read, tries=5, wait=0.05):
    """read(), tried again for a moment while Windows says no: a virus scanner or another program
    often holds a file that has just been written."""
    for left in range(tries - 1, -1, -1):
        try:
            return read()
        except PermissionError:
            if not left:
                raise
            time.sleep(wait)


def write_failed(path):
    """The error to raise when a picture couldn't be written: OpenCV doesn't say why."""
    path = Path(path)
    try:
        if shutil.disk_usage(path.parent).free < 1 << 20:
            return OSError(errno.ENOSPC, "the disk is full")
    except OSError:
        pass
    return OSError(f"could not write {path}")


def jpeg_cut_off(path):
    """True if a JPEG stops before its end, as after a broken copy: the rest of it is grey."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return False
    if data[:2] != b"\xff\xd8":
        return False
    at = 2
    while at + 4 <= len(data) and data[at] == 0xFF:
        marker = data[at + 1]
        if marker == 0xFF:                       # padding between two parts
            at += 1
            continue
        at += 2 + int.from_bytes(data[at + 2:at + 4], "big")
        if marker == 0xDA:                       # the picture itself starts here, and ends with FF D9
            return data.find(b"\xff\xd9", at) < 0
    return at >= len(data)


# What the libraries that read photos say about a file that is damaged, cut off or something else.
_DAMAGED = ("truncated", "broken data stream", "decoder error", "data error", "input/output error",
            "cannot identify image", "as a video", "cannot open video", "no readable frames", "unsupported file format", "file format or not raw", "corrupt")


def plain_reason(err, path=None):
    """Why a file couldn't be read or written, in words that help: what a library reports
    ("b'Input/output error'") says nothing. Anything unknown is passed on as it is."""
    number = getattr(err, "errno", None)
    text = str(err).strip()
    low = text.lower()
    path = Path(path) if path else None
    if isinstance(err, MemoryError) or "insufficient memory" in low:
        return "there isn't enough memory for it"
    if isinstance(err, cv2.error):
        return "the picture can't be worked with (it may be damaged or very small)"
    if number == errno.EPIPE:
        return "the program doing the work stopped halfway"
    if number == errno.ENOSPC:
        return "the disk is full"
    if "exceeds limit" in low or "decompression bomb" in low:
        return "the picture is too large"
    if path is not None and path.is_dir():
        return "it is a folder, not a photo"
    if isinstance(err, FileNotFoundError):
        return "the file or its folder isn't there any more"
    if isinstance(err, PermissionError):
        return "there is no permission, or another program is using it"
    if any(word in low for word in _DAMAGED):
        try:
            if path is not None and not path.exists():
                return "the file isn't there any more"
            if path is not None and path.stat().st_size == 0:
                return "the file is empty"
        except OSError:
            pass
        return "the file is damaged, or isn't a kind Unveil can read"
    return text or type(err).__name__


def cant_open(err, path):
    """The error to raise when one of several photos can't be used: it says which one and why."""
    return ValueError(f"couldn't open {Path(path).name}: {plain_reason(err, path)}")


# ================================================================ settings, tags, edits (JSON)
def write_text(path, text):
    """Write a small file completely or not at all: a crash or a full disk leaves the old one.
    So does a power cut: without the fsync, Windows can leave a file of the right size with nothing in it."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:                              # some network drives can't
            pass
    os.replace(tmp, path)


def write_json(path, data, indent=1):
    """write_text for data."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text(path, json.dumps(data, indent=indent))


def read_json(path, kind=dict, log=None):
    """What write_json wrote, or an empty `kind` when there is no such file or it is damaged.
    A damaged file is kept as name.bad, as the next save would write over it."""
    path = Path(path)
    for wait in (0.05, 0.2, 0):
        try:
            text = path.read_bytes().decode("utf-8")
            break
        except FileNotFoundError:
            return kind()
        except UnicodeDecodeError:
            text = ""
            break
        except OSError:                              # in use by a virus scanner or a backup: try again
            time.sleep(wait)
    else:
        text = ""
    try:
        data = json.loads(text)
        if isinstance(data, kind):
            return data
    except ValueError:
        pass
    set_aside(path, log)
    return kind()


def set_aside(path, log=None):
    """Give a damaged file another name (.bad), so that it is out of the way but not lost."""
    path = Path(path)
    bad = path.with_name(path.name + ".bad")
    try:
        os.replace(path, bad)
    except OSError:
        return None
    if log:
        log(f"{path} is damaged: starting afresh, the old file is kept as {bad.name}", "warning")
    return bad
