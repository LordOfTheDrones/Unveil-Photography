"""Fast 16-bit RGB TIFF writer.

OpenCV's TIFF writer uses LZW, which on 16-bit photos makes files *bigger* than
no compression at all (about 84 MB for a D90 photo vs 74 MB raw) and takes over
a second. This writes Deflate with the horizontal-difference predictor instead
(about 63 MB), compressing strips on several threads (zlib releases the GIL).
With the optional library isal (Intel's ISA-L) that takes about a fifth of the
time, for a file 1 to 2% bigger; without it the strips go through zlib.
Deflate + predictor 2 is baseline-compatible: Photoshop, GIMP, Darktable,
Lightroom, Affinity, libtiff and OpenCV all read it.
"""
import os
import struct
import zlib
from concurrent.futures import ThreadPoolExecutor

import numpy as np

try:
    from isal import isal_zlib
except Exception:                    # not installed, or not made for this computer
    isal_zlib = None

ROWS_PER_STRIP = 32


def _workers():
    return max(1, min(8, os.cpu_count() or 2))


def squeeze(data, level):
    """Deflate (zlib) data, as quickly as this computer can."""
    return zlib.compress(data, level) if isal_zlib is None else isal_zlib.compress(data, 1)


def pack_ifd(entries, start):
    """A list of tags as it stands in a file at byte `start` (even), values included.
    entries: [(tag, type, count, value as little-endian bytes)]."""
    entries = sorted(entries)
    at = start + 2 + 12 * len(entries) + 4
    head, data = struct.pack("<H", len(entries)), b""
    for tag, typ, count, d in entries:
        if len(d) <= 4:
            head += struct.pack("<HHI", tag, typ, count) + d.ljust(4, b"\0")
        else:
            head += struct.pack("<HHII", tag, typ, count, at + len(data))
            data += d + b"\0" * (len(d) % 2)
    return head + struct.pack("<I", 0) + data


def write_rgb16(path, rgb, level=2, workers=None, main_tags=(), exif_tags=()):
    """Write an (h, w, 3) uint16 RGB array (or (h, w) grey) as a little-endian TIFF.
    main_tags, exif_tags: more to put in the file (colour profile, camera, copyright...),
    as [(tag, type, count, value as little-endian bytes)]."""
    a = np.asarray(rgb)
    if a.dtype != np.uint16:
        raise ValueError("write_rgb16 needs uint16 data")
    if a.ndim == 2:
        a = a[..., None]
    h, w, spp = a.shape
    rows = ROWS_PER_STRIP

    def strip(y):
        s = a[y:y + rows]
        d = np.empty(s.shape, "<u2")
        d[:, 0] = s[:, 0]
        np.subtract(s[:, 1:], s[:, :-1], out=d[:, 1:], dtype=np.uint16, casting="unsafe")
        return squeeze(d.tobytes(), level)

    starts = list(range(0, h, rows))
    n = workers or _workers()
    if n > 1 and len(starts) > 1:
        with ThreadPoolExecutor(n, thread_name_prefix="tiff") as ex:
            strips = list(ex.map(strip, starts))
    else:
        strips = [strip(y) for y in starts]

    # layout: header | strips | bits-per-sample array | offsets | counts | IFD
    tags = []
    out = bytearray(b"II*\x00\x00\x00\x00\x00")      # IFD offset filled in below
    offsets = []
    for s in strips:
        offsets.append(len(out))
        out += s
        if len(out) % 2:
            out += b"\x00"

    def extra(data):
        if len(out) % 2:
            out.extend(b"\x00")
        pos = len(out)
        out.extend(data)
        return pos
    counts = [len(s) for s in strips]
    nst = len(strips)
    bps_pos = extra(struct.pack(f"<{spp}H", *([16] * spp))) if spp > 2 else None
    off_pos = extra(struct.pack(f"<{nst}I", *offsets)) if nst > 1 else None
    cnt_pos = extra(struct.pack(f"<{nst}I", *counts)) if nst > 1 else None
    SHORT, LONG = 3, 4
    tags.append((256, LONG, 1, w))                    # ImageWidth
    tags.append((257, LONG, 1, h))                    # ImageLength
    tags.append((258, SHORT, spp, bps_pos if bps_pos is not None else 16))   # BitsPerSample
    tags.append((259, SHORT, 1, 8))                   # Compression: Deflate
    tags.append((262, SHORT, 1, 2 if spp >= 3 else 1))   # Photometric: RGB / black is zero
    tags.append((273, LONG, nst, off_pos if off_pos is not None else offsets[0]))   # StripOffsets
    tags.append((277, SHORT, 1, spp))                 # SamplesPerPixel
    tags.append((278, LONG, 1, rows))                 # RowsPerStrip
    tags.append((279, LONG, nst, cnt_pos if cnt_pos is not None else counts[0]))    # StripByteCounts
    tags.append((284, SHORT, 1, 1))                   # PlanarConfiguration: contiguous
    tags.append((317, SHORT, 1, 2))                   # Predictor: horizontal differencing
    for tag, typ, count, d in main_tags:
        tags.append((tag, typ, count, extra(d) if len(d) > 4 else int.from_bytes(d, "little")))
    if exif_tags:
        if len(out) % 2:
            out += b"\x00"
        tags.append((0x8769, LONG, 1, extra(pack_ifd(exif_tags, len(out)))))
    tags.sort()
    if len(out) % 2:
        out += b"\x00"
    ifd = len(out)
    out += struct.pack("<H", len(tags))
    for tag, typ, count, val in tags:
        if typ == SHORT and count == 1:
            out += struct.pack("<HHIHH", tag, typ, count, val, 0)
        else:
            out += struct.pack("<HHII", tag, typ, count, val)
    out += struct.pack("<I", 0)
    struct.pack_into("<I", out, 4, ifd)
    with open(path, "wb") as f:
        f.write(out)
    return path
