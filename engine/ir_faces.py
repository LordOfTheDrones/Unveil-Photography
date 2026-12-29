"""Faces for Unveil: finding them, spots on their skin, and telling people apart (no GUI here).

  find()        the faces in a photo, with YuNet, the small model that comes with Unveil
                (Models/face_detection_yunet_2023mar.onnx); also used by the blur check
  blemishes()   small dark spots on the skin of one face, away from the eyes, nose and mouth;
                ordinary image processing, no model
  Recogniser    SFace: a face as 128 numbers that are alike for the same person
  group()       faces that look like the same person, put together

Everything runs on this computer.
"""
from __future__ import annotations

import math
import threading
from pathlib import Path

import cv2
import numpy as np

FOLDERS = [Path(__file__).resolve().parent.parent / n for n in ("Models", "models")]        # where the model may be
MODEL = "face_detection_yunet_2023mar.onnx"
SURE = 0.8                  # YuNet's score from which something counts as a face
SIZES = (1600, 640)         # it misses small faces on a small copy, and faces that fill the photo on a large one
SPOT_FACE = 90              # a face narrower than this (pixels) shows no blemishes
WORK_FACE = 700             # blemishes() looks at a copy with the face about this wide
MOST_SPOTS = 30             # per face, the clearest first: more is stubble or freckles
SAME_PERSON = 0.363         # SFace's own limit for two photos of one person (cosine)
SAME_GROUP = 0.45           # faces are only put together from here on: a split group is easier to mend than a mixed one
MOST_AT_ONCE = 6000         # faces compared with each other; the rest join the groups these make

RING = np.stack([np.cos(np.arange(8) * np.pi / 4), np.sin(np.arange(8) * np.pi / 4)])

_DET = {"net": None, "tried": False}
_LOCK = threading.Lock()


# ------------------------------------------------------------------ finding
def _detector():
    if not _DET["tried"]:
        _DET["tried"] = True
        f = next((d / MODEL for d in FOLDERS if (d / MODEL).is_file()), None)
        if f is not None and hasattr(cv2, "FaceDetectorYN"):
            # (from memory: OpenCV can't open a path with other alphabets on Windows)
            _DET["net"] = cv2.FaceDetectorYN.create("onnx", np.fromfile(str(f), np.uint8), np.zeros(0, np.uint8),
                                                    (320, 320), SURE, 0.3, 200)
    return _DET["net"]


def available():
    with _LOCK:
        try:
            return _detector() is not None
        except cv2.error:
            return False


def _bytes(img):
    if img.dtype == np.uint8:
        return img
    if img.dtype == np.uint16:
        return (img >> 8).astype(np.uint8)
    return (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)


def _shrink(img, side):
    k = side / max(img.shape[:2])
    if k >= 1:
        return img
    return cv2.resize(img, (max(1, round(img.shape[1] * k)), max(1, round(img.shape[0] * k))), interpolation=cv2.INTER_AREA)


def find(rgb):
    """The faces in an upright RGB photo, largest first: rows of x, y, width, height, then five
    points (the two eyes, the tip of the nose, the two corners of the mouth) and how sure YuNet
    is, all in the photo's pixels. [] without the model."""
    out = []
    if min(rgb.shape[:2]) < 16:
        return out
    side, done = max(rgb.shape[:2]), set()
    for size in SIZES:
        small = _shrink(rgb, size)
        if small.shape in done:
            continue
        done.add(small.shape)
        small = _bytes(small)
        with _LOCK:
            net = _detector()
            if net is None:
                return []
            net.setInputSize((small.shape[1], small.shape[0]))
            got = net.detect(cv2.cvtColor(small, cv2.COLOR_RGB2BGR))[1]
        for f in got if got is not None else ():
            f = np.array(f, np.float32)
            f[:14] *= side / max(small.shape[:2])
            x, y = f[0] + f[2] / 2, f[1] + f[3] / 2
            if not any(o[0] < x < o[0] + o[2] and o[1] < y < o[1] + o[3] for o in out):
                out.append(f)
    return sorted(out, key=lambda f: -f[2] * f[3])


# ------------------------------------------------------------------ blemishes
def _features(face):
    """[(x, y, half width, half height)] of the eyes with their brows, the nostrils and the mouth."""
    p = face[4:14].reshape(5, 2)
    e = float(np.hypot(*(p[0] - p[1])))
    e = max(e, 0.25 * float(face[2]))                         # (a face turned aside: the eyes seem closer)
    mouth = (p[3] + p[4]) / 2
    half = float(np.hypot(*(p[3] - p[4]))) * 0.68
    return [(x, y - 0.1 * e, 0.42 * e, 0.36 * e) for x, y in p[:2]] + [
        (p[2][0], p[2][1] + 0.1 * e, 0.42 * e, 0.26 * e), (mouth[0], mouth[1], max(half, 0.3 * e), 0.29 * e)]


def _tilt(face):
    """How far the head leans, in degrees (from the line between the eyes)."""
    p = face[4:8]
    a = math.degrees(math.atan2(float(p[3] - p[1]), float(p[2] - p[0])))
    return a if abs(a) <= 45 else 0.0


def skin(shape, face):
    """Where the bare skin of a face is, 0 or 1: the face without its edge, eyes, nostrils and mouth."""
    m = np.zeros(shape[:2], np.uint8)
    x, y, w, h = (float(v) for v in face[:4])
    a = _tilt(face)
    cv2.ellipse(m, (round(x + w / 2), round(y + h / 2)), (max(1, round(w * 0.43)), max(1, round(h * 0.46))), a, 0, 360, 1, -1)
    for cx, cy, rx, ry in _features(face):
        cv2.ellipse(m, (round(cx), round(cy)), (max(1, round(rx)), max(1, round(ry))), a, 0, 360, 0, -1)
    return m


def blemishes(rgb, face):
    """[(x, y, radius)] of small dark round spots on the skin of one face from find(), the clearest first."""
    w = float(face[2])
    if w < SPOT_FACE:
        return []
    H, W = rgb.shape[:2]
    x0, y0 = max(0, int(face[0] - 0.15 * w)), max(0, int(face[1] - 0.15 * w))
    x1, y1 = min(W, int(face[0] + 1.15 * w) + 1), min(H, int(face[1] + face[3] + 0.15 * w) + 1)
    if x1 - x0 < 16 or y1 - y0 < 16:
        return []
    k = min(1.0, WORK_FACE / w)
    part = rgb[y0:y1, x0:x1]
    if k < 1:
        part = cv2.resize(part, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    f = _bytes(part).astype(np.float32)
    f /= np.maximum(np.median(f.reshape(-1, 3), 0), 4.0)     # infrared can be red all over: every channel counts alike
    grey = np.clip(f.mean(2) * 110, 0, 255).astype(np.uint8)
    near = np.array(face, np.float32)
    near[[0, 4, 6, 8, 10, 12]] -= x0
    near[[1, 5, 7, 9, 11, 13]] -= y0
    near[:14] *= k
    w *= k
    ok = skin(grey.shape, near)
    fine = max(0.8, 0.006 * w)
    around = cv2.GaussianBlur(cv2.medianBlur(grey, int(0.05 * w) // 2 * 2 + 3).astype(np.float32), (0, 0), fine)
    soft = cv2.GaussianBlur(grey.astype(np.float32), (0, 0), fine)
    dark = (around - soft) / np.maximum(around, 8)
    light = float(np.median(around[ok > 0])) if ok.any() else 0.0
    rough = np.sqrt(cv2.GaussianBlur(dark * dark, (0, 0), 0.06 * w))      # beard, hair and wrinkles vary all over
    n, lab, stats, mid = cv2.connectedComponentsWithStats(((dark > 0.035) & (dark > 1.6 * rough)).astype(np.uint8))
    out = []
    for i in range(1, n):
        x, y, a, b, size = stats[i]
        if size < max(4, (0.008 * w) ** 2) or max(a, b) > 0.07 * w or max(a, b) > 2 * min(a, b) or size < 0.5 * a * b:
            continue
        cx, cy = mid[i]
        if not ok[min(ok.shape[0] - 1, round(cy)), min(ok.shape[1] - 1, round(cx))]:
            continue
        # skin all round it: not where the face meets hair, an ear or a shadow
        ring = 0.75 * max(a, b) + 2 * fine
        px = np.rint(cx + ring * RING[0]).astype(int).clip(0, grey.shape[1] - 1)
        py = np.rint(cy + ring * RING[1]).astype(int).clip(0, grey.shape[0] - 1)
        middle = float(soft[round(cy), round(cx)])
        if around[round(cy), round(cx)] < 0.55 * light or float(soft[py, px].min()) < middle + 0.35 * (float(np.median(soft[py, px])) - middle):
            continue
        depth = float(dark[y:y + b, x:x + a][lab[y:y + b, x:x + a] == i].max())
        # (the circle also covers the spot's soft edge)
        out.append((depth, float((cx + 0.5) / k - 0.5 + x0), float((cy + 0.5) / k - 0.5 + y0),
                    float(max(2.0, (0.85 * max(a, b) + fine) / k))))
    return [s[1:] for s in sorted(out, key=lambda s: -s[0])[:MOST_SPOTS]]


def avoid(face):
    """[(x, y, radius)] of a face's features: no skin to heal a spot with."""
    return [(x, y, max(a, b)) for x, y, a, b in _features(face)]


# ------------------------------------------------------------------ telling people apart
class Recogniser:
    """SFace, from its model file. Two faces of one person give describe() results whose
    product is about SAME_PERSON or more."""

    def __init__(self, path):
        data = np.fromfile(str(path), np.uint8)
        self.net = cv2.FaceRecognizerSF.create("onnx", data, np.zeros(0, np.uint8))
        self.lock = threading.Lock()

    def describe(self, rgb, face):
        """128 numbers (float32, length 1) for one face from find()."""
        # (in grey, so that the white balance and swapped colours of infrared make no difference)
        bgr = cv2.cvtColor(cv2.cvtColor(_bytes(rgb), cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2BGR)
        with self.lock:
            v = self.net.feature(self.net.alignCrop(bgr, np.asarray(face, np.float32)[None])).ravel().copy()
        return (v / max(float(np.linalg.norm(v)), 1e-9)).astype(np.float32)


def _merge(vecs, limit):
    """Average linkage by nearest-neighbour chains: lists of rows of vecs."""
    n = len(vecs)
    sim = vecs @ vecs.T
    np.fill_diagonal(sim, -2.0)
    members, chain = {i: [i] for i in range(n)}, []
    size = np.ones(n, np.float32)
    while members:
        if not chain:
            chain.append(next(iter(members)))
        a = chain[-1]
        b = int(sim[a].argmax())
        if len(chain) > 1 and sim[a, chain[-2]] >= sim[a, b]:
            b = chain[-2]
        if sim[a, b] < limit:                                 # nothing is closer to any of the chain: a is done
            chain.pop()
            yield members.pop(a)
            sim[a, :] = sim[:, a] = -2.0
            continue
        if len(chain) < 2 or b != chain[-2]:
            chain.append(b)
            continue
        del chain[-2:]
        row = (sim[a] * size[a] + sim[b] * size[b]) / (size[a] + size[b])
        row[sim[a] <= -2] = -2.0
        row[[a, b]] = -2.0
        size[a] += size[b]
        members[a] += members.pop(b)
        sim[a, :] = sim[:, a] = row
        sim[b, :] = sim[:, b] = -2.0


def group(vecs, limit=SAME_GROUP):
    """Put faces of the same person together: lists of row numbers, the largest group first."""
    vecs = np.asarray(vecs, np.float32)
    if not len(vecs):
        return []
    out = [sorted(g) for g in _merge(vecs[:MOST_AT_ONCE], limit)]
    if len(vecs) > MOST_AT_ONCE:
        means = np.stack([vecs[g].mean(0) for g in out])
        for i in range(MOST_AT_ONCE, len(vecs)):
            s = means @ vecs[i]
            j = int(s.argmax())
            if s[j] >= limit:
                out[j].append(i)
            else:
                out.append([i])
                means = np.vstack([means, vecs[i][None]])
    return sorted(out, key=lambda g: (-len(g), g[0]))


def likeness(vecs, person):
    """How much a group of faces looks like a person's faces, on average."""
    return float(np.mean(np.asarray(vecs, np.float32) @ np.asarray(person, np.float32).T))
