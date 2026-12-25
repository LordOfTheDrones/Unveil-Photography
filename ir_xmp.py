"""Keywords inside a photo file, as other programs write them, and the XMP block Unveil
puts in the photos it saves. Reading never changes a file and only looks at its headers.

Read from JPEG, PNG, TIFF, DNG and the RAW files built like TIFF (NEF, CR2, ARW...):
  * XMP: the caller gets its text (unveil/keywords.py reads the lists in it)
  * IPTC keywords (older programs, photo agencies)
  * the tags Windows Explorer writes (XPKeywords)
"""
from __future__ import annotations

import html
import re
import struct
from pathlib import Path

MOST = 8 * 1024 * 1024                       # bytes read of one block
_XMP_HEAD = b"http://ns.adobe.com/xap/1.0/\0"
_PNG_XMP = b"XML:com.adobe.xmp\0"
_NOT_XML = re.compile("[\x00-\x1f\ud800-\udfff\ufffe\uffff]")
PACKET_MOST = 60000                          # a JPEG can't hold more than 65533 bytes in one block


def _text(b):
    """An XMP block as text (nearly always UTF-8, but UTF-16 and UTF-32 are allowed)."""
    if b"\0" in b[:4]:
        for enc in ("utf-32", "utf-16") if b[:2] in (b"\xff\xfe", b"\xfe\xff") else \
                ("utf-32-be",) if b[:3] == b"\0\0\0" else ("utf-16-be",) if b[:1] == b"\0" else \
                ("utf-32-le",) if b[1:4] == b"\0\0\0" else ("utf-16-le",):
            try:
                return b.decode(enc)
            except UnicodeError:
                continue
    return b.decode("utf-8", "replace").strip("\0\ufeff")


def _iptc(d):
    """The keywords (2:25) in an IPTC block."""
    found, utf8, at = [], False, 0
    while at + 5 <= len(d) and d[at] == 0x1C:
        rec, num, n = struct.unpack_from(">BBH", d, at + 1)
        if n & 0x8000:                       # a very long entry: never a keyword
            break
        v = d[at + 5:at + 5 + n]
        if (rec, num) == (1, 90):
            utf8 = v == b"\x1b%G"
        elif (rec, num) == (2, 25):
            found.append(v)
        at += 5 + n
    out = []
    for v in found:
        try:
            out.append(v.decode("utf-8"))    # (many programs don't say that it is UTF-8)
        except UnicodeError:
            out.append(v.decode("utf-8" if utf8 else "cp1252", "replace"))
    return out


def _photoshop(d):
    """The IPTC block among Photoshop's image resources."""
    at = 0
    while at + 12 <= len(d) and d[at:at + 4] == b"8BIM":
        num, name = struct.unpack_from(">HB", d, at + 4)
        p = at + 6 + (name + 2) // 2 * 2
        if p + 4 > len(d):
            break
        n = struct.unpack_from(">I", d, p)[0]
        if num == 0x0404:
            return d[p + 4:p + 4 + n]
        at = p + 4 + n + n % 2
    return b""


def _tiff(fh, base, out):
    """XMP, IPTC and Explorer's tags from the first list of tags of a TIFF that starts at `base`."""
    fh.seek(base)
    head = fh.read(8)
    e = {b"II": "<", b"MM": ">"}.get(head[:2])
    if e is None or len(head) < 8:
        return
    at = base + struct.unpack(e + "I", head[4:])[0]
    fh.seek(at)
    n = fh.read(2)
    if len(n) < 2:
        return
    tags = fh.read(12 * min(1000, struct.unpack(e + "H", n)[0]))
    for i in range(0, len(tags) - 11, 12):
        tag, typ, count = struct.unpack_from(e + "HHI", tags, i)
        if tag not in (700, 33723, 0x9C9E):
            continue
        size = count * {3: 2, 4: 4}.get(typ, 1)
        if size <= 4:
            continue
        fh.seek(base + struct.unpack_from(e + "I", tags, i + 8)[0])
        d = fh.read(min(size, MOST))
        if tag == 700:
            out["xmp"] = out["xmp"] or _text(d)
        elif tag == 33723:
            out["iptc"] = out["iptc"] or _iptc(d)
        else:
            out["windows"] = [w for w in d.decode("utf-16-le", "replace").split("\0")[0].split(";") if w.strip()]


def _jpeg(fh, out):
    at, shop = 2, b""
    while True:
        fh.seek(at)
        h = fh.read(4)
        if len(h) < 4 or h[0] != 0xFF:
            break
        if h[1] == 0xFF:                     # filler
            at += 1
            continue
        if h[1] in (0xD9, 0xDA):             # the picture itself starts here
            break
        n = struct.unpack(">H", h[2:])[0]
        if n < 2:
            break
        if h[1] == 0xE1:
            d = fh.read(n - 2)
            if d.startswith(_XMP_HEAD):
                out["xmp"] = out["xmp"] or _text(d[len(_XMP_HEAD):])
            elif d.startswith(b"Exif\0"):
                _tiff(fh, at + 10, out)
        elif h[1] == 0xED:
            d = fh.read(n - 2)
            if d.startswith(b"Photoshop 3.0\0"):
                shop += d[14:]
        at += 2 + n
    out["iptc"] = _iptc(_photoshop(shop)) or out["iptc"]


def _png(fh, out):
    import zlib
    at = 8
    while True:
        fh.seek(at)
        h = fh.read(8)
        if len(h) < 8:
            return
        n, kind = struct.unpack(">I4s", h)
        if kind == b"iTXt" and n <= MOST:
            d = fh.read(n)
            if d.startswith(_PNG_XMP):
                packed, rest = d[len(_PNG_XMP)], d[len(_PNG_XMP) + 2:].split(b"\0", 2)[-1]
                out["xmp"] = _text(zlib.decompressobj().decompress(rest, MOST) if packed else rest)
        elif kind == b"eXIf":
            _tiff(fh, at + 8, out)
        elif kind == b"IEND":
            return
        at += 12 + n


def read(path):
    """{"xmp": text, "iptc": [keywords], "windows": [keywords]} of a photo; empty for what
    it doesn't have, for other kinds of files and for damaged ones. OSError if it can't be read."""
    out = {"xmp": "", "iptc": [], "windows": []}
    with open(path, "rb") as fh:
        head = fh.read(8)
        try:
            if head[:2] == b"\xff\xd8":
                _jpeg(fh, out)
            elif head == b"\x89PNG\r\n\x1a\n":
                _png(fh, out)
            elif head[:2] in (b"II", b"MM"):
                _tiff(fh, 0, out)
        except (struct.error, ValueError, IndexError, OverflowError):
            pass
        except Exception as e:               # zlib.error, without importing it for every photo
            if type(e).__name__ != "error":
                raise
    return out


def packet(words):
    """An XMP block with these keywords, for a photo that is being saved (b"" without any).
    What doesn't fit in a JPEG is left out (over 500 keywords of the longest kind)."""
    lis, size = [], 0
    for w in words:
        w = f"<rdf:li>{html.escape(_NOT_XML.sub(' ', w), quote=False)}</rdf:li>"
        size += len(w.encode("utf-8"))
        if size > PACKET_MOST:
            break
        lis.append(w)
    if not lis:
        return b""
    return ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:subject><rdf:Bag>' + "".join(lis) +
            '</rdf:Bag></dc:subject></rdf:Description></rdf:RDF></x:xmpmeta>\n<?xpacket end="w"?>').encode("utf-8")


# ExifTool's names for keywords, wherever a file can hold them
EXIFTOOL_NAMES = ("Subject", "HierarchicalSubject", "WeightedFlatSubject", "Keywords", "XPKeywords", "TagsList",
                  "LastKeywordXMP", "LastKeywordIPTC", "CatalogSets")


def jpeg_part(xmp):
    return _XMP_HEAD + xmp


def png_part(xmp):
    return _PNG_XMP + b"\0\0\0\0" + xmp
