"""Stand-ins for the smart masks' AI models, so that tests need no download: the sky is the top 40% of the
photo, the subject an ellipse in its middle, and an object a disc around where it was picked."""
import hashlib
from pathlib import Path

import numpy as np


class Fake:
    def __init__(self, path):
        self.name = Path(path).name

    def run(self, _outputs, inputs):
        y, x = np.mgrid[:256, :256] / 255
        if self.name.startswith("sky"):
            page = inputs["images"][0, 0]
            rows = 640 if page.shape[0] == 640 and np.ptp(page[-40:]) > 1e-3 else 427
            m = np.zeros((1, 640, 640), np.int64)
            m[0, :int(rows * 0.4)] = 2
            return [m]
        if self.name.startswith("silueta"):
            y, x = np.mgrid[:320, :320] / 319
            return [(((x - 0.5) / 0.2) ** 2 + ((y - 0.5) / 0.3) ** 2 < 1).astype(np.float32)[None, None]]
        if self.name.endswith("image.onnx"):
            return [np.zeros(1, np.float32)] * 4 + [np.zeros((1, 32, 256, 256), np.float32), np.zeros((1, 64, 128, 128), np.float32),
                                                    np.zeros((1, 256, 64, 64), np.float32)]
        if self.name.endswith("prompt.onnx"):
            return [np.concatenate([inputs["coords"] / 1024, inputs["labels"][..., None]], 2).astype(np.float32),
                    np.zeros(1, np.float32), np.zeros(1, np.float32)]
        m = np.full((256, 256), -9.0, np.float32)                       # the part that puts an object together
        at = inputs["sparse_prompt_embeddings"][0]
        box = at[at[:, 2] >= 2][:, :2]
        if len(box):
            (x0, y0), (x1, y1) = box
            m[(x > x0) & (x < x1) & (y > y0) & (y < y1)] = 9
        for px, py, on in at[at[:, 2] < 2]:
            m[(x - px) ** 2 + (y - py) ** 2 < 0.01] = 9 if on else -9
        return [np.repeat(m[None, None], 4, 1), np.float32([[0, 3, 2, 1]]), None, None]


def use(folder):
    """The smart masks take these: the sky's is here, the others are "downloaded" from a folder."""
    from unveil import models, smart_masks as SM
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    files = []
    for f in SM.PACK.files:
        data = f.name.encode() * 40_000
        (folder / f.name).write_bytes(data)
        files.append(models.File(f.name, f.url and (folder / f.name).as_uri(), hashlib.sha256(data).hexdigest(), len(data)))
    models.SHIPPED = folder
    models.RUNNER = Fake
    SM.PACK = models.Pack("masks", "Smart masks", tuple(files), licence=SM.PACK.licence, credit=SM.PACK.credit)
