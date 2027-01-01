"""Camera metadata for any photo, without outside programs:

  * TIFF-based RAW files (NEF, DNG, CR2, ARW, ORF, PEF, RW2...), TIFF
  * Canon CR3 (ISO base media: the TIFF blocks CMT1-CMT3 inside the 'uuid' box)
  * HEIC and HIF (the TIFF block of their Exif item)
  * JPEG / PNG via Pillow's EXIF reader

read(path) -> {"make", "model", "camera" (e.g. "NIKON D90", "Canon EOS R6m2"), "iso",
"fnumber", "focal", "focal35", "exposure", "lens", "lens_range" ((min focal, max focal,
f at min, f at max) or None), "orientation", "focus_distance" (m) or None,
"taken" ("2026:12:24 10:30:00"), "author", "copyright"}
Missing values are None.

place(path) -> (latitude, longitude) where the camera or phone says it was taken, or None.
Nothing here writes anything.
"""
from __future__ import annotations

import math
import mmap
import struct
from pathlib import Path

TAGS = {0x010F: "make", 0x0110: "model", 0x0112: "orientation", 0x829A: "exposure", 0x829D: "fnumber",
        0x8827: "iso", 0x8833: "iso2", 0x920A: "focal", 0xA405: "focal35", 0xA434: "lens",
        0xA432: "lens_spec", 0xA433: "lens_make", 0x8769: "exif_ifd", 0x927C: "makernote",
        0x9003: "taken", 0x013B: "author", 0x8298: "copyright"}
_TYPES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4}


class _Tiff:
    """A small TIFF/EXIF reader over bytes (offsets relative to `base`)."""

    def __init__(self, data, base=0):
        self.d, self.base = data, base
        bo = data[base:base + 2]
        if bo not in (b"II", b"MM"):
            raise ValueError("not TIFF")
        self.e = "<" if bo == b"II" else ">"

    def u16(self, o):
        return struct.unpack_from(self.e + "H", self.d, self.base + o)[0]

    def u32(self, o):
        return struct.unpack_from(self.e + "I", self.d, self.base + o)[0]

    def first_ifd(self):
        return self.u32(4)

    def ifd(self, off):
        """{tag: value} of one IFD (values decoded; long arrays left out)."""
        out = {}
        if off <= 0 or self.base + off + 2 > len(self.d):
            return out
        n = self.u16(off)
        for k in range(min(n, 1000)):
            p = off + 2 + 12 * k
            if self.base + p + 12 > len(self.d):
                break
            tag, typ, cnt = struct.unpack_from(self.e + "HHI", self.d, self.base + p)
            size = _TYPES.get(typ, 1) * cnt
            vo = p + 8 if size <= 4 else self.u32(p + 8)
            if tag == 0x927C:                         # maker note: keep where it is
                out[tag] = (vo, cnt)
                continue
            try:
                out[tag] = self._value(typ, cnt, vo)
            except Exception:
                continue
        return out

    def _value(self, typ, cnt, vo):
        a = self.base + vo
        if typ == 2:
            s = self.d[a:a + cnt].split(b"\0")[0]
            try:
                return s.decode("utf-8").strip()
            except UnicodeDecodeError:
                return s.decode("latin-1").strip()
        if cnt > 64:
            return None
        if typ == 3:
            v = struct.unpack_from(self.e + "%dH" % cnt, self.d, a)
        elif typ in (4, 13):
            v = struct.unpack_from(self.e + "%dI" % cnt, self.d, a)
        elif typ == 9:
            v = struct.unpack_from(self.e + "%di" % cnt, self.d, a)
        elif typ in (5, 10):
            raw = struct.unpack_from(self.e + ("%dI" if typ == 5 else "%di") % (2 * cnt), self.d, a)
            v = tuple(raw[i] / raw[i + 1] if raw[i + 1] else 0.0 for i in range(0, len(raw), 2))
        elif typ in (1, 6, 7):
            v = tuple(self.d[a:a + cnt])
        else:
            return None
        return v[0] if len(v) == 1 else v


def _merge(meta, ifd):
    for tag, val in ifd.items():
        name = TAGS.get(tag)
        if name and val is not None and meta.get(name) in (None, "", 0):
            meta[name] = val


def _from_tiff(t, meta):
    off = t.first_ifd()
    seen = 0
    while off and seen < 4:
        ifd = t.ifd(off)
        _merge(meta, ifd)
        if 0x8769 in ifd and isinstance(ifd[0x8769], int):
            ex = t.ifd(ifd[0x8769])
            _merge(meta, ex)
            if 0x927C in ex:
                meta["_makernote"] = (t, ex[0x927C])
        try:
            off = t.u32(off + 2 + 12 * t.u16(off))
        except struct.error:
            break
        seen += 1


def _nikon_makernote(t, mn, meta):
    """Nikon type-3 maker note: its own TIFF header 10 bytes in. Tag 0x0084 = lens
    focal and aperture range; 0x0002 = ISO; 0x0098 lens data (focus distance, encrypted on
    newer bodies - not used)."""
    vo, cnt = mn
    a = t.base + vo
    if t.d[a:a + 6] != b"Nikon\0":
        return
    try:
        nt = _Tiff(t.d, a + 10)
        ifd = nt.ifd(nt.first_ifd())
    except Exception:
        return
    lens = ifd.get(0x0084)
    if isinstance(lens, tuple) and len(lens) == 4 and lens[0] > 0:
        meta["lens_range"] = tuple(float(x) for x in lens)
    iso = ifd.get(0x0002)
    if not meta.get("iso") and isinstance(iso, tuple) and len(iso) == 2 and iso[1]:
        meta["iso"] = iso[1]


def _boxes(d, start, end):
    """ISO base media boxes between start and end: yields (type, data start, box end)."""
    p = start
    while p + 8 <= end:
        size, typ = struct.unpack_from(">I4s", d, p)
        hdr = 8
        if size == 1:
            size = struct.unpack_from(">Q", d, p + 8)[0]
            hdr = 16
        elif size == 0:
            size = end - p
        if size < hdr:
            break
        yield typ.decode("latin-1"), p + hdr, p + size
        p += size


CANON_UUID = bytes.fromhex("85c0b687820f11e08111f4ce462b6a48")


def _cr3_head(fh):
    """The start of a CR3 file up to the end of its camera data, which is a small part of it."""
    d = fh.read(64 * 1024)
    for typ, _a, end in _boxes(d, 0, len(d)):
        if typ == "moov":
            return d + fh.read(max(0, min(end, 8 * 1024 * 1024) - len(d)))
    return d + fh.read(8 * 1024 * 1024 - len(d))


def _from_cr3(d, meta):
    for typ, a, b in _boxes(d, 0, len(d)):
        if typ != "moov":
            continue
        for t2, a2, b2 in _boxes(d, a, b):
            if t2 == "uuid" and d[a2:a2 + 16] == CANON_UUID:
                for t3, a3, b3 in _boxes(d, a2 + 16, b2):
                    if t3 in ("CMT1", "CMT2", "CMT4"):
                        try:
                            tf = _Tiff(d[a3:b3])
                            _merge(meta, tf.ifd(tf.first_ifd()))
                        except Exception:
                            continue
                    elif t3 == "CMT3":                  # Canon maker notes: 0x0095 lens name
                        try:
                            tf = _Tiff(d[a3:b3])
                            mk = tf.ifd(tf.first_ifd())
                            if not meta.get("lens") and isinstance(mk.get(0x0095), str):
                                meta["lens"] = mk[0x0095]
                        except Exception:
                            continue
        break


def _heic_exif(fh):
    """The EXIF block of a HEIC or HIF photo, or None."""
    import ir_xmp
    at = ir_xmp.heic_exif(fh)
    if at is None:
        return None
    fh.seek(at)
    return _Tiff(fh.read(1024 * 1024))


def read(path):
    path = Path(path)
    meta = {k: None for k in ("make", "model", "iso", "fnumber", "focal", "focal35", "exposure", "lens",
                              "lens_range", "orientation", "focus_distance", "taken", "author", "copyright")}
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
            fh.seek(0)
            if head[4:8] == b"ftyp" and head[8:12] in (b"crx ", b"CRX "):
                _from_cr3(_cr3_head(fh), meta)
            elif head[4:8] == b"ftyp":
                t = _heic_exif(fh)
                if t is not None:
                    _from_tiff(t, meta)
                meta["orientation"] = 1                      # (they come out upright; the tag doesn't count)
            elif head[:2] in (b"II", b"MM") and head[2:4] in (b"\x2a\x00", b"\x00\x2a", b"RO", b"U\x00",
                                                                 b"\x00U", b"OR", b"\x52\x4f"):
                d = fh.read(4 * 1024 * 1024)
                t = _Tiff(d)
                _from_tiff(t, meta)
            elif head[:2] == b"\xff\xd8":                    # JPEG: the EXIF block is a TIFF
                d = fh.read(256 * 1024)
                i = d.find(b"Exif\x00\x00")
                if i < 0:
                    raise ValueError("no EXIF")
                _from_tiff(_Tiff(d, i + 6), meta)
            else:
                _from_pillow(path, meta)
    except Exception:
        try:
            _from_pillow(path, meta)
        except Exception:
            pass
    mn = meta.pop("_makernote", None)
    if mn and str(meta.get("make") or "").upper().startswith("NIKON"):
        _nikon_makernote(mn[0], mn[1], meta)
    if not meta.get("iso") and meta.get("iso2"):
        meta["iso"] = meta["iso2"]
    meta.pop("iso2", None)
    spec = meta.pop("lens_spec", None)
    if not meta.get("lens_range") and isinstance(spec, tuple) and len(spec) == 4 and spec[0]:
        meta["lens_range"] = tuple(float(x) for x in spec)
    meta.pop("lens_make", None)
    meta.pop("exif_ifd", None)
    meta.pop("makernote", None)
    for k in ("iso",):
        if isinstance(meta.get(k), tuple):
            meta[k] = meta[k][0]
    for k in ("fnumber", "focal", "exposure"):
        if isinstance(meta.get(k), tuple):
            meta[k] = meta[k][0]
        if meta.get(k) is not None:
            meta[k] = float(meta[k]) or None
    meta["camera"] = camera_name(meta.get("make"), meta.get("model"))
    return meta


# ---------------------------------------------------------------- where it was taken
GPS_IFD = 0x8825


def on_earth(p):
    """Whether (latitude, longitude) is a place; cameras without a fix write 0, 0."""
    return p is not None and None not in p and all(math.isfinite(v) for v in p) and abs(p[0]) <= 90 \
        and abs(p[1]) <= 180 and tuple(p) != (0, 0)


def _gps(tags):
    """(latitude, longitude) from the GPS block's {tag: value}, or None."""
    def degrees(ref, val):
        r, v = tags.get(ref), tags.get(val)
        if isinstance(r, bytes):
            r = r.decode("latin-1")
        r = str(r or "").strip("\0 ").upper()[:1]
        if r not in ("N", "S", "E", "W") or v is None:
            return None
        v = [float(x) for x in (v if isinstance(v, (tuple, list)) else (v,))]
        return sum(x / 60 ** i for i, x in enumerate(v[:3])) * (-1 if r in "SW" else 1)
    status = tags.get(9)
    if (status.decode("latin-1") if isinstance(status, bytes) else str(status or "")).upper().startswith("V"):
        return None                                       # the receiver had no fix
    p = (degrees(1, 2), degrees(3, 4))
    return p if on_earth(p) else None


def _place_in(d):
    """The place in a photo's bytes; None if it has none. Raises for a format it can't read."""
    if d[4:8] == b"ftyp" and d[8:12] in (b"crx ", b"CRX "):
        for typ, a, b in _boxes(d, 0, len(d)):
            if typ != "moov":
                continue
            for t2, a2, b2 in _boxes(d, a, b):
                if t2 == "uuid" and d[a2:a2 + 16] == CANON_UUID:
                    for t3, a3, b3 in _boxes(d, a2 + 16, b2):
                        if t3 == "CMT4":
                            t = _Tiff(d[a3:b3])
                            return _gps(t.ifd(t.first_ifd()))
        return None
    if d[4:8] == b"ftyp":
        t = _heic_exif(d)
        if t is None:
            return None
    elif d[:2] == b"\xff\xd8":
        i = d.find(b"Exif\x00\x00", 0, 256 * 1024)
        if i < 0:
            return None
        t = _Tiff(d, i + 6)
    else:
        t = _Tiff(d)
    off = t.ifd(t.first_ifd()).get(GPS_IFD)
    return _gps(t.ifd(off)) if isinstance(off, int) else None


def place(path):
    """(latitude, longitude) saved in a photo, south and west negative, or None."""
    try:
        with open(path, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as d:
            return _place_in(d)                           # (mapped: only the parts looked at are read)
    except Exception:
        pass
    try:
        from PIL import Image
        with Image.open(path) as im:
            return _gps(dict(im.getexif().get_ifd(GPS_IFD)))
    except Exception:
        return None


def _utf8(v):
    """Pillow reads EXIF text as Latin-1; most programs write it as UTF-8."""
    try:
        return v.encode("latin-1").decode("utf-8") if isinstance(v, str) else v
    except UnicodeError:
        return v


def _from_pillow(path, meta):
    from PIL import Image
    with Image.open(path) as im:
        ex = im.getexif()
        _merge(meta, {k: _utf8(v) for k, v in ex.items() if k in TAGS and not isinstance(v, bytes)})
        try:
            sub = ex.get_ifd(0x8769)
            _merge(meta, {k: (float(v) if hasattr(v, "numerator") else _utf8(v)) for k, v in sub.items()
                          if k in TAGS and not isinstance(v, bytes)})
        except Exception:
            pass


def camera_name(make, model):
    """'NIKON D90', 'Canon EOS R6m2' - the model with the maker's first word once."""
    make, model = (make or "").strip(), (model or "").strip()
    if make and model.upper().startswith(make.split()[0].upper()):
        return model
    return f"{make.split()[0] if make else ''} {model}".strip()
