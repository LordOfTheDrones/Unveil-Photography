"""Stands in for the rawpy library, which has no Android build: the parts of it that Unveil's engine
uses, read through LibRaw (cpp/unveil_raw.cpp). Names and meanings are rawpy's."""
import ctypes as ct
import os
from types import SimpleNamespace

import numpy as np

_lib = None


class LibRawError(Exception):
    pass


class _Info(ct.Structure):
    _fields_ = [(n, ct.c_int) for n in ("raw_width", "raw_height", "row_length", "top", "left", "height", "width", "flip")] + [
        ("filters", ct.c_uint), ("white", ct.c_int), ("black", ct.c_int * 4), ("as_shot", ct.c_float * 4),
        ("daylight", ct.c_float * 4), ("cam_xyz", ct.c_float * 12), ("colours", ct.c_char * 8), ("pattern", ct.c_ubyte * 36)]


def _library():
    global _lib
    if _lib is None:
        lib = ct.CDLL(os.environ.get("UNVEIL_RAW_LIB", "libunveil_raw.so"))
        lib.unveil_raw_open.restype = ct.c_void_p
        lib.unveil_raw_open.argtypes = [ct.c_char_p, ct.c_char_p, ct.c_int]
        lib.unveil_raw_info.argtypes = [ct.c_void_p, ct.POINTER(_Info)]
        lib.unveil_raw_info.restype = None
        lib.unveil_raw_mosaic.restype = ct.POINTER(ct.c_ushort)
        lib.unveil_raw_mosaic.argtypes = [ct.c_void_p]
        lib.unveil_raw_close.argtypes = [ct.c_void_p]
        lib.unveil_raw_close.restype = None
        _lib = lib
    return _lib


class RawPy:
    def __init__(self, path):
        lib, why = _library(), ct.create_string_buffer(200)
        self._h = lib.unveil_raw_open(os.fsencode(path), why, len(why))
        if not self._h:
            raise LibRawError(why.value.decode("utf-8", "replace"))
        i = self._i = _Info()
        lib.unveil_raw_info(self._h, ct.byref(i))
        px = lib.unveil_raw_mosaic(self._h)
        if not px:
            self.close()
            raise LibRawError("this kind of RAW file has no colour mosaic, and can't be read yet")
        # a copy: arrays taken from it must outlive close()
        self.raw_image = np.ctypeslib.as_array(px, (i.raw_height, i.row_length))[:, :i.raw_width].copy()
        self._seen = (slice(i.top, i.top + i.height), slice(i.left, i.left + i.width))
        self.sizes = SimpleNamespace(raw_height=i.raw_height, raw_width=i.raw_width, height=i.height, width=i.width,
                                     top_margin=i.top, left_margin=i.left, flip=i.flip)
        self.color_desc = i.colours
        self.black_level_per_channel = list(i.black)
        self.white_level = i.white
        self.camera_whitebalance = list(i.as_shot)
        self.daylight_whitebalance = list(i.daylight)
        self.rgb_xyz_matrix = np.array(i.cam_xyz, np.float32).reshape(4, 3)
        p = np.array(i.pattern, np.uint8).reshape(6, 6)
        two = p[:2, :2]
        self.raw_pattern = two if (np.tile(two, (3, 3)) == p).all() else p
        self.close()                             # everything needed has been copied

    @property
    def raw_image_visible(self):
        return self.raw_image[self._seen]

    @property
    def raw_colors(self):
        p, (h, w) = self.raw_pattern, self.raw_image.shape
        return np.tile(p, (-(-h // len(p)), -(-w // len(p))))[:h, :w]

    @property
    def raw_colors_visible(self):
        return self.raw_colors[self._seen]

    def close(self):
        if self._h:
            _library().unveil_raw_close(self._h)
            self._h = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def imread(path):
    return RawPy(path)
