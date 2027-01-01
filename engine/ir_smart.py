"""Smart masks for Unveil (no GUI): find the sky, the subject or one object in a photo.

Skies, and the other parts of an outdoor photo, are found with ir_parts.py.

The finding is done by three small AI models, run by a function the caller gives
(run(file name, {input: array}) -> [arrays], see unveil/models.py). What is done to the photo
before and to the mask after is not AI:

  * the models learned from ordinary colour, so an infrared photo is prepared first: each
    channel stretched to its own range, and for the sky model turned into greyscale
  * the models draw on a small copy of the photo, so the mask's edge is drawn again from the
    photo's own colours (sky) or pulled to its edges (everything else)

A finished mask is a small greyscale picture that covers the whole photo as developed, before it
is straightened and cropped. It is kept as a file and named in the edit (a "smart" shape, see
ir_tone.shape_mask), so an edit looks the same later, also without the models.
"""
from __future__ import annotations

import os
import threading
from collections import OrderedDict

import cv2
import numpy as np

SKY_MODELS = ("sky_yolo26s_ade20k_fp16.onnx", "sky_night_yolo26s_fp16.onnx")   # as it was made, and trained further on starry nights
SUBJECT_MODEL = "silueta.onnx"
OBJECT_MODELS = ("sam2.1_tiny_image.onnx", "sam2.1_tiny_prompt.onnx", "sam2.1_tiny_mask.onnx")
PARTS = ("sky", "clearsky", "clouds", "plants", "ground", "walls", "poles", "water", "people")     # see ir_parts.py
KINDS = PARTS + ("subject", "background", "object")
AUTO = PARTS + ("subject", "background")       # found again by itself on another photo
FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Models")
MASK_SIZE = 2000                              # long side of a finished mask
_MEAN, _STD = np.float32([.485, .456, .406]), np.float32([.229, .224, .225])


# ---------------------------------------------------------------- the photo, ready for a model
def working_copy(img):
    """The photo (uint8 / uint16 / float RGB) as float32 0..1, at most MASK_SIZE long."""
    h, w = img.shape[:2]
    s = min(1.0, MASK_SIZE / max(w, h))
    if s < 1:
        img = cv2.resize(img, (max(1, round(w * s)), max(1, round(h * s))), interpolation=cv2.INTER_AREA)
    k = {np.dtype(np.uint8): 255.0, np.dtype(np.uint16): 65535.0}.get(img.dtype, 1.0)
    return np.clip(img.astype(np.float32) / k, 0, 1)


def balanced(x):
    """Each channel stretched to its own range: takes most of an infrared colour cast away."""
    out = np.empty_like(x)
    for c in range(3):
        a, b = np.percentile(x[::4, ::4, c] if min(x.shape[:2]) > 400 else x[..., c], (0.5, 99.5))
        out[..., c] = np.clip((x[..., c] - a) / max(b - a, 1e-4), 0, 1)
    return out


def brightened(x):
    """The photo stretched to the full range of brightness, its colours as they are."""
    a, b = np.percentile(x[::4, ::4] if min(x.shape[:2]) > 400 else x, (0.5, 99.5))
    return np.clip((x - a) / max(b - a, 1e-4), 0, 1).astype(np.float32)


def _blob(x, size, mean=_MEAN, std=_STD):
    x = cv2.resize(x, (size, size), interpolation=cv2.INTER_AREA if max(x.shape[:2]) > size else cv2.INTER_LINEAR)
    return ((x - mean) / std).transpose(2, 0, 1)[None].astype(np.float32)


def _sigmoid(x):
    return 1 / (1 + np.exp(-np.clip(x, -30, 30)))


def _up(m, x):
    return np.clip(cv2.resize(m.astype(np.float32), (x.shape[1], x.shape[0]), interpolation=cv2.INTER_LINEAR), 0, 1)


# ---------------------------------------------------------------- finding things
def find_sky(x, run):
    """0..1 mask of the sky: all that either model finds. x: a working_copy()."""
    size, cls = 640, 2                                     # ADE20K's class number for sky
    g = cv2.cvtColor(balanced(x), cv2.COLOR_RGB2GRAY)
    h, w = g.shape
    s = size / max(h, w)
    nh, nw = max(1, round(h * s)), max(1, round(w * s))
    page = np.full((size, size), 114 / 255, np.float32)
    page[:nh, :nw] = cv2.resize(g, (nw, nh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
    page = {"images": np.repeat(page[None, None], 3, 1)}
    found = [run(name, page)[0].reshape(size, size)[:nh, :nw] == cls for name in SKY_MODELS]
    m = np.logical_or(*found).astype(np.float32)
    if 8 < nh < size:                                      # the last rows also see the grey beside the photo
        m[-4:] = m[-5]
    if 8 < nw < size:
        m[:, -4:] = m[:, -5:-4]
    return redraw_edge(x, _up(cv2.GaussianBlur(m, (0, 0), 0.8), x))


def find_subject(x, run, doubts=None):
    """0..1 mask of what the photo is of. doubts: a dict that gets "map" and "about", as in ir_parts."""
    y = run(SUBJECT_MODEL, {"input.1": _blob(balanced(x), 320)})[0].squeeze()
    lo, hi = float(y.min()), float(y.max())
    if hi < 0.3:                                           # nothing stands out
        return np.zeros(x.shape[:2], np.float32)
    y = (y - lo) / max(hi - lo, 1e-6)
    if doubts is not None:                                 # neither on it nor beside it, and compared with its size
        half = ((y > 0.15) & (y < 0.85)).astype(np.float32)
        doubts["map"], doubts["about"] = half, {"subject": (min(1.0, float(half.sum() / max((y > 0.5).sum(), 1))), "")}
    return snap_edge(x, _up(y, x))


def look_at(x, run):
    """What find_object needs to know about a photo: slow, so worked out once for each photo."""
    o = run(OBJECT_MODELS[0], {"input_image": _blob(brightened(x), 1024)})
    return o[6] + _no_memory(), o[4], o[5]


def find_object(x, seen, run, box=None, points=(), doubts=None):
    """0..1 mask of one thing. seen: look_at()'s answer. box: (x0, y0, x1, y1) around it, points:
    [(x, y, 1 on it / 0 not part of it)], all as fractions of the photo. doubts: as in find_subject,
    from the mark that the model gives its own answer."""
    at, label = [], []
    if box is not None:
        at += [box[:2], box[2:]]
        label += [2, 3]
    for px, py, on in points or ():
        at.append((px, py))
        label.append(1 if on else 0)
    if not at:
        return np.zeros(x.shape[:2], np.float32)
    sparse, dense, pe = run(OBJECT_MODELS[1], {
        "coords": np.float32([at]) * 1024, "labels": np.int32([label]),
        "masks": np.zeros((1, 256, 256), np.float32), "masks_enable": np.int32([0])})
    m, score, _, _ = run(OBJECT_MODELS[2], {
        "image_embeddings": seen[0], "image_pe": pe, "sparse_prompt_embeddings": sparse,
        "dense_prompt_embeddings": dense, "high_res_features1": seen[1], "high_res_features2": seen[2]})
    # one answer when several clicks say what is meant, otherwise the likeliest of three
    best = 0 if box is None and len(at) > 1 else 1 + int(score[0, 1:].argmax())
    if doubts is not None:
        doubts["about"] = {"object": (min(max(1 - float(score[0, best]), 0.0), 1.0), "")}
    logits = cv2.resize(m[0, best], (x.shape[1], x.shape[0]), interpolation=cv2.INTER_CUBIC)
    return snap_edge(x, _sigmoid(logits))


def _no_memory():
    """A constant of SAM 2.1 (tiny) that says no earlier picture is remembered. From Meta's
    checkpoint, Apache 2.0; it isn't part of the model files."""
    global _NO_MEMORY
    if _NO_MEMORY is None:
        _NO_MEMORY = np.load(os.path.join(FOLDER, "sam2.1_tiny_no_memory.npy")).reshape(1, 256, 1, 1)
    return _NO_MEMORY


_NO_MEMORY = None


# ---------------------------------------------------------------- better edges (no AI)
def snap_edge(x, m):
    """Pull a mask's edge to the photo's own edges (guided filter)."""
    import ir_retouch as R
    g = cv2.cvtColor(balanced(x), cv2.COLOR_RGB2GRAY)
    r = max(2.0, max(g.shape) / 250)
    out = np.clip((R.guided_filter(g, m.astype(np.float32), r, 1e-3) - 0.1) / 0.8, 0, 1)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * int(2 * r) + 1,) * 2)      # only near the edge
    return np.where(cv2.dilate(m, k) - cv2.erode(m, k) > 0.05, out, m).astype(np.float32)


def redraw_edge(x, m):
    """Decide the pixels near a sky's edge again by colour: are they more like the sky next to
    them, or like what is next to the sky? Keeps branches out and the gaps between them in."""
    h, w = m.shape
    b = (m > 0.5).astype(np.uint8)
    if not b.any() or b.all():
        return m
    r = max(3, max(h, w) // 50)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1,) * 2)
    far = dict(borderType=cv2.BORDER_REPLICATE)
    sure_in, sure_out = cv2.erode(b, k, **far), 1 - cv2.dilate(b, k, **far)
    near = (sure_in == 0) & (sure_out == 0)
    lab = cv2.cvtColor(balanced(x), cv2.COLOR_RGB2LAB)
    q = 6 * r + 1

    def beside(where):
        f = where.astype(np.float32)
        n = cv2.blur(f, (q, q))
        mu = cv2.blur(lab * f[..., None], (q, q)) / (n[..., None] + 1e-6)
        var = cv2.blur((lab * lab).sum(2) * f, (q, q)) / (n + 1e-6) - (mu * mu).sum(2)
        return mu, np.maximum(var, 4.0), n

    mi, vi, ni = beside(sure_in)
    mo, vo, no = beside(sure_out)
    di, do = ((lab - mi) ** 2).sum(2) / vi, ((lab - mo) ** 2).sum(2) / vo
    # log odds of sky by colour, and what the model said with less and less weight at its edge
    colour = 0.5 * (do - di) + 0.75 * np.log(vo / vi)
    said = 4.0 * (cv2.GaussianBlur(m, (0, 0), r / 2) - 0.5)
    known = (ni > 1e-3) & (no > 1e-3)
    # where sky and ground look almost alike (snow under cloud) single pixels are noise: look wider
    alike = np.exp(-((mi - mo) ** 2).sum(2) / (0.5 * (vi + vo)))[..., None]
    colour = np.clip(colour, -8, 8)[..., None]
    colour = (colour * (1 - alike) + cv2.GaussianBlur(colour, (0, 0), 3)[..., None] * alike)[..., 0]
    p = _sigmoid(colour + said)
    return np.where(near & known, p, m).astype(np.float32)


# ---------------------------------------------------------------- finished masks
def encode(m):
    """A finished mask as PNG bytes."""
    a = np.round(np.clip(m, 0, 1) * 51).astype(np.uint8) * 5         # 52 levels: smaller files
    ok, b = cv2.imencode(".png", a, [cv2.IMWRITE_PNG_COMPRESSION, 9])
    if not ok:
        raise RuntimeError("the mask couldn't be saved")
    return b.tobytes()


def decode(data):
    m = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    return None if m is None else m.astype(np.float32) / 255


read = None                                   # name -> PNG bytes or None; set by unveil/smart_masks.py
_masks = OrderedDict()                        # the last few masks that were read
_masks_lock = threading.Lock()


def layer(name):
    """A finished mask by its name, or None."""
    if not name or read is None:
        return None
    with _masks_lock:
        if name in _masks:
            _masks.move_to_end(name)
            return _masks[name]
    data = read(name)
    m = decode(data) if data else None
    if m is not None:
        with _masks_lock:
            _masks[name] = m
            while len(_masks) > 16:
                _masks.popitem(last=False)
    return m


def missing(adj):
    """The adjustment's smart shapes that have no finished mask (yet)."""
    return [s for s in adj.get("shapes") or [] if s.get("type") == "smart" and layer(s.get("mask")) is None]


def sample(shape, X, Y, bw, bh):
    """The shape's mask at photo positions (X, Y) of a photo of bw x bh, or None."""
    import ir_retouch as R
    m = layer(shape.get("mask"))
    if m is None:
        return None
    ref = shape.get("size") or (bw, bh)
    q = R.place(0, 0, ref, bw, bh)
    if q is None:                             # made on a photo of another shape
        return None
    fx, fy = m.shape[1] / (ref[0] * q[2]), m.shape[0] / (ref[1] * q[2])
    mx = (np.asarray(X, np.float32) + 0.5 - q[0]) * fx + m.shape[1] / 2 - 0.5
    my = (np.asarray(Y, np.float32) + 0.5 - q[1]) * fy + m.shape[0] / 2 - 0.5
    return cv2.remap(m, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE)
