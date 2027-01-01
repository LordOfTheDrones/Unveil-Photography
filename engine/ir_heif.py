"""HEIC and HIF photos (phones, and cameras by Canon, Sony, Nikon and Fujifilm) as ordinary pictures:
upright, in sRGB.

The files are decoded by pillow-heif (BSD-3-Clause), whose packages hold libheif and libde265
(LGPL-3.0) and x265 (GPL-2.0 or later). It is only loaded when there is such a photo.

Most phone photos are 8-bit in the wider Display P3 colours. Canon's HIF files ("HDR PQ") are 10-bit,
in the still wider BT.2020 colours, and hold brightness as an HDR screen shows it, in nits. Shown as
they are they look flat and grey. Here everything up to 60% of ordinary white (203 nits, as ITU-R
BT.2408 has it) keeps its brightness, and what is brighter, up to 1000 nits, is fitted in above it,
so that lights keep their detail. It is the same for every photo: two shots of one scene still match."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import cv2
import numpy as np

EXTS = {".heic", ".heif", ".hif"}
WHITE, BRIGHTEST, KNEE = 203.0, 1000.0, 0.6         # nits, nits, part of white
PQ, HLG = 16, 18                                    # how brightness is written (ITU-T H.273)
_XYZ = {1: ((.64, .33), (.30, .60), (.15, .06)),    # the corners of each colour space, by its H.273 number
        9: ((.708, .292), (.170, .797), (.131, .046)),
        12: ((.680, .320), (.265, .690), (.150, .060))}
_D65 = (.3127, .3290)


def is_heif(path):
    return Path(path).suffix.lower() in EXTS


def library():
    """pillow_heif. ValueError, with what to do about it, if it isn't there."""
    try:
        import pillow_heif
        return pillow_heif
    except ImportError as e:
        if hasattr(sys, "getandroidapilevel"):
            raise ValueError("Unveil on the phone can't open HEIC and HIF photos yet") from e
        how = "run Install_Unveil.bat again" if sys.platform == "win32" else "run install.sh again"
        raise ValueError(f"HEIC and HIF photos need a library that isn't installed yet. To add it, {how}") from e


# ------------------------------------------------------------------ colours
def _to_xyz(corners):
    """The matrix from a colour space's linear RGB to XYZ."""
    m = np.array([[x / y, 1, (1 - x - y) / y] for x, y in corners]).T
    x, y = _D65
    return m * np.linalg.solve(m, [x / y, 1, (1 - x - y) / y])


def _profile(icc):
    """(matrix to linear sRGB, curve to linear light as a table of 65536) of a colour profile; None if
    it is sRGB, or of a kind that isn't read (the photo is then shown as it is)."""
    tags = {}
    for i in range(min(200, struct.unpack_from(">I", icc, 128)[0])):
        name, at, n = struct.unpack_from(">4sII", icc, 132 + 12 * i)
        tags[name] = icc[at:at + n]
    if not all(k in tags for k in (b"rXYZ", b"gXYZ", b"bXYZ", b"rTRC")):
        return None
    wide = np.array([struct.unpack_from(">3i", tags[k], 8) for k in (b"rXYZ", b"gXYZ", b"bXYZ")]).T / 65536
    srgb = np.array([[.43607, .38515, .14307], [.22249, .71687, .06061], [.01392, .09708, .71410]])   # (as profiles have it, D50)
    m = np.linalg.solve(srgb, wide)
    curve = _profile_curve(tags[b"rTRC"])
    if curve is None or abs(m - np.eye(3)).max() < 0.01 and abs(curve - _srgb_light()).max() < 0.01:
        return None
    return m, curve


def _profile_curve(d):
    x = np.linspace(0, 1, 65536)
    if d[:4] == b"curv":
        n = struct.unpack_from(">I", d, 8)[0]
        v = np.frombuffer(d, ">u2", n, 12).astype(np.float64)
        return x if n == 0 else x ** (v[0] / 256) if n == 1 else np.interp(x, np.linspace(0, 1, n), v / 65535)
    if d[:4] == b"para":
        kind = struct.unpack_from(">H", d, 8)[0]
        if kind > 4:
            return None
        g, a, b, c, dd, e, f = (*(v / 65536 for v in struct.unpack_from(f">{(1, 3, 4, 5, 7)[kind]}i", d, 12)), *[0.0] * 6)[:7]
        if kind == 0:
            return x ** g
        if kind in (1, 2):                              # (here the 4th number is added to both parts)
            return np.where(x >= -b / a, np.maximum(a * x + b, 0) ** g, 0) + (c if kind == 2 else 0)
        return np.where(x >= dd, np.maximum(a * x + b, 0) ** g + e, c * x + f)
    return None


def _srgb_light():
    x = np.linspace(0, 1, 65536)
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def _pq_light():
    """Of white (1.0 = WHITE nits), from PQ (SMPTE ST 2084)."""
    m1, m2, c1, c2, c3 = 2610 / 16384, 2523 / 32, 3424 / 4096, 2413 / 128, 2392 / 128
    p = np.linspace(0, 1, 65536) ** (1 / m2)
    return (np.maximum(p - c1, 0) / (c2 - c3 * p)) ** (1 / m1) * 10000 / WHITE


def _hlg_light():
    """The light of the scene, 0..1, from HLG (ITU-R BT.2100)."""
    a, b, c = 0.17883277, 0.28466892, 0.55991073
    x = np.linspace(0, 1, 65536)
    return np.where(x <= 0.5, x * x / 3, (np.exp((x - c) / a) + b) / 12)


def _fit_highlights(rgb):
    """Brightness above KNEE goes into what is left below white, in place. Judged by a pixel's strongest
    colour, and all three change alike, so that no hue does."""
    top = rgb.max(-1)
    hit = top > KNEE
    if hit.any():
        t, most = (top[hit] - KNEE) / (1 - KNEE), (BRIGHTEST / WHITE - KNEE) / (1 - KNEE)
        rgb[hit] *= ((KNEE + (1 - KNEE) * t * (1 + t / most ** 2) / (1 + t)) / top[hit])[:, None]


def to_srgb(img, info):
    """A decoded picture (RGB, uint8, or uint16 over the whole range) in sRGB. uint8 stays uint8 where
    nothing has to change, and is uint16 otherwise."""
    nclx = info.get("nclx_profile") or {}
    how, corners = nclx.get("transfer_characteristics"), _XYZ.get(nclx.get("color_primaries"))
    hdr = how in (PQ, HLG)
    if hdr:
        light = _pq_light() if how == PQ else _hlg_light()
        m = np.linalg.solve(_to_xyz(_XYZ[1]), _to_xyz(corners or _XYZ[9]))
    else:
        got = None
        if info.get("icc_profile"):
            try:
                got = _profile(info["icc_profile"])
            except (struct.error, ValueError, ZeroDivisionError, np.linalg.LinAlgError):
                pass
        elif corners and corners is not _XYZ[1]:
            got = np.linalg.solve(_to_xyz(_XYZ[1]), _to_xyz(corners)), _srgb_light()
        if got is None:
            return img
        m, light = got
    import ir_hotpixel_fix as H
    light = light.astype(np.float32)
    if img.dtype == np.uint8:
        light = light[::257].copy()
    x = np.linspace(0, 1, 65536)
    curve = (np.where(x <= 0.0031308, x * 12.92, 1.055 * x ** (1 / 2.4) - 0.055) * 65535 + 0.5).astype(np.uint16)
    out = np.empty(img.shape, np.uint16)

    def strip(a, b):
        v = np.ascontiguousarray(img[a:b])
        v = cv2.LUT(v, light.reshape(1, -1)) if v.dtype == np.uint8 else H.look_up(v, light)
        if how == HLG:                               # as a screen of 1000 nits shows it
            grey = v @ np.float32((.2627, .6780, .0593))
            v = v * (np.maximum(grey, 1e-6) ** 0.2 * (BRIGHTEST / WHITE))[..., None]
        v = H.compress_gamut(cv2.transform(v, m.astype(np.float32)))
        if hdr:
            _fit_highlights(v)
        out[a:b] = H.look_up((np.clip(v, 0, 1) * 65535 + 0.5).astype(np.uint16), curve)
    H.in_strips(strip, img.shape[0])
    return out


# ------------------------------------------------------------------ reading
def _pixels(im):
    """An image of pillow_heif as RGB, uint8 or uint16 over the whole range."""
    a = np.asarray(im)
    if a.ndim == 2:
        a = a[..., None]
    a = a[..., :1].repeat(3, 2) if a.shape[2] < 3 else a[..., :3]
    if a.dtype != np.uint8:                          # 10 or 12 bits, moved up to the top of 16
        import ir_hotpixel_fix as H
        bits = min(16, max(9, int(im.info.get("bit_depth") or 10)))
        step = 1 << (16 - bits)
        full = np.minimum(np.round(np.arange(65536) // step * (65535 / ((1 << bits) - 1))), 65535).astype(np.uint16)
        a = H.look_up(np.ascontiguousarray(a), full)
    return np.ascontiguousarray(a)


def _small_copy(im, long_side):
    """The smallest picture kept beside the photo that is still large enough and shows all of it, or None.
    Not every one can be read (Sony's can't): then the photo itself has to be."""
    w, h = im.size
    for i, side in sorted(enumerate(im.info.get("thumbnails") or []), key=lambda t: t[1]):
        if side < 0.9 * long_side:
            continue
        try:
            t = im.get_thumbnail(i)
            px = _pixels(t)
        except Exception:
            continue
        th, tw = px.shape[:2]
        # (Canon's are 320 x 214 for a 3:2 photo; one with black bars is further off than that)
        if (tw > th) == (w > h) and abs(tw / th / (w / h) - 1) < 0.02:
            return to_srgb(px, {**im.info, **t.info})
    return None


def load(path, long_side=None):
    """(upright sRGB picture, uint8 or uint16; {"hdr": True for an HDR photo, "bits"}). long_side: at least
    about this large is enough, so a smaller copy in the file may be used (much quicker)."""
    P = library()
    try:
        heif = P.open_heif(str(path), convert_hdr_to_8bit=False)
        im = heif[heif.primary_index]
        info = {"hdr": (im.info.get("nclx_profile") or {}).get("transfer_characteristics") in (PQ, HLG),
                "bits": int(im.info.get("bit_depth") or 8)}
        part = long_side / max(im.size) if long_side else 1
        small = _small_copy(im, long_side) if part < 1 else None
        if small is not None:
            return small, info
        px = _pixels(im)
        if part < 1:                                 # (fewer pixels to work out the colours of)
            h, w = px.shape[:2]
            px = cv2.resize(px, (max(1, round(w * part)), max(1, round(h * part))), interpolation=cv2.INTER_AREA)
        return to_srgb(px, im.info), info
    except (OSError, MemoryError):
        raise
    except Exception as e:
        raise ValueError(f"can't read {Path(path).name}: {e}") from e
