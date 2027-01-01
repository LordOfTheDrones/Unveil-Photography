"""Ready-made settings for a mask's sliders, for what infrared photos usually need, and your own.
No GUI here. A preset sets every slider of "Change inside the mask" and nothing about where the mask is;
your own ones also keep the mask's look."""
from __future__ import annotations

import copy
import json

from ir_files import write_text

from . import core

KEYS = ("exposure", "contrast", "highlights", "shadows", "saturation", "hue", "temp", "tint", "clarity", "dehaze",
        "sharpness", "color", "color_hue")
SKY, PLANTS, BUILT = ("sky", "clearsky"), ("plants",), ("ground", "walls", "poles")
# (name, the kinds of mask it is made for, what it sets; everything else goes to 0)
PRESETS = [
    ("Deep blue sky", SKY, dict(color=75, color_hue=214, exposure=-0.45, contrast=15)),
    ("Soft blue sky", SKY, dict(color=50, color_hue=208)),
    ("Turquoise sky", SKY, dict(color=65, color_hue=185, exposure=-0.25, contrast=10)),
    ("Sunset sky", SKY, dict(color=60, color_hue=24, exposure=-0.2, contrast=12)),
    ("Black sky", SKY, dict(saturation=-100, exposure=-1.6, contrast=25)),
    ("Clean white clouds", ("clouds",), dict(saturation=-90, exposure=0.25, highlights=-15, clarity=15)),
    ("Stormy clouds", ("clouds", "sky"), dict(saturation=-60, exposure=-0.45, contrast=25, clarity=45, dehaze=20)),
    ("Soft clouds", ("clouds",), dict(saturation=-80, exposure=0.15, clarity=-45)),
    ("Warm clouds", ("clouds",), dict(color=40, color_hue=32, exposure=0.1)),
    ("Snow-white leaves", PLANTS, dict(saturation=-100, exposure=0.4, contrast=8)),
    ("Golden leaves", PLANTS, dict(color=70, color_hue=44, exposure=0.1, contrast=8)),
    ("Pink leaves", PLANTS, dict(color=60, color_hue=338, exposure=0.15)),
    ("Aerochrome red leaves", PLANTS, dict(color=95, color_hue=350, exposure=-0.15, contrast=15)),
    ("Ice blue leaves", PLANTS, dict(color=45, color_hue=200, exposure=0.25)),
    ("Green leaves", PLANTS, dict(color=60, color_hue=100, exposure=-0.15)),
    ("Warm stone", BUILT, dict(color=40, color_hue=30, clarity=15)),
    ("Cool slate", BUILT, dict(color=35, color_hue=216, exposure=-0.15, clarity=15)),
    ("Plain grey", BUILT, dict(saturation=-100)),
    ("Dark and quiet", BUILT, dict(saturation=-50, exposure=-0.7, contrast=-10)),
    ("Deep water", ("water",), dict(color=65, color_hue=200, exposure=-0.4, contrast=12)),
    ("Brighter", (), dict(exposure=0.5)),
    ("Darker", (), dict(exposure=-0.5)),
    ("More punch", (), dict(contrast=20, clarity=25, saturation=20)),
    ("Black and white", (), dict(saturation=-100, contrast=12)),
]


def _file():
    return core.data_dir() / "mask_presets.json"


def own():
    """{name: {"values", "look", "look_amount"}} of the presets you saved."""
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
        return {str(k): v for k, v in d.items() if isinstance(v, dict) and isinstance(v.get("values"), dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def save(name, adj):
    d = own()
    d[name] = {"values": values(adj), "look": copy.deepcopy(adj.get("look")), "look_amount": adj.get("look_amount", 100)}
    write_text(_file(), json.dumps(d, indent=1))


def delete(name):
    d = own()
    if d.pop(name, None) is not None:
        write_text(_file(), json.dumps(d, indent=1))


def values(adj):
    """The sliders of an adjustment that do something."""
    return {k: float(adj[k]) for k in KEYS if adj.get(k)}


def order(kinds):
    """(made for these kinds of mask, all others), each a list of names."""
    first = [n for n, k, _ in PRESETS if set(k) & set(kinds)]
    plain = [n for n, k, _ in PRESETS if not k]
    return first + plain, [n for n, k, _ in PRESETS if k and n not in first]


def apply(adj, name, mine=False):
    """Set the sliders of an adjustment to a preset."""
    got = own().get(name) if mine else {"values": next(v for n, _, v in PRESETS if n == name)}
    if got is None:
        return False
    for k in KEYS:
        adj[k] = float(got["values"].get(k, 0))
    if mine:
        adj["look"], adj["look_amount"] = copy.deepcopy(got.get("look")), got.get("look_amount", 100)
    return True
