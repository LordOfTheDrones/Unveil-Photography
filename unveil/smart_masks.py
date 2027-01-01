"""Smart masks (sky, clouds, plants and the other parts of a photo, background, subject, an object): the models they need, where finished
masks are kept, and finding them again on another photo. No GUI here; see ir_smart.py for how
a mask is made and models.py for the download.

In an edit a smart mask is a shape of a local adjustment:
    {"type": "smart", "kind": "sky", "mask": "<name of the finished mask>", "size": [w, h]}
"background" is the subject's mask with "invert". An object also has its "box" and "points", as
fractions of the photo. Without "mask" it has yet to be found on this photo."""
from __future__ import annotations

import copy
import hashlib
import json
import re

import ir_parts as P
import ir_smart as S

from . import core, models

_AILIA = "https://storage.googleapis.com/ailia-models/segment-anything-2.1/"
PACK = models.Pack("masks", "Smart masks", (
    models.File(S.SKY_MODELS[0], "", "54bbc88ccd6282ce5af494b882df5f80810dc1d0ff843d3fbb49e1689130e528", 12488619),
    models.File(S.SKY_MODELS[1], "", "12bc4ecbd4c2b8eea1b3fc8c71dad23c09dd914378173fd4e1bd0653bb1a0444", 12488619),
    models.File(S.SUBJECT_MODEL, "https://github.com/danielgatis/rembg/releases/download/v0.0.0/silueta.onnx",
                "75da6c8d2f8096ec743d071951be73b4a8bc7b3e51d9a6625d63644f90ffeedb", 44173029),
    models.File(S.OBJECT_MODELS[0], _AILIA + "image_encoder_hiera_t_2.1.onnx",
                "636c759b11d908bbe922242aef535d16211bcf440df570b90ff3bf3cba9e88f1", 109463902),
    models.File(S.OBJECT_MODELS[1], _AILIA + "prompt_encoder_hiera_t_2.1.onnx",
                "7c96372e3e703c866f6863267d4898d3723916bcd58f35aff30eb2f6dbce9087", 90863),
    models.File(S.OBJECT_MODELS[2], _AILIA + "mask_decoder_hiera_t_2.1.onnx",
                "06e2b968c94398578825347389bb59653016ebf2e0abee59eb614f0301356643", 16940065)),
    licence="Apache 2.0 (subject and objects), AGPL-3.0 (sky, ships with Unveil)",
    credit="Subject: Silueta, a smaller U-2-Net (Xuebin Qin and others). Objects: Segment Anything 2.1 by Meta, "
           "converted by axinc-ai. Sky: YOLO26 by Ultralytics, for nights trained further for Unveil.",
    link="https://github.com/xuebinqin/U-2-Net  https://github.com/facebookresearch/sam2  "
         "https://github.com/ultralytics/ultralytics")
NEEDS = {**{k: S.SKY_MODELS for k in S.PARTS}, "subject": (S.SUBJECT_MODEL,), "background": (S.SUBJECT_MODEL,), "object": S.OBJECT_MODELS}
NAMES = {"sky": "Sky", "clearsky": "Clear sky", "clouds": "Clouds", "plants": "Plants", "ground": "Ground", "walls": "Walls",
         "poles": "Poles and wires", "water": "Water", "people": "People", "subject": "Subject", "background": "Background", "object": "Object"}


ONE = ("sky", "subject", "background", "object")           # the kinds the phone app can find
SOFT = {"poles": 0.05}                                     # how soft a part's edge starts, in % of the photo's long side
SOFT_USUAL = 0.2
LEAST = {"poles": 0.0004, "water": 0.015, "people": 0.002}     # a smaller share of the photo isn't worth a mask
LEAST_USUAL = 0.005
# With more doubt than this a mask is marked as one to check. Measured on photos with parts and things marked by hand
# (COCO): of 37 parts that were more than a fifth wrong it marked 27, and 20 of 145 good ones
UNSURE = {"subject": 0.25, "object": 0.2}
UNSURE_USUAL = 0.35


# ---------------------------------------------------------------- finished masks
def folder():
    d = core.data_dir() / "develop" / "masks"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read(name):
    if not re.fullmatch(r"[0-9a-f]{20}", str(name)):
        return None
    try:
        return (folder() / f"{name}.png").read_bytes()
    except OSError:
        return None


S.read = _read


def keep(m):
    """Save a finished mask; its name. The same mask is only kept once."""
    data = S.encode(m)
    return take(hashlib.sha256(data).hexdigest()[:20], data)


def take(name, data):
    """Keep a finished mask that is a PNG already, such as one from an edit file."""
    f = folder() / f"{name}.png"
    if not f.exists():
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(f)
    return name


# ---------------------------------------------------------------- finding them
class Finder:
    """Finds masks on one photo (as developed and lens-corrected, before it is straightened).
    Remembers what is slow to work out. Use it from a background thread."""

    def __init__(self, img):
        self.size = [int(img.shape[1]), int(img.shape[0])]
        self.x = S.working_copy(img)
        self._found, self._seen = {}, None
        self._about = {}                                   # kind -> (how doubtful, what it may be instead, the places' name)

    def parts(self):
        """Find every part at once: [(kind, the finished mask's name, share)], those worth a mask."""
        if "parts" not in self._found:
            doubts = {}
            got = P.find_parts(self.x, models.run, doubts)
            whole = got.get("sky") if "sky" in got else got["clearsky"] + got["clouds"]
            got.pop("rest")
            self._found["parts"] = [k for k in S.PARTS if k in got and
                                    float(got[k].mean()) >= LEAST.get(k, LEAST_USUAL)]
            got["sky"] = whole
            got.setdefault("clearsky", whole)
            got.setdefault("clouds", whole * 0)
            for k, m in got.items():
                self._found[k] = keep(m), float(m.mean())
            self._note(doubts)
            if "sky" not in self._about:                   # clouds and clear sky are one to the model
                parts = [self._about[k] for k in ("clearsky", "clouds") if k in self._about]
                if parts:
                    self._about["sky"] = max(parts)
        return [(k, *self._found[k]) for k in self._found["parts"]]

    def _note(self, doubts):
        where = keep(doubts["map"]) if doubts.get("map") is not None and doubts["map"].any() else ""
        for k, (much, other) in (doubts.get("about") or {}).items():
            self._about[k] = much, other, where

    def doubt(self, kind):
        """What a shape of this kind, just found, keeps about how sure that was: {} or "unsure" (0..1),
        "maybe" (the kind it may be instead) and "doubts" (a mask of the doubtful places)."""
        much, other, where = self._about.get("subject" if kind == "background" else kind, (0, "", ""))
        return {k: v for k, v in (("unsure", round(float(much), 3)), ("maybe", other), ("doubts", where)) if v}

    def find(self, kind, box=None, points=()):
        """The finished mask's name, and how much of the photo it covers (0..1). For a background
        that is the subject's."""
        if kind == "object":
            if self._seen is None:
                self._seen = S.look_at(self.x, models.run)
            doubts = {}
            m = S.find_object(self.x, self._seen, models.run, box, points, doubts)
            self._note(doubts)
            return keep(m), float(m.mean())
        kind = "subject" if kind == "background" else kind
        if kind not in self._found:
            if kind in S.PARTS and models.gives_scores():
                self.parts()
            else:
                if kind not in ONE:
                    raise RuntimeError(f"{NAMES.get(kind, kind)} can't be found here")
                doubts = {}
                m = S.find_sky(self.x, models.run) if kind == "sky" else S.find_subject(self.x, models.run, doubts)
                self._note(doubts)
                self._found[kind] = keep(m), float(m.mean())
        return self._found[kind]

    def fill(self, shape):
        """Find the mask of a smart shape and write it into the shape."""
        shape["mask"], share = self.find(shape.get("kind"), shape.get("box"), shape.get("points") or ())
        shape["size"] = list(self.size)
        took(shape, self.doubt(shape.get("kind")))
        return share


def new_shape(kind):
    return {"type": "smart", "kind": kind, **({"invert": True} if kind == "background" else {})}


# ---------------------------------------------------------------- masks that may be wrong
def took(shape, found):
    """Put what was found in the shape; what it kept about an earlier mask goes."""
    for k in ("unsure", "maybe", "doubts", "checked"):
        shape.pop(k, None)
    shape.update(found)
    return shape


def doubtful(a):
    """The smart shapes of an adjustment that may be wrong and that nobody has said are right."""
    return [s for s in (a or {}).get("shapes") or [] if s.get("type") == "smart" and s.get("mask") and not s.get("checked")
            and float(s.get("unsure") or 0) > UNSURE.get("subject" if s.get("kind") == "background" else s.get("kind"), UNSURE_USUAL)]


def why(a):
    """What to say about a mask that may be wrong, or ""."""
    out = []
    for s in doubtful(a):
        kind = s.get("kind")
        if kind == "object":
            out.append("This object may not be right. Use Edit shapes to click on what is missing and right-click what is too much.")
        elif kind in ("subject", "background"):
            out.append("It isn't clear what the subject of this photo is, so this mask may be wrong.")
        else:
            other = s.get("maybe")
            other = {"other": "something else"}.get(other, NAMES.get(other, "").lower())
            out.append(f"{NAMES.get(kind, 'Mask')} may be wrong: about {max(5, round(float(s['unsure']) * 20) * 5)}% of this mask is doubtful"
                       + (f" and may be {other}." if other else "."))
    return " ".join(dict.fromkeys(out))


def say_right(a):
    """Somebody has looked at the mask, and it is right."""
    for s in doubtful(a):
        s["checked"] = True


def places(local):
    """[(the shapes of a mask, its doubtful places as shapes)] for what hasn't been checked. What the
    brush takes out of the mask isn't doubtful any more."""
    return [(a["shapes"], [dict(s, mask=s["doubts"])]) for a in local or [] if a.get("on", True) for s in a.get("shapes") or []
            if s.get("type") == "smart" and s.get("mask") and s.get("doubts") and not s.get("checked")]


def key(shape):
    """What a smart shape looks for: two with the same key have the same mask on one photo."""
    kind = "subject" if shape.get("kind") == "background" else shape.get("kind")
    return json.dumps([kind, shape.get("box"), [list(p) for p in shape.get("points") or []]])


def _smart(params):
    return [s for a in (params or {}).get("local") or [] for s in a.get("shapes") or [] if s.get("type") == "smart"]


def waiting(params, only_on=False):
    """The smart shapes whose mask has yet to be found (or whose file is gone)."""
    return [s for a in (params or {}).get("local") or [] if a.get("on", True) or not only_on for s in S.missing(a)]


def ready_to_render(params, img, unsure=None):
    """params with every smart mask found on this photo. img: as for Finder. Raises an error that
    can be shown when that needs models that aren't here. unsure: a list that gets the names of those
    found now that may be wrong."""
    if not waiting(params, True):
        return params
    if not PACK.works_here:
        raise RuntimeError("this edit has a smart mask. " + models.not_here())
    if not PACK.ready():
        raise RuntimeError("this edit has a smart mask, and the models for it aren't downloaded (Develop > Masks)")
    params = copy.deepcopy(params)
    f = Finder(img)
    todo = waiting(params, True)
    for s in todo:
        f.fill(s)
    if unsure is not None:
        unsure += [a.get("name", "Mask") for a in params.get("local") or [] if a.get("on", True) and any(s is t for s in doubtful(a) for t in todo)]
    return params


def for_another_photo(params):
    """params as they should go to another photo: its own sky or subject is found there. An object
    keeps its place, as drawn shapes do."""
    if any(s.get("kind") in S.AUTO for s in _smart(params)):
        params = copy.deepcopy(params)
        for s in _smart(params):
            if s.get("kind") in S.AUTO:
                took(s, {})
                s.pop("mask", None)
                s.pop("size", None)
    return params


def placed(local):
    """Whether any of these adjustments has something at a place of its own on the photo."""
    return any(s.get("type") != "smart" or s.get("kind") == "object" for a in local or [] for s in a.get("shapes") or [])
