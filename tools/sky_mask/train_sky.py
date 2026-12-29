"""How Models/sky_night_yolo26s_fp16.onnx was made from the sky model beside it (AGPL-3.0, like the model).

Unveil doesn't need this. It is here so that anyone can see how the model was changed, or change it again:
    pip install torch ultralytics opencv-python onnx onnxconverter-common
    python train_sky.py FOLDER        about 2 GB; about 30 minutes on 4 processor cores
FOLDER gets the photos of photos.json (Open Images V7, CC BY 2.0, https://storage.googleapis.com/openimages),
the weights after each run, and sky_night_yolo26s_fp16.onnx.

No photo was marked by hand to train on. In daylight photos the model as Ultralytics made it says where the
sky is. Starry nights are made from them: the ground is darkened and the sky replaced with one from "stars",
photos chosen because they are all sky. Unveil uses both models (find_sky in engine/ir_smart.py): this one finds
nearly every starry sky, but is worse than the first at a plain black sky behind lit buildings.
"""
import json
import random
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
import torch
import torch.nn.functional as F
from ultralytics import YOLO

SKY = 2                                                    # ADE20K's class number
# steps, learning rate, sizes, photos at once, and how often each kind of photo is shown
RUNS = [(700, 2e-4, (448,), 6, dict(day=.30, night=.32, stars=.10, none=.28)),
        (900, 1.5e-4, (512, 576, 640), 5, dict(day=.28, snow=.12, night=.22, stars=.08, none=.12, texture=.18))]
R, RN = random.Random(1), np.random.default_rng(1)


def download(folder, kinds):
    def one(at):
        kind, split, name = at
        to = folder / kind / f"{name}.jpg"
        if not to.exists():
            to.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(f"https://open-images-dataset.s3.amazonaws.com/{split}/{name}.jpg", to)
    with ThreadPoolExecutor(16) as pool:
        list(pool.map(one, [(k, *p.split("/")) for k, photos in kinds.items() for p in photos]))


def stretch(g):
    a, b = np.percentile(g[::3, ::3], (0.5, 99.5))
    return np.clip((g - a) / max(b - a, 1e-4), 0, 1)


def page(g, size):
    """The way Unveil gives a photo to the model (engine/ir_smart.py): in the top left of a grey square."""
    z = size / max(g.shape)
    h, w = round(g.shape[0] * z), round(g.shape[1] * z)
    p = np.full((size, size), 114 / 255, np.float32)
    p[:h, :w] = cv2.resize(g, (w, h), interpolation=cv2.INTER_AREA if z < 1 else cv2.INTER_LINEAR)
    return p, h, w


def logits(model, x):
    z = model(x)
    return z[0] if isinstance(z, (tuple, list)) else z


def with_masks(folder, kind, model):
    """[(photo, 0..255 sky)] at 640 pixels, the sky as the model finds it before it is trained further"""
    out = []
    for f in sorted((folder / kind).glob("*.jpg")):
        x = cv2.cvtColor(cv2.imread(str(f)), cv2.COLOR_BGR2RGB)
        z = 640 / max(x.shape)
        x = cv2.resize(x, None, fx=z, fy=z, interpolation=cv2.INTER_AREA)
        g = cv2.cvtColor(np.dstack([stretch(c) for c in cv2.split(np.float32(x) / 255)]).astype(np.float32),
                         cv2.COLOR_RGB2GRAY)
        p, h, w = page(g, 640)
        with torch.inference_mode():
            y = F.interpolate(logits(model, torch.tensor(p)[None, None].repeat(1, 3, 1, 1)), size=(640, 640),
                              mode="bilinear", align_corners=False)[0].argmax(0).numpy()
        out.append((x[:h, :w], np.uint8(y[:h, :w] == SKY) * 255))
    return out


def grey(x):
    """A colour photo in greyscale: as usual, or about as an infrared camera sees it (bright leaves, dark sky)."""
    x = x.astype(np.float32) / 255
    if R.random() < .5:
        return x @ np.float32([.299, .587, .114])
    g = x @ np.float32(RN.dirichlet([1, 1, 1]))
    if R.random() < .5:
        r, gr, b = cv2.split(x)
        g = g + R.uniform(.6, 3.2) * np.clip(gr - np.maximum(b, r * .9), 0, 1) - R.uniform(0, .5) * np.clip(b - r, 0, 1)
    return np.clip(g, 0, 1)


def star_sky(skies, h, w):
    if R.random() < .75:                                   # part of a real one
        s = R.choice(skies)
        if R.random() < .3:
            s = np.rot90(s)
        ch = int(min(s.shape[0], s.shape[1] * h / w) * R.uniform(.45, 1))
        cw = min(int(ch * w / h), s.shape[1])
        y, x = R.randint(0, s.shape[0] - ch), R.randint(0, s.shape[1] - cw)
        s = cv2.resize(s[y:y + ch, x:x + cw], (w, h), interpolation=cv2.INTER_AREA if ch > h else cv2.INTER_LINEAR)
        s = s[:, ::R.choice([1, -1])][::R.choice([1, 1, -1])].copy()
    else:
        s = np.full((h, w), R.uniform(.02, .25), np.float32)
    if R.random() < .45:                                   # more stars, and a band of the Milky Way
        n, soft = int(10 ** R.uniform(1.5, 3.7)), R.uniform(.4, 1.1)
        p = np.zeros((h, w), np.float32)
        p[RN.integers(0, h, n), RN.integers(0, w, n)] = RN.pareto(1.6, n).clip(0, 8) * R.uniform(.05, .4)
        s = s + (cv2.GaussianBlur(p, (0, 0), soft) * (6.28 * soft * soft)).clip(0, 1)
        if R.random() < .5:
            yy, xx = np.mgrid[:h, :w].astype(np.float32)
            t = R.uniform(0, 3.14)
            d = ((xx - w * R.random()) * np.cos(t) + (yy - h * R.random()) * np.sin(t)) / max(h, w)
            clouds = cv2.resize(RN.random((9, 9), np.float32), (w, h), interpolation=cv2.INTER_CUBIC)
            s = s + R.uniform(.05, .3) * np.exp(-(d / R.uniform(.05, .15)) ** 2) * (.4 + clouds)
    return s


def night(g, m, skies):
    """A daylight photo turned into one at night. m: 0..1 sky."""
    h, w = g.shape
    yy, xx = np.mgrid[:h, :w].astype(np.float32)
    s = star_sky(skies, h, w)
    s = stretch(s) * R.uniform(.25, 1) + R.uniform(0, .15) if R.random() < .7 else s * R.uniform(.5, 1.6)
    if R.random() < .5:                                    # a glow near the horizon
        s = s + R.uniform(0, .6) * np.exp(-(R.uniform(.5, 1) - yy / h) ** 2 / R.uniform(.02, .2))
    if R.random() < .15:                                   # its own clouds
        s = s * .6 + .4 * cv2.GaussianBlur(g, (0, 0), 3) * R.uniform(.3, 1)
    k = R.random()
    dark = 0 if k < .12 else R.uniform(.02, .3) if k < .62 else R.uniform(.3, 1)
    ground = stretch(g) ** R.uniform(.7, 2.2) * dark + R.choice([0, 0, R.uniform(0, .08)])
    if R.random() < .25:                                   # a lamp, or a lit house
        d = (xx - w * R.random()) ** 2 + (yy - h * R.uniform(.5, 1)) ** 2
        ground = ground + np.exp(-d / (w * R.uniform(.04, .2)) ** 2) * g * R.uniform(.5, 1.5)
    a = cv2.GaussianBlur(m, (0, 0), R.uniform(.5, 1.2))
    out = ground * (1 - a) + s * a
    if R.random() < .2:
        out = np.maximum(out, 0) ** R.uniform(.5, 1)
    if R.random() < .4:
        out = out + RN.normal(0, R.uniform(.005, .05), (h, w))
    if R.random() < .1:                                    # the round picture of a fisheye
        out = out * (np.hypot(xx - w / 2, yy - h * R.uniform(.45, .8)) < w * R.uniform(.5, .62))
    return np.clip(out, 0, 1).astype(np.float32)


def cut(g, m, low, high):
    h, w = m.shape
    f = R.uniform(low, high)
    ch, cw = int(h * f), int(w * f)
    y, x = R.randint(0, h - ch), R.randint(0, w - cw)
    return g[y:y + ch, x:x + cw], m[y:y + ch, x:x + cw]


def example(kind, data, size):
    """-> model input, 0..1 sky and what counts (the photo, not the grey beside it), the last two at size / 4"""
    if kind == "stars":
        g = np.clip(star_sky(data["stars"], *R.choice([(427, 640), (480, 640), (640, 427), (360, 640)])), 0, 1)
        m = np.full(g.shape, 255, np.uint8)
    elif kind in ("none", "texture"):
        x, m = R.choice(data[kind])
        g, m = grey(x), np.zeros_like(m)
        if R.random() < .3:
            g = stretch(g) ** R.uniform(1, 2.5) * R.uniform(.05, .6)
        if R.random() < .4:
            g = np.clip(g + RN.normal(0, R.uniform(.01, .12), g.shape), 0, 1)
    else:
        x, m = R.choice(data["snow" if kind == "snow" or kind == "night" and R.random() < .15 else "day"])
        g = grey(x)
        if kind == "night":
            g = night(g, m.astype(np.float32) / 255, data["stars"])
    if R.random() < .5:
        g, m = g[:, ::-1], m[:, ::-1]
    if R.random() < .35:
        g, m = cut(g, m, .55, .95)
    g = stretch(np.ascontiguousarray(g, np.float32)).astype(np.float32)
    if R.random() < .25:
        g = g ** R.uniform(.6, 1.5)
    p, h, w = page(g, size)
    sky, counts = np.zeros((size, size), np.float32), np.zeros((size, size), np.float32)
    sky[:h, :w] = cv2.resize(np.ascontiguousarray(m), (w, h), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    counts[:h, :w] = 1
    small = [cv2.resize(a, (size // 4, size // 4), interpolation=cv2.INTER_AREA) for a in (sky, counts)]
    return p, small[0], small[1] > .99


def train(model, data, steps, rate, sizes, at_once, mix):
    weights = [p for layer in list(model.model)[3:] for n, p in layer.named_parameters() if "aux" not in n]
    for p in weights:
        p.requires_grad_(True)
    opt, start = torch.optim.AdamW(weights, lr=rate, weight_decay=1e-4), time.time()
    for i in range(steps):
        for group in opt.param_groups:
            group["lr"] = rate * min(1, (i + 1) / 30) * (.5 + .5 * np.cos(np.pi * i / steps)) + 1e-6
        size = R.choice(sizes)
        batch = [example(k, data, size) for k in R.choices(list(mix), list(mix.values()), k=at_once)]
        x, sky, counts = (torch.tensor(np.stack(a)) for a in zip(*batch))
        z = logits(model, x[:, None].repeat(1, 3, 1, 1))
        z = z[:, SKY] - torch.logsumexp(torch.cat([z[:, :SKY], z[:, SKY + 1:]], 1), 1)     # sky against all the rest
        z = F.interpolate(z[:, None], size=sky.shape[1:], mode="bilinear", align_corners=False)[:, 0]
        p, t = torch.sigmoid(z) * counts, sky * counts
        overlap = (2 * (p * t).sum((1, 2)) + 50) / (p.sum((1, 2)) + t.sum((1, 2)) + 50)
        loss = F.binary_cross_entropy_with_logits(z, sky, reduction="none")[counts].mean() + .5 * (1 - overlap.mean())
        opt.zero_grad()
        loss.backward()
        if torch.isfinite(torch.nn.utils.clip_grad_norm_(weights, 1.0)):       # now and then a step breaks down
            opt.step()
        if i % 20 == 0:
            print(f"{i}/{steps}  {loss.item():.3f}  {time.time() - start:.0f} s", flush=True)


def main(folder):
    import onnx
    from onnxconverter_common import float16
    folder.mkdir(parents=True, exist_ok=True)
    kinds = json.loads(Path(__file__).with_name("photos.json").read_text())
    download(folder, kinds)
    yolo = YOLO(str(folder / "yolo26s-sem-ade20k.pt"))     # Ultralytics' own file, downloaded if it isn't there
    model = yolo.model.float().eval()                      # eval: its running averages stay as they are
    for p in model.parameters():
        p.requires_grad_(False)
    data = {k: with_masks(folder, k, model) for k in ("day", "snow", "none", "texture")}
    data["day"] = [d for d in data["day"] if (d[1] > 127).mean() > .03]
    data["none"] = [d for d in data["none"] if (d[1] > 127).mean() < .01]
    data["texture"] = [d for d in data["texture"] if (d[1] > 127).mean() < .005]
    data["stars"] = []
    for f in sorted((folder / "stars").glob("*.jpg")):
        q = cv2.imread(str(f), cv2.IMREAD_GRAYSCALE).astype(np.float32) / 255
        data["stars"].append(cv2.resize(q, None, fx=900 / max(q.shape), fy=900 / max(q.shape), interpolation=cv2.INTER_AREA))
    for n, run in enumerate(RUNS, 1):
        train(model, data, *run)
        torch.save(model.state_dict(), folder / f"run{n}.pt")
    made = onnx.load(yolo.export(format="onnx", imgsz=640, opset=17, simplify=False))
    onnx.save(float16.convert_float_to_float16(made, keep_io_types=True), folder / "sky_night_yolo26s_fp16.onnx")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
