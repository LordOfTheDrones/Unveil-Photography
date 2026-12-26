"""Light-source check (reads photos only; results in tests/light_probe).
For a sample of RAW photos per filter tag: what the sensor recorded per colour channel
before white balance (ir_color.raw_stats), the exposure, and a contact sheet with the
numbers, to tune Unveil's 'little infrared in the light' warning."""
import csv
import math
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import unveil  # noqa: E402,F401  (it knows where the ir_ modules are)
import cv2  # noqa: E402
import numpy as np  # noqa: E402
import ir_color as C  # noqa: E402
import ir_focus as F  # noqa: E402
import ir_hotpixel_fix as H  # noqa: E402
import ir_meta as M  # noqa: E402
from unveil import core  # noqa: E402
from unveil import library as LB  # noqa: E402

OUT = HERE / "tests" / "light_probe"
OUT.mkdir(parents=True, exist_ok=True)
roots = core.load_state().get("library_roots") or [core.load_state().get("library_root")]
files = []
for r in roots:
    if r and Path(r).is_dir():
        files += [p for p in Path(r).rglob("*") if p.is_file() and H.is_raw(p) and p.suffix.lower() != ".dng"]
files.sort()
by = {}
for p in files:
    by.setdefault(LB.tags().get(p) or ("cr3" if p.suffix.lower() == ".cr3" else "untagged"), []).append(p)
want = {"590": 48, "full": 40, "720": 32, "none": 18, "vis": 14, "cr3": 40, "untagged": 24}
sample = []
for tag, ps in sorted(by.items()):
    n = want.get(tag, 12)
    idx = np.linspace(0, len(ps) - 1, min(n, len(ps))).round().astype(int) if ps else []
    sample += [(tag, ps[i]) for i in sorted(set(int(i) for i in idx))]
print(f"{len(files)} RAW photos, sampling {len(sample)}", flush=True)
rows = []
thumbs = {}
t0 = time.time()
for k, (tag, p) in enumerate(sample):
    try:
        fr = H.RawFrame(p)
        try:
            st = C.raw_stats(fr) if fr.bayer else None
        finally:
            fr.close()
        m = M.read(p)
        ev = None
        if st and m.get("exposure") and m.get("fnumber") and m.get("iso"):
            ev = math.log2(max(1e-6, st["level"]) * m["fnumber"] ** 2 / m["exposure"] * 100.0 / m["iso"])
        row = {"tag": tag, "file": str(p.relative_to(p.parents[1])), "camera": m.get("camera"),
               "iso": m.get("iso"), "t": m.get("exposure"), "f": m.get("fnumber")}
        if st:
            row.update({"R": st["R"], "G": st["G"], "B": st["B"], "clip": st["clip"], "level": st["level"],
                        "G/R": round(st["G"] / max(1e-6, st["R"]), 3), "B/R": round(st["B"] / max(1e-6, st["R"]), 3),
                        "B/G": round(st["B"] / max(1e-6, st["G"]), 3), "ev": None if ev is None else round(ev, 2)})
        rows.append(row)
        b = F.raw_preview_bytes(p)
        im = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_REDUCED_COLOR_8) if b else None
        if im is not None:
            o = F.raw_orientation(p)
            im = C.orient(im, o) if o != 1 else im
            h, w = im.shape[:2]
            sc = 200 / max(h, w)
            im = cv2.resize(im, (max(1, int(w * sc)), max(1, int(h * sc))), interpolation=cv2.INTER_AREA)
            thumbs.setdefault(tag, []).append((im, row))
    except Exception as e:
        print(f"  {p.name}: {e}", flush=True)
    if k % 10 == 0:
        print(f"  {k + 1}/{len(sample)}  {time.time() - t0:.0f}s", flush=True)
keys = ["tag", "file", "camera", "iso", "t", "f", "R", "G", "B", "clip", "level", "G/R", "B/R", "B/G", "ev"]
with open(OUT / "light_probe.csv", "w", newline="", encoding="utf-8") as fh:
    wr = csv.DictWriter(fh, fieldnames=keys)
    wr.writeheader()
    for r in rows:
        wr.writerow({k: r.get(k) for k in keys})
for tag, items in thumbs.items():
    cells = []
    for im, r in items:
        cell = np.full((250, 210, 3), 24, np.uint8)
        h, w = im.shape[:2]
        cell[5:5 + h, 5:5 + w] = im
        txt1 = f"{Path(r['file']).stem} ev {r.get('ev')}"
        txt2 = f"G/R {r.get('G/R')} B/G {r.get('B/G')}"
        cv2.putText(cell, txt1, (4, 222), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (230, 230, 230), 1, cv2.LINE_AA)
        cv2.putText(cell, txt2, (4, 242), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (230, 230, 230), 1, cv2.LINE_AA)
        cells.append(cell)
    for s in range(0, len(cells), 24):
        part = cells[s:s + 24]
        while len(part) % 6:
            part.append(np.full_like(cells[0], 24))
        sheet = np.vstack([np.hstack(part[i:i + 6]) for i in range(0, len(part), 6)])
        cv2.imwrite(str(OUT / f"sheet_{tag}_{s // 24 + 1}.jpg"), sheet, [cv2.IMWRITE_JPEG_QUALITY, 85])
print(f"done in {time.time() - t0:.0f}s: {OUT}", flush=True)
