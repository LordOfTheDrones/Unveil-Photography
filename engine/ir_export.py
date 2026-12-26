"""What can be done to a finished photo while it is saved: another colour space with its
profile, sharpening for a screen or for paper, a watermark, and the metadata written into
the file. Nothing here is part of a photo's edit.

Photos are RGB float32, 0..1, encoded as sRGB (as Develop shows them). Needs no outside
programs: the colour profiles are made here from each space's published numbers.
"""
from __future__ import annotations

import struct
import zlib
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

import ir_color as C

# ================================================================ colour spaces
D50 = (0.9642, 1.0, 0.8249)                 # the white of ICC profiles
_D65, _D50XY = (0.3127, 0.3290), (0.3457, 0.3585)
# name in the profile, red / green / blue / white (x, y), curve ("srgb" or a power that a
# profile can hold exactly: a multiple of 1/256)
SPACES = {
    "srgb": ("sRGB", ((0.64, 0.33), (0.30, 0.60), (0.15, 0.06), _D65), "srgb"),
    "p3": ("Display P3", ((0.68, 0.32), (0.265, 0.69), (0.15, 0.06), _D65), "srgb"),
    "adobe": ("Compatible with Adobe RGB (1998)", ((0.64, 0.33), (0.21, 0.71), (0.15, 0.06), _D65), 563 / 256),
    "prophoto": ("ProPhoto RGB", ((0.7347, 0.2653), (0.1596, 0.8404), (0.0366, 0.0001), _D50XY), 461 / 256),
}
_BRADFORD = np.array([[0.8951, 0.2664, -0.1614], [-0.7502, 1.7135, 0.0367], [0.0389, -0.0685, 1.0296]])


def _xyz(xy):
    return np.array([xy[0] / xy[1], 1.0, (1 - xy[0] - xy[1]) / xy[1]])


def _adapt(white):
    """The matrix that moves colours seen under this white (XYZ) to the profiles' D50."""
    a, b = _BRADFORD @ white, _BRADFORD @ np.array(D50)
    return np.linalg.inv(_BRADFORD) @ np.diag(b / a) @ _BRADFORD


def matrix(space):
    """Linear RGB of a space -> XYZ (D50); RGB 1, 1, 1 is exactly D50."""
    r, g, b, w = SPACES[space][1]
    white = _xyz(w)
    m = np.stack([_xyz(r), _xyz(g), _xyz(b)], axis=1)
    return _adapt(white) @ (m * np.linalg.solve(m, white))


def _srgb_to_linear(x):
    return np.where(x <= 0.04045, x / 12.92, np.power((x + 0.055) / 1.055, 2.4))


_LINEAR = _srgb_to_linear(np.linspace(0, 1, 65536)).astype(np.float32)


def convert(img, space):
    """The same colours, written in another colour space (float32 RGB)."""
    img = C.to_float(np.asarray(img))
    if space == "srgb":
        return img
    m = (np.linalg.inv(matrix(space)) @ matrix("srgb")).astype(np.float32)
    curve = SPACES[space][2]
    out = np.empty_like(img)

    def band(y):
        x = np.clip(img[y:y + 256], 0, 1)
        lin = cv2.transform(_LINEAR.take((x * 65535 + 0.5).astype(np.uint16)), m)
        np.clip(lin, 0, 1, out=lin)
        if curve == "srgb":
            e = cv2.pow(lin, 1 / 2.4) * 1.055 - 0.055
            out[y:y + 256] = np.where(lin <= 0.0031308, lin * 12.92, e)
        else:
            out[y:y + 256] = cv2.pow(lin, 1 / curve)
    with ThreadPoolExecutor(4, thread_name_prefix="colour-space") as ex:
        list(ex.map(band, range(0, img.shape[0], 256)))
    return out


def icc_profile(space):
    """A small ICC profile (version 2, so old programs read it too) for a colour space."""
    name, prim, curve = SPACES[space]
    s15 = lambda v: struct.pack(">i", int(round(float(v) * 65536)))
    xyz = lambda v: b"XYZ \0\0\0\0" + b"".join(s15(x) for x in v)
    text = name.encode("ascii") + b"\0"
    m = matrix(space)
    if curve == "srgb":
        t = np.round(_srgb_to_linear(np.linspace(0, 1, 1024)) * 65535).astype(">u2").tobytes()
        trc = b"curv\0\0\0\0" + struct.pack(">I", 1024) + t
    else:
        trc = b"curv\0\0\0\0" + struct.pack(">IH", 1, round(curve * 256))
    tags = [(b"desc", b"desc\0\0\0\0" + struct.pack(">I", len(text)) + text + b"\0" * 78),
            (b"cprt", b"text\0\0\0\0No copyright, use freely\0"),
            (b"wtpt", xyz(D50)),
            (b"chad", b"sf32\0\0\0\0" + b"".join(s15(x) for x in _adapt(_xyz(prim[3])).ravel())),
            (b"rXYZ", xyz(m[:, 0])), (b"gXYZ", xyz(m[:, 1])), (b"bXYZ", xyz(m[:, 2])),
            (b"rTRC", trc), (b"gTRC", trc), (b"bTRC", trc)]
    at = 128 + 4 + 12 * len(tags)
    table, data, placed = struct.pack(">I", len(tags)), b"", {}
    for sig, d in tags:
        if d not in placed:                 # the three curves are one and the same
            placed[d] = at + len(data)
            data += d + b"\0" * (-len(d) % 4)
        table += sig + struct.pack(">II", placed[d], len(d))
    head = struct.pack(">I4sI4s4s4s6H4sI4sIIQI", at + len(data), b"\0\0\0\0", 0x02400000, b"mntr", b"RGB ", b"XYZ ",
                       2026, 1, 1, 0, 0, 0, b"acsp", 0, b"\0\0\0\0", 0, 0, 0, 0)
    head += b"".join(s15(x) for x in D50)
    return head.ljust(128, b"\0") + table + data


# ================================================================ sharpening
# for what the photo is looked at on: (radius in pixels of the saved photo, amount)
SHARPEN = {"screen": (0.6, 1.0), "glossy": (0.9, 1.1), "matte": (1.3, 1.3)}
STRENGTH = {"low": 0.55, "standard": 1.0, "high": 1.6}


def sharpen(img, target, strength="standard"):
    """Sharpen a photo that already has its final size. Works on brightness only (no
    coloured edges), leaves faint noise alone and holds back the bright and dark lines
    that sharpening draws along strong edges."""
    img = C.to_float(np.asarray(img))
    if target not in SHARPEN:
        return img
    radius, amount = SHARPEN[target]
    amount *= STRENGTH[strength]
    out = np.empty_like(img)
    h, m = img.shape[0], 16                  # (the blur reaches 7 rows)

    def band(y0):
        a, b = max(0, y0 - m), min(h, y0 + 256 + m)
        out[y0:y0 + 256] = _sharpen(img[a:b], radius, amount)[y0 - a:y0 - a + 256]
    with ThreadPoolExecutor(4, thread_name_prefix="sharpen") as ex:
        list(ex.map(band, range(0, h, 256)))
    return out


def _sharpen(img, radius, amount):
    y = C.luma(img)
    d = y - cv2.GaussianBlur(y, (0, 0), radius)
    a = np.abs(d)
    new = y + amount * d * (a / (a + 0.003))
    k = np.ones((3, 3), np.uint8)
    hi, lo = cv2.dilate(y, k), cv2.erode(y, k)
    new = np.where(new > hi, hi + (new - hi) * 0.35, np.where(new < lo, lo + (new - lo) * 0.35, new))
    return np.clip(img + (new - y)[..., None], 0, 1).astype(np.float32)


# ================================================================ watermark
POSITIONS = {"br": (1, 1), "bc": (0.5, 1), "bl": (0, 1), "c": (0.5, 0.5), "tr": (1, 0), "tc": (0.5, 0), "tl": (0, 0)}
MARGIN = 0.03                                # of the photo's short side
_FONTS = ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf", "NotoSans-Regular.ttf", "LiberationSans-Regular.ttf",
          "NotoSans[wght].ttf", "FreeSans.ttf", "msyh.ttc", "YuGothM.ttc", "malgun.ttf", "NotoSansCJK-Regular.ttc"]


def _has(font, text):
    """Whether a font can draw every letter (a missing one is drawn as the same empty box)."""
    box = font.getmask("\U0010fffe")
    box = (box.size, bytes(box))
    for ch in set(text):
        if not ch.isspace():
            m = font.getmask(ch)
            if (m.size, bytes(m)) == box:
                return False
    return True


def _font(text, size):
    """The first usual font of this computer that has all the letters."""
    from PIL import ImageFont
    first = None
    for name in _FONTS:
        try:
            f = ImageFont.truetype(name, size)
        except OSError:
            continue
        first = first or f
        if _has(f, text):
            return f
    if first is not None:
        return first
    try:
        return ImageFont.load_default(size)
    except TypeError:                        # before Pillow 10.1: one size only
        return ImageFont.load_default()


def _text_mask(text, size, max_w):
    """The text as a mask, 0..1, its letters `size` pixels high (smaller if it is too wide)."""
    from PIL import Image, ImageDraw
    size = max(6, int(round(size)))
    font = _font(text, size)
    box = font.getbbox(text)
    if box[2] - box[0] > max_w:
        size = max(6, int(size * max_w / (box[2] - box[0])))
        font = _font(text, size)
        box = font.getbbox(text)
    w, h = max(1, int(np.ceil(box[2] - box[0]))), max(1, int(np.ceil(box[3] - box[1])))
    im = Image.new("L", (w, h))
    ImageDraw.Draw(im).text((-box[0], -box[1]), text, font=font, fill=255)
    return np.asarray(im, np.float32) / 255


_LOGO = {}


def load_logo(path):
    """A picture as RGBA float32 with its colours multiplied by the opacity (kept until the file changes)."""
    from PIL import Image, ImageOps
    path = Path(path)
    key = (str(path), path.stat().st_mtime)
    if _LOGO.get("key") != key:
        with Image.open(path) as im:
            a = np.asarray(ImageOps.exif_transpose(im).convert("RGBA"), np.float32) / 255
        a = a.copy()
        a[..., :3] *= a[..., 3:]
        _LOGO.update(key=key, img=a)
    return _LOGO["img"]


def watermark(img, text="", picture="", pos="br", size=4.0, opacity=60, colour="auto"):
    """Put a text or a picture on a photo (float32 RGB, changed in place and returned).
    size: its height in percent of the photo's short side; colour of a text: "white",
    "black", or "auto" for the one that shows up better there. A text gets a soft edge of
    the other colour, so it can be read on both leaves and sky."""
    h, w = img.shape[:2]
    short = min(h, w)
    gap = int(round(MARGIN * short))
    room_w, room_h = max(1, w - 2 * gap), max(1, h - 2 * gap)
    high = max(1.0, short * float(size) / 100)
    if picture:
        logo = load_logo(picture)
        lh, lw = logo.shape[:2]
        s = min(high / lh, room_w / lw, room_h / lh)
        logo = cv2.resize(logo, (max(1, round(lw * s)), max(1, round(lh * s))),
                          interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
        alpha, paint = logo[..., 3:], logo[..., :3]
    elif text.strip():
        alpha, paint = _text_mask(text.strip(), high, room_w)[:room_h, :room_w, None], None
    else:
        return img
    mh, mw = alpha.shape[:2]
    fx, fy = POSITIONS.get(pos, POSITIONS["br"])
    x, y = max(0, round(gap + fx * (w - 2 * gap - mw))), max(0, round(gap + fy * (h - 2 * gap - mh)))
    part = img[y:y + mh, x:x + mw]
    alpha, paint = alpha[:part.shape[0], :part.shape[1]], None if paint is None else paint[:part.shape[0], :part.shape[1]]
    if paint is None:
        dark = colour == "black" or (colour == "auto" and float(C.luma(part).mean()) > 0.5)
        r = max(1.0, high * 0.06)
        n = int(np.ceil(r * 3))
        x0, y0, x1, y1 = max(0, x - n), max(0, y - n), min(w, x + mw + n), min(h, y + mh + n)
        edge = np.zeros((y1 - y0, x1 - x0), np.float32)
        edge[y - y0:y - y0 + part.shape[0], x - x0:x - x0 + part.shape[1]] = alpha[..., 0]
        edge = np.minimum(cv2.GaussianBlur(edge, (0, 0), r) * 1.2, 0.8)[..., None] * (float(opacity) / 100)
        around = img[y0:y1, x0:x1]
        around[:] = around * (1 - edge) + (edge if dark else 0.0)
        paint = alpha * (0.0 if dark else 1.0)
    o = float(opacity) / 100
    part[:] = part * (1 - alpha * o) + paint * o
    return img


# ================================================================ metadata
ASCII, SHORT, LONG, RATIONAL, UNDEFINED, BYTE = 2, 3, 4, 5, 7, 1


def _text_tag(tag, s):
    d = str(s).encode("utf-8") + b"\0"
    return tag, ASCII, len(d), d


def _ratio_tag(tag, v, most=65535):
    f = Fraction(float(v)).limit_denominator(most)
    return tag, RATIONAL, 1, struct.pack("<II", f.numerator, f.denominator)


def exif_tags(fields):
    """(main tags, exposure tags) for a file, each [(tag, type, count, bytes)], from a dict
    with any of: make, model, lens, iso, fnumber, focal, focal35, exposure, taken, author,
    copyright, colour_space."""
    f = {k: v for k, v in fields.items() if v not in (None, "", 0)}
    main, sub = [], []
    for tag, k in ((0x010F, "make"), (0x0110, "model"), (0x013B, "author"), (0x8298, "copyright")):
        if k in f:
            main.append(_text_tag(tag, f[k]))
    if not str(f.get("author", "")).isascii():        # Windows reads this one with any alphabet
        d = str(f["author"]).encode("utf-16-le") + b"\0\0"
        main.append((0x9C9D, BYTE, len(d), d))
    if "exposure" in f:
        sub.append(_ratio_tag(0x829A, f["exposure"]))
    if "fnumber" in f:
        sub.append(_ratio_tag(0x829D, f["fnumber"], 100))
    if "iso" in f:
        sub.append((0x8827, SHORT, 1, struct.pack("<H", min(65535, int(f["iso"])))))
    if "taken" in f:
        sub.append(_text_tag(0x9003, f["taken"]))
    if "focal" in f:
        sub.append(_ratio_tag(0x920A, f["focal"], 100))
    if "colour_space" in f:
        sub.append((0xA001, SHORT, 1, struct.pack("<H", 1 if f["colour_space"] == "srgb" else 65535)))
    if "focal35" in f:
        sub.append((0xA405, SHORT, 1, struct.pack("<H", min(65535, int(round(float(f["focal35"])))))))
    if "lens" in f:
        sub.append(_text_tag(0xA434, f["lens"]))
    if sub:
        sub.append((0x9000, UNDEFINED, 4, b"0231"))
    return main, sub


def exif_block(main, sub):
    """The tags as the EXIF block of a JPEG or PNG."""
    import ir_tiff
    if not main and not sub:
        return b""
    out = bytearray(b"II*\0\x08\0\0\0")
    if sub:                                  # the main list comes first, so its size is needed beforehand
        n = len(ir_tiff.pack_ifd([*main, (0x8769, LONG, 1, b"\0\0\0\0")], 8))
        main = [*main, (0x8769, LONG, 1, struct.pack("<I", 8 + n))]
    out += ir_tiff.pack_ifd(main, 8)
    if sub:
        out += ir_tiff.pack_ifd(sub, len(out))
    return bytes(out)


def embed(path, icc=b"", exif=b"", xmp=b""):
    """Add a colour profile, an EXIF block and an XMP block (ir_xmp.packet) to a JPEG or PNG file. The picture itself is
    copied as it is, not compressed again."""
    path = Path(path)
    if not icc and not exif and not xmp:
        return
    import ir_xmp
    d = path.read_bytes()
    if d[:2] == b"\xff\xd8":
        at = 2
        if d[2:4] == b"\xff\xe0":                      # stays first
            at += 2 + struct.unpack(">H", d[4:6])[0]
        parts = []
        if exif:
            parts.append((b"\xff\xe1", b"Exif\0\0" + exif))
        if xmp:
            parts.append((b"\xff\xe1", ir_xmp.jpeg_part(xmp)))
        if icc:
            parts.append((b"\xff\xe2", b"ICC_PROFILE\0\x01\x01" + icc))
        for _, p in parts:
            if len(p) > 65533:
                raise ValueError("too much metadata for a JPEG")
        add = b"".join(m + struct.pack(">H", len(p) + 2) + p for m, p in parts)
    elif d[:8] == b"\x89PNG\r\n\x1a\n":
        at = 8 + 25                                    # after the header chunk
        chunk = lambda t, p: struct.pack(">I", len(p)) + t + p + struct.pack(">I", zlib.crc32(t + p))
        add = (chunk(b"iCCP", b"ICC profile\0\0" + zlib.compress(icc, 9)) if icc else b"") + \
              (chunk(b"eXIf", exif) if exif else b"") + \
              (chunk(b"iTXt", ir_xmp.png_part(xmp)) if xmp else b"")
    else:
        raise ValueError("not a JPEG or PNG")
    path.write_bytes(d[:at] + add + d[at:])
