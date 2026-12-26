"""Fill a painted area from its surroundings (no AI): remove a person, a sign or a power line.

Patch matching in the way of Wexler, Shechtman and Irani ("Space-Time Completion of Video",
2007) with the random search of Barnes et al. ("PatchMatch", 2009): from a very small copy of
the surroundings up to the photo itself, every pixel of the area looks for the place outside it
whose small neighbourhood fits best, and the area is put together from those places. What ends
up in the photo are real pixels of the same photo, with their grain. The same photo, strokes and
try number always give the same result, so preview, export and batch agree."""
import hashlib
import threading

import cv2
import numpy as np

HALF = 3                           # patches of 7 x 7 pixels
_D = np.arange(-HALF, HALF + 1)
WORK_PIXELS = 14000                # the search is done on a copy where the area has at most this many pixels
CONTEXT = 1.0                      # surroundings searched: this many times the area's size on each side


def _offsets(w):
    return (_D[:, None] * w + _D[None, :]).ravel()


class _Level:
    """One size of the picture: what to fill (targets), and where from (sources)."""

    def __init__(self, img, hole):
        self.h, self.w = hole.shape
        self.img, self.hole = img, hole
        k = np.ones((2 * HALF + 1, 2 * HALF + 1), np.uint8)
        near = cv2.dilate(hole.astype(np.uint8), k) > 0
        inside = np.zeros_like(hole)
        inside[HALF:self.h - HALF, HALF:self.w - HALF] = True
        self.src_ok = inside & ~near
        self.t = np.flatnonzero(near & inside)            # patches with a pixel of the area in them
        self.index = np.full(self.h * self.w, -1, np.int64)
        self.index[self.t] = np.arange(len(self.t))
        self.off = _offsets(self.w)
        self.sources = np.flatnonzero(self.src_ok)

    def features(self):
        """Colours, and how they change: fits texture and edges, not only brightness."""
        g = self.img.mean(2)
        gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=1, borderType=cv2.BORDER_REFLECT_101)
        gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=1, borderType=cv2.BORDER_REFLECT_101)
        return np.dstack([self.img, gx, gy]).reshape(-1, 5).astype(np.float32)


def _search(lv, nnf, rng, rounds, radius):
    """Improve every target's source. nnf: flat source position per target. Returns the misfits."""
    f = lv.features()
    want = f[lv.t[:, None] + lv.off]                      # (n, 49, 5)
    ty, tx = np.divmod(lv.t, lv.w)
    far = 0.02 / max(lv.h, lv.w) ** 2                     # nearer places first, when they fit as well

    def cost(which, s):
        d = f[s[:, None] + lv.off] - want[which]
        sy, sx = np.divmod(s, lv.w)
        return np.einsum("ijk,ijk->i", d, d) / d.shape[1] + \
            far * ((sy - ty[which]) ** 2 + (sx - tx[which]) ** 2) * 0.01
    everyone = np.arange(len(nnf))
    best = cost(everyone, nnf)

    def attempt(which, s):
        ok = lv.src_ok.ravel()[s]
        which, s = which[ok], s[ok]
        if len(which):
            c = cost(which, s)
            better = c < best[which]
            nnf[which[better]], best[which[better]] = s[better], c[better]
    size = lv.h * lv.w
    for r in range(rounds):
        for step in ((4, 1) if r == 0 else (1,)):
            for d in (step, -step, step * lv.w, -step * lv.w):
                at = lv.t - d                             # my neighbour's source, moved along with me
                ok = (at >= 0) & (at < size)
                nb = np.where(ok, lv.index[np.clip(at, 0, size - 1)], -1)
                who = np.flatnonzero(nb >= 0)
                s = nnf[nb[who]] + d
                ok = (s >= 0) & (s < size)
                attempt(who[ok], s[ok])
        reach = float(radius)
        while reach >= 1:
            sy, sx = np.divmod(nnf, lv.w)
            y = np.clip(sy + np.rint(rng.uniform(-reach, reach, len(nnf))).astype(np.int64), 0, lv.h - 1)
            x = np.clip(sx + np.rint(rng.uniform(-reach, reach, len(nnf))).astype(np.int64), 0, lv.w - 1)
            attempt(everyone, y * lv.w + x)
            reach /= 2.5
    return best


def _vote(lv, nnf, best, sharp=1.0):
    """Each pixel of the area: the average of what the patches over it say, good fits counting most."""
    sigma = max(float(np.percentile(best, 60)), 1e-7) / sharp
    weight = np.exp(-np.minimum(best / sigma, 30)) + 1e-9
    want = np.flatnonzero(lv.hole)
    got, good = _said(lv, nnf, weight, want)
    out = lv.img.copy()
    out.reshape(-1, 3)[want[good]] = got[good]
    return out


def _said(lv, nnf, weight, want):
    """What the patches over these pixels say their colour is: (n, 3), and where any does."""
    total, n = np.zeros((len(want), 3), np.float64), np.zeros(len(want), np.float64)
    flat = lv.img.reshape(-1, 3)
    size = lv.h * lv.w
    for d in lv.off:
        at = want - d                                     # the patch that has this pixel at place d
        t = np.where((at >= 0) & (at < size), lv.index[np.clip(at, 0, size - 1)], -1)
        ok = t >= 0
        w = np.where(ok, weight[t], 0)
        total += flat[np.where(ok, nnf[t] + d, 0)] * w[:, None]
        n += w
    return (total / np.maximum(n, 1e-12)[:, None]).astype(np.float32), n > 0


def _spread(v, w):
    """Values known in some places (weight w), carried smoothly over all of them (pull-push)."""
    h, wd = w.shape
    if min(h, wd) <= 2:
        return np.broadcast_to((v * w[..., None]).sum((0, 1)) / max(float(w.sum()), 1e-6), v.shape).astype(np.float32)
    size = ((wd + 1) // 2, (h + 1) // 2)
    n = cv2.resize(w, size, interpolation=cv2.INTER_AREA)
    a = cv2.resize(v * w[..., None], size, interpolation=cv2.INTER_AREA) / np.maximum(n, 1e-6)[..., None]
    up = cv2.resize(_spread(a.astype(np.float32), np.minimum(n * 4, 1)), (wd, h), interpolation=cv2.INTER_LINEAR)
    k = np.minimum(w, 1)[..., None]
    return (v * k + up * (1 - k)).astype(np.float32)


def _match_edge(lv, nnf):
    """How much brighter or darker the pieces are than the photo along the edge of the area, carried
    smoothly inwards: a sky that gets darker to one side has no step where the filling begins."""
    ring = cv2.dilate(lv.hole.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    want = np.flatnonzero(ring & ~lv.hole)
    got, good = _said(lv, nnf, np.ones(len(nnf), np.float32), want)
    d = lv.img.reshape(-1, 3)[want] - got
    v, w = np.zeros_like(lv.img), np.zeros(lv.hole.shape, np.float32)
    v.reshape(-1, 3)[want] = d
    w.ravel()[want] = good * np.exp(-(np.abs(d).max(1) / 0.06) ** 2)     # (not where the things differ)
    if w.sum() < 1:
        return np.zeros_like(v)
    v = cv2.GaussianBlur(v * w[..., None], (0, 0), 2.0) / np.maximum(cv2.GaussianBlur(w, (0, 0), 2.0), 1e-3)[..., None]
    return cv2.GaussianBlur(_spread(v, w), (0, 0), 1.5)


def _smooth_start(img, hole):
    """The area filled with the colours around it, blurred in."""
    return np.where(hole[..., None], _spread(img, (~hole).astype(np.float32)), img).astype(np.float32)


def _shrink(img, hole, w, h):
    """A smaller copy; colours of the area don't leak into its surroundings."""
    keep = (~hole).astype(np.float32)
    n = cv2.resize(keep, (w, h), interpolation=cv2.INTER_AREA)
    a = cv2.resize(img * keep[..., None], (w, h), interpolation=cv2.INTER_AREA) / np.maximum(n, 1e-3)[..., None]
    return a.astype(np.float32), n < 0.6


def _carry(small, nnf, big):
    """The sources found on a smaller copy, on a bigger one."""
    ty, tx = np.divmod(big.t, big.w)
    fy, fx = small.h / big.h, small.w / big.w
    y = np.clip(((ty + 0.5) * fy).astype(np.int64), HALF, small.h - 1 - HALF)
    x = np.clip(((tx + 0.5) * fx).astype(np.int64), HALF, small.w - 1 - HALF)
    # a target of the big copy may just miss the small one's: take the nearest
    miss = (small.index.reshape(small.h, small.w) < 0).astype(np.uint8)
    _, lab = cv2.distanceTransformWithLabels(miss, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    of_label = np.zeros(int(lab.max()) + 1, np.int64)
    zero = np.flatnonzero(miss.ravel() == 0)
    of_label[lab.ravel()[zero]] = zero
    at = of_label[lab[y, x]]
    sy, sx = np.divmod(nnf[small.index[at]], small.w)
    ay, ax = np.divmod(at, small.w)
    y = np.clip(ty + np.rint((sy - ay) / fy).astype(np.int64), HALF, big.h - 1 - HALF)
    x = np.clip(tx + np.rint((sx - ax) / fx).astype(np.int64), HALF, big.w - 1 - HALF)
    s = y * big.w + x
    bad = ~big.src_ok.ravel()[s]
    if bad.any():                                         # not a whole patch outside the area: the nearest that is
        _, lab = cv2.distanceTransformWithLabels((~big.src_ok).astype(np.uint8), cv2.DIST_L2, 5,
                                                 labelType=cv2.DIST_LABEL_PIXEL)
        of_label = np.zeros(int(lab.max()) + 1, np.int64)
        of_label[lab.ravel()[big.sources]] = big.sources
        s[bad] = of_label[lab.ravel()[s[bad]]]
    return s


def fill(img, hole, seed=0):
    """img: float RGB of the area and its surroundings; hole: bool. Returns a copy with it filled."""
    img = np.ascontiguousarray(img, np.float32)
    hole = np.asarray(hole, bool)
    if not hole.any() or hole.all():
        return img.copy()
    rng = np.random.default_rng(20240 + int(seed))
    top = max(float(np.percentile(img[~hole], 99)), 1e-4)
    a = np.sqrt(np.clip(img / top, 0, 4))                 # differences in the dark count too
    h, w = hole.shape
    s = min(1.0, float(np.sqrt(WORK_PIXELS / hole.sum())), 900 / max(h, w))
    sizes, f = [], s
    thick = float(cv2.distanceTransform(np.pad(hole, 1).astype(np.uint8), cv2.DIST_L2, 5).max()) * s
    while True:
        sizes.append((max(1, round(w * f)), max(1, round(h * f))))
        if thick < 2.5 or min(w, h) * f / 2 < 6 * HALF:
            break
        f /= 2
        thick /= 2
    sizes.reverse()
    small = nnf = None
    for i, (lw, lh) in enumerate(sizes):
        lv = _Level(*((a, hole) if (lw, lh) == (w, h) else _shrink(a, hole, lw, lh)))
        if not len(lv.sources) or not len(lv.t):
            small = None
            continue
        if small is None:
            lv.img = _smooth_start(lv.img, lv.hole)
            nnf = rng.choice(lv.sources, len(lv.t))
            passes, rounds, radius = 6, 4, max(lh, lw)
        else:
            nnf = _carry(small, nnf, lv)
            lv.img = _vote(lv, nnf, np.ones(len(nnf), np.float32))
            last = i == len(sizes) - 1
            passes, rounds, radius = (2, 1, 6) if last else (3, 2, max(4, max(lh, lw) // 8))
        for k in range(passes):
            best = _search(lv, nnf, rng, rounds, radius)
            lv.img = _vote(lv, nnf, best, 1.0 + 2.0 * k / max(passes - 1, 1))
        small = lv
    if small is None:                                     # nothing around it to copy
        out = _smooth_start(a, hole)
    else:
        out = small.img if (small.w, small.h) == (w, h) else _assemble(a, hole, small, nnf, best)
        out = np.maximum(out + cv2.resize(_match_edge(small, nnf), (w, h), interpolation=cv2.INTER_LINEAR), 0)
    return np.where(hole[..., None], out * out * top, img).astype(np.float32)


def _assemble(a, hole, small, nnf, best):
    """The area at the photo's size, from sources found on a smaller copy: whole pieces of
    the photo, joined softly where neighbouring pieces come from different places."""
    h, w = hole.shape
    ys, xs = np.nonzero(hole)
    fy, fx = small.h / h, small.w / w
    total, n = np.zeros((len(ys), 3), np.float32), np.zeros(len(ys), np.float32)
    sigma = max(float(np.percentile(best, 60)), 1e-7) / 3
    weight = (np.exp(-np.minimum(best / sigma, 30)) + 1e-6).astype(np.float32)
    # the four nearest places of the small copy, weighted by distance (as when enlarging a picture)
    gy, gx = (ys + 0.5) * fy - 0.5, (xs + 0.5) * fx - 0.5
    y0, x0 = np.floor(gy).astype(np.int64), np.floor(gx).astype(np.int64)
    sy, sx = np.divmod(nnf, small.w)
    ty, tx = np.divmod(small.t, small.w)
    dy, dx = np.rint((sy - ty) / fy).astype(np.int64), np.rint((sx - tx) / fx).astype(np.int64)
    for j in (0, 1):
        for i in (0, 1):
            y, x = np.clip(y0 + j, 0, small.h - 1), np.clip(x0 + i, 0, small.w - 1)
            t = small.index[y * small.w + x]
            ok = t >= 0
            py, px = ys + dy[t], xs + dx[t]
            ok &= (py >= 0) & (py < h) & (px >= 0) & (px < w)
            py, px = np.where(ok, py, 0), np.where(ok, px, 0)
            ok &= ~hole[py, px]
            wt = np.where(ok, (1 - np.abs(gy - y0 - j)) * (1 - np.abs(gx - x0 - i)) * weight[t], 0).astype(np.float32)
            total += a[py, px] * wt[:, None]
            n += wt
    rough = cv2.resize(small.img, (w, h), interpolation=cv2.INTER_CUBIC)[ys, xs]
    good = n > 1e-9
    out = a.copy()
    out[ys, xs] = np.where(good[:, None], total / np.maximum(n, 1e-9)[:, None], np.maximum(rough, 0))
    return out


# ------------------------------------------------------- strokes on the photo
def stroke_mask(strokes, box, to_px, k):
    """The painted area inside box (x0, y0, x1, y1): bool. to_px(x, y): a stored point on the photo."""
    x0, y0, x1, y1 = box
    m = np.zeros((y1 - y0, x1 - x0), np.uint8)
    for st in strokes:
        pts = np.array([to_px(*p) for p in st["pts"]], np.float64) - (x0, y0)
        q = np.rint(pts * 8).astype(np.int32)
        r = max(1.0, float(st["r"]) * k)
        if len(q) > 1:
            cv2.polylines(m, [q.reshape(-1, 1, 2)], False, 1, max(1, int(round(2 * r))), cv2.LINE_8, 3)
        for p in q:
            cv2.circle(m, (int(p[0]), int(p[1])), int(round(r * 8)), 1, -1, cv2.LINE_8, 3)
    return m > 0


def area(strokes, w, h, to_px, k):
    """((x0, y0, x1, y1) of the area with its surroundings, the area as a bool mask), or None."""
    lo, hi = np.full(2, np.inf), np.full(2, -np.inf)
    for st in strokes or []:
        p = np.array([to_px(*q) for q in st["pts"]], np.float64)
        r = max(1.0, float(st["r"]) * k) + 1
        lo, hi = np.minimum(lo, p.min(0) - r), np.maximum(hi, p.max(0) + r)
    if not np.isfinite(lo).all():
        return None
    pad = max(48.0, CONTEXT * float(max(hi - lo)))
    x0, y0 = (int(v) for v in np.maximum(0, np.floor(lo - pad)))
    x1, y1 = (int(v) for v in np.minimum((w, h), np.ceil(hi + pad)))
    if x1 - x0 < 4 * HALF or y1 - y0 < 4 * HALF:
        return None
    mask = stroke_mask(strokes, (x0, y0, x1, y1), to_px, k)
    return ((x0, y0, x1, y1), mask) if mask.any() else None


_KEPT, _LOCK, KEEP = {}, threading.Lock(), 24             # results: they take seconds, and are needed at every change


def fill_kept(img, hole, seed=0):
    """fill(), remembered for the same pixels and area."""
    d = hashlib.blake2b(np.ascontiguousarray(img).tobytes(), digest_size=16)
    d.update(np.packbits(hole).tobytes())
    d.update(repr((hole.shape, int(seed))).encode())
    key = d.digest()
    with _LOCK:
        got = _KEPT.pop(key, None)
        if got is not None:
            _KEPT[key] = got
    if got is None:
        got = fill(img, hole, seed)[hole]
        with _LOCK:
            _KEPT[key] = got
            while len(_KEPT) > KEEP or (len(_KEPT) > 1 and sum(v.nbytes for v in _KEPT.values()) > 3e8):
                del _KEPT[next(iter(_KEPT))]
    out = np.array(img, np.float32)
    out[hole] = got
    return out
