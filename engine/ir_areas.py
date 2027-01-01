"""Looks for parts of a photo (no GUI): each mask can carry a whole look of its own.

Where masks have a look, the recipe is not one line of steps but one branch for the photo's own look and
one for every mask's, each starting from the same photo, blended where the masks say. A mask that is half
there gives half of each look, so a soft edge is a gradient between the two looks, never a third colour.

In an edit the look is part of the mask: {"look": {"name", "params", "steps"}, "look_amount": 100}. It is
kept whole, so an edit stays as it was when a saved look is changed or deleted later.
"""
from __future__ import annotations

import json

import cv2
import numpy as np


def _with_look(params):
    return [a for a in params.get("local") or [] if a.get("on", True) and (a.get("look") or {}).get("name")]


def steps_for(p, action_steps, headroom):
    """The step that blends the looks, or None when no mask has one. p: merged parameters.
    What comes before it is noise reduction; after it the other masks, sharpening, vignette and grain."""
    import ir_color as C
    masks = _with_look(p)
    if not masks:
        return None
    plain = dict(local=[], nr_lum=0, nr_color=0, sharpen=0, vignette=0, grain=0)
    areas = []
    for a in masks:
        q, steps = C.look_params(a["look"], p)
        q.update(plain, look_amount=float(a.get("look_amount", 100)))
        own = {k: v for k, v in a.items() if k not in ("look", "look_amount", "name")}
        areas.append({"steps": C.build_steps(q, steps, headroom), "mask": own})
    return {"op": "areas", "steps": C.build_steps(dict(p, **plain), action_steps, headroom), "areas": areas}


def margin(s, full_width, scale):
    """Extra pixels around a crop that the step needs."""
    import ir_color as C
    import ir_tone as T
    own = C.step_margin(s["steps"], full_width, scale)
    return max([own] + [max(own, C.step_margin(a["steps"], full_width, scale)) + T.local_margin([a["mask"]], full_width, scale)
                        for a in s["areas"]])


def base(img, s, ctx, i):
    """The photo in its own look: what a mask's range of brightness or colour goes by."""
    import ir_color as C
    return C.run_steps(img, s["steps"], dict(ctx, stats=ctx.setdefault("stats", {}).setdefault(i, {}).setdefault("base", {})))


def weights(masks):
    """How much of each look (n, h, w): a later mask lies on top of the ones before it, and where
    masks meet halfway nothing of the photo's own look comes through between them."""
    w, left = [], np.ones_like(masks[0])
    for m in reversed(masks):
        w.append(m * left)
        left = left * (1 - m)
    w = np.stack(w[::-1])
    return w * (np.minimum(np.sum(masks, 0), 1) / np.maximum(w.sum(0), 1e-6))


def _box(m, grow):
    """The part of the picture where m isn't 0, a margin around it: (y0, y1, x0, x1) or None."""
    ys, xs = np.flatnonzero(m.any(1)), np.flatnonzero(m.any(0))
    if not len(ys):
        return None
    return max(0, ys[0] - grow), min(m.shape[0], ys[-1] + 1 + grow), max(0, xs[0] - grow), min(m.shape[1], xs[-1] + 1 + grow)


def op_areas(img, s, ctx, i):
    import ir_color as C
    import ir_retouch as R
    import ir_tone as T
    stats = ctx.setdefault("stats", {}).setdefault(i, {})
    if ctx.get("measure") or "airlight" not in stats:          # every branch measures on the whole photo
        out = C.run_steps(img, s["steps"], dict(ctx, measure=True, stats=stats.setdefault("base", {})))
        for a in s["areas"]:
            C.run_steps(img, a["steps"], dict(ctx, measure=True, stats=stats.setdefault(_key(a), {})))
        ctx = {k: v for k, v in ctx.items() if k != "measure"}
        stats["airlight"] = R.dehaze_stats(out) if any(a["mask"].get("dehaze") for a in s["areas"]) else [0.8, 0.8, 0.8]
    own = None
    if any((a["mask"].get("range") or {}).get("channel", "none") not in (None, "none") for a in s["areas"]):
        own = base(img, s, ctx, i)
    w = weights([T.adjustment_mask(a["mask"], img if own is None else own, ctx) for a in s["areas"]])
    left = np.clip(1 - w.sum(0), 0, 1)
    left[left < 1e-4] = 0
    fw, sc = ctx.get("full_width", img.shape[1]), ctx.get("scale", 1.0)
    ox, oy = ctx.get("origin") or (0, 0)
    out = np.zeros_like(img, np.float32)

    def part(steps, own_stats, box):
        y0, y1, x0, x1 = box
        return C.run_steps(img[y0:y1, x0:x1], steps, dict(ctx, stats=own_stats, origin=(ox + x0, oy + y0)))

    def add(pic, m, box):
        y0, y1, x0, x1 = box
        out[y0:y1, x0:x1] += pic * m[y0:y1, x0:x1, None]

    box = _box(left, C.step_margin(s["steps"], fw, sc))
    if box:
        y0, y1, x0, x1 = box
        add(own[y0:y1, x0:x1] if own is not None else part(s["steps"], stats.setdefault("base", {}), box), left, box)
    c = dict(ctx, airlight=stats["airlight"])
    todo = {}                                                  # a look that several masks have is worked out once
    for a, m in zip(s["areas"], w):
        todo.setdefault(_key(a), []).append((a, m))
    for k, those in todo.items():
        grow = max(C.step_margin(a["steps"], fw, sc) + T.local_margin([a["mask"]], fw, sc) for a, _ in those)
        box = _box(sum(m for _, m in those), grow)
        if box is None:
            continue
        pic = part(those[0][0]["steps"], stats.setdefault(k, {}), box)
        for a, m in those:
            add(T.apply_adjust(pic, a["mask"], dict(c, origin=(ox + box[2], oy + box[0]))), m, box)
    return np.clip(out, 0, 1)


def _key(a):
    return json.dumps(a["steps"], sort_keys=True, default=str)
