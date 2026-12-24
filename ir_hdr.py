"""HDR photos: the bright parts of a finished photo shown brighter than white, on screens
that can.

The finished photo stays as it is. Beside it goes a gain map: how many stops brighter each
place gets on an HDR screen. It comes from the light above white that the RAW file holds and
the tone curve cut off or squeezed in, and from a boost of the bright parts for photos that
have no such light. It works after any look, because it only follows how bright a place is in
the finished photo.

An HDR JPEG is an ordinary JPEG with the gain map behind it ("Ultra HDR" 1.1, with the
ISO 21496-1 data as well), so programs that don't know about it show the photo as usual.
Written from the published formats. No GUI here.
"""
from __future__ import annotations

import os
import struct
from pathlib import Path

import cv2
import numpy as np

import ir_color as C
import ir_tone as T

OFFSET = 1 / 64                       # added to dark values before the gain, as the format suggests
STEP_FROM, STEP_TO = 0.60, 0.98       # brightness (0..1, as shown) from which places start to get brighter, and fully do
BOOST_STOPS = 2.0                     # what the boost adds to white at 100%
MAP_QUALITY = 90


# ================================================================ the gain map
def _light_step(params, headroom):
    """The step that sets white balance, exposure and the tone curve (None: nothing changed)."""
    return next((s for s in C.build_steps(params, (), headroom) if s["op"] in ("scene", "white_balance")), None)


def above_white(img, params, headroom=1.0, full_width=None, scale=1.0):
    """How many stops of light each place of the prepared photo lost to the tone curve
    (0: none). full_width, scale: as for ir_color.run_steps."""
    s = _light_step(params, headroom)
    if s is None:
        return np.zeros(img.shape[:2], np.float32)
    lin = C.to_linear(C.to_float(img)) * (np.asarray(s["gains"], np.float32) * np.float32(2.0 ** float(s["ev"])))
    if s.get("zones"):
        lin = T.tone_equalizer(lin, s["zones"], s["smoothing"], s["detail"], full_width or img.shape[1], scale)
    shown = T.tone_curve(lin, s.get("curve", "clip"), s.get("contrast", 1.0), s.get("white", 4.0),
                         s.get("preserve", 100))
    # all channels together: which of them is which colour changes with a channel swap
    ratio = (lin.sum(2) + OFFSET) / (shown.sum(2) + OFFSET)
    return np.log2(np.maximum(ratio, 1)).astype(np.float32)


def stops(final, above, params):
    """How many stops brighter than in the finished photo each place gets, 0 up to the
    setting "hdr_peak". Only places that are bright in the finished photo do, so a sky the
    look made dark stays dark."""
    peak = max(0.1, float(params.get("hdr_peak", 2.0)))
    v = (final.max(2) + C.luma(final)) / 2
    t = np.clip((v - STEP_FROM) / (STEP_TO - STEP_FROM), 0, 1)
    t = t * t * (3 - 2 * t)
    raw = (above + float(params.get("hdr_boost", 0)) / 100 * BOOST_STOPS * t) * t
    return (peak * (1 - np.exp(-raw / peak))).astype(np.float32)        # nears the limit without a hard edge


def half(img):
    h, w = img.shape[:2]
    return cv2.resize(img, (max(1, (w + 1) // 2), max(1, (h + 1) // 2)), interpolation=cv2.INTER_AREA)


def gain_map(work, final, params, headroom=1.0):
    """The stops for a finished full-size photo, at half its size. work: the photo the
    recipe started from (ir_color.prepare)."""
    w = work.shape[1]
    small = half(work)
    return stops(half(final), above_white(small, params, headroom, w, small.shape[1] / w), params)


def linear(final, gain):
    """The HDR photo as linear light: 1 is the white of an ordinary photo, brighter is more."""
    import ir_export as X
    lin = X._LINEAR.take((np.clip(final, 0, 1) * 65535 + 0.5).astype(np.uint16))
    return np.maximum((lin + OFFSET) * np.exp2(gain)[..., None] - OFFSET, 0).astype(np.float32)


def overlay(rgb, gain, peak):
    """A preview (uint8) that shows, on any screen, where and how much the photo gets
    brighter: grey, with yellow to red over it."""
    g = np.clip(gain / max(peak, 0.1), 0, 1)[..., None]
    grey = np.repeat(C.luma(rgb.astype(np.float32))[..., None], 3, axis=2) * 0.55
    tint = np.concatenate([np.full_like(g, 255), 225 * (1 - g), 40 * (1 - g)], axis=2)
    k = np.clip(gain / 0.15, 0, 1)[..., None] * (0.35 + 0.5 * g)
    return (grey * (1 - k) + tint * k + 0.5).astype(np.uint8)


# ================================================================ the JPEG
_XMP = b"http://ns.adobe.com/xap/1.0/\0"
_ISO = b"urn:iso:std:iso:ts:21496:-1\0"
_HEAD = '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
_TAIL = '</rdf:RDF></x:xmpmeta><?xpacket end="w"?>'
_HDRGM = 'xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/" hdrgm:Version="1.0"'


def _segment(marker, payload):
    if len(payload) > 65533:
        raise ValueError("too much metadata for a JPEG")
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload


def _split(d):
    """(the segments before the picture data [(marker, payload)], the rest) of a JPEG."""
    if d[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG")
    at, out = 2, []
    while d[at] == 0xFF and d[at + 1] != 0xDA:
        n = struct.unpack(">H", d[at + 2:at + 4])[0]
        out.append((d[at + 1], d[at + 4:at + 2 + n]))
        at += 2 + n
    return out, d[at:]


def _map_xmp(most):
    return (f'{_HEAD}<rdf:Description rdf:about="" {_HDRGM} hdrgm:GainMapMin="0" hdrgm:GainMapMax="{most:.6f}" '
            f'hdrgm:Gamma="1" hdrgm:OffsetSDR="{OFFSET}" hdrgm:OffsetHDR="{OFFSET}" hdrgm:HDRCapacityMin="0" '
            f'hdrgm:HDRCapacityMax="{most:.6f}" hdrgm:BaseRenditionIsHDR="False"/>{_TAIL}').encode()


def _photo_xmp(old, size, own=b""):
    """The photo's own XMP (rating, keywords...) with the list of pictures in the file added.
    own: what to take instead when that can't be kept."""
    ours = (f'<rdf:Description rdf:about="" xmlns:Container="http://ns.google.com/photos/1.0/container/" '
            f'xmlns:Item="http://ns.google.com/photos/1.0/container/item/" {_HDRGM}><Container:Directory><rdf:Seq>'
            f'<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="Primary" Item:Mime="image/jpeg"/></rdf:li>'
            f'<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="GainMap" Item:Mime="image/jpeg" '
            f'Item:Length="{size}"/></rdf:li></rdf:Seq></Container:Directory></rdf:Description>').encode()
    end = old.rfind(b"</rdf:RDF>")
    # (an original that was an HDR photo itself describes a gain map that isn't in this file)
    stale = b"hdr-gain-map" in old or b"photos/1.0/container" in old
    if end > 0 and not stale and len(old) + len(ours) + len(_XMP) <= 65533:
        return old[:end] + ours + old[end:]
    if own:
        return _photo_xmp(own, size)
    return _HEAD.encode() + ours + _TAIL.encode()


def _iso_data(most):
    """The gain map's numbers as ISO 21496-1 has them: one channel, the ordinary photo as the base."""
    d = 1 << 16
    pair = lambda v: struct.pack(">iI", round(v * d), d)
    # versions; flags (0x40: in the photo's own colour space); headroom of the photo and of the
    # HDR version; then smallest and largest gain, gamma, and both offsets
    return struct.pack(">HHB", 0, 0, 0x40) + pair(0) + pair(most) + pair(0) + pair(most) + pair(1) + \
        pair(OFFSET) + pair(OFFSET)


def _mpf(first, second, offset):
    """The index of the two pictures in the file (CIPA DC-007)."""
    import ir_tiff
    entries = struct.pack("<IIIHH", 0x030000, first, 0, 0, 0) + struct.pack("<IIIHH", 0, second, offset, 0, 0)
    return b"MPF\0II*\0\x08\0\0\0" + ir_tiff.pack_ifd(
        [(0xB000, 7, 4, b"0100"), (0xB001, 4, 1, struct.pack("<I", 2)), (0xB002, 7, len(entries), entries)], 8)


def pack(photo, gain, quality=MAP_QUALITY, xmp=b""):
    """The bytes of a finished JPEG (with its metadata and colour profile) and its stops as
    one HDR JPEG. gain: float32, any size with the photo's shape. xmp: the photo's keywords
    (ir_xmp.packet), for when the rest of its XMP can't be kept."""
    most = max(0.1, float(gain.max()))
    ok, enc = cv2.imencode(".jpg", (np.clip(gain / most, 0, 1) * 255 + 0.5).astype(np.uint8),
                           [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    if not ok:
        raise OSError("the gain map couldn't be written")
    segs, rest = _split(enc.tobytes())
    n = 1 if segs and segs[0][0] == 0xE0 else 0
    segs[n:n] = [(0xE1, _XMP + _map_xmp(most)), (0xE2, _ISO + _iso_data(most))]
    second = b"\xff\xd8" + b"".join(_segment(*s) for s in segs) + rest

    segs, rest = _split(photo)
    old = next((p[len(_XMP):] for m, p in segs if m == 0xE1 and p.startswith(_XMP)), b"")
    segs = [(m, p) for m, p in segs if not (m == 0xE1 and p.startswith(_XMP) or
                                            m == 0xE2 and (p.startswith(b"MPF\0") or p.startswith(_ISO)))]
    n = next((i for i, (m, _) in enumerate(segs) if m != 0xE0 and m != 0xE1), len(segs))
    segs.insert(n, (0xE1, _XMP + _photo_xmp(old, len(second), xmp)))
    n = next((i for i, (m, _) in enumerate(segs) if not 0xE0 <= m <= 0xEF), len(segs))
    segs.insert(n, (0xE2, _ISO + struct.pack(">HH", 0, 0)))
    before = b"\xff\xd8" + b"".join(_segment(*s) for s in segs[:n + 1])
    after = b"".join(_segment(*s) for s in segs[n + 1:]) + rest
    size = len(before) + len(_segment(0xE2, _mpf(0, 0, 0))) + len(after)
    start = len(before) + 4 + 4                     # offsets count from after "MPF\0"
    return before + _segment(0xE2, _mpf(size, len(second), size - start)) + after + second


def attach(path, gain, xmp=b""):
    """Turn a saved JPEG into an HDR JPEG. xmp: as for pack."""
    path = Path(path)
    data = pack(path.read_bytes(), gain, xmp=xmp)
    tmp = path.with_name(path.name + ".part")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
