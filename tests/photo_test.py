"""The self-test on photos of your own (Settings > Self-test > Test with my photos...).

    python tests/photo_test.py --photos FOLDER --pictures FOLDER

Copies the photos to a temporary folder and tries on the copies what needs real photos: RAW noise
reduction, masks, faces, copying edits, HDR, renaming, places, printing to a PDF, Darktable and GIMP.
The photos in FOLDER are only read, and nothing leaves this computer. What the test made is saved small
in the pictures folder, because how it looks is for a person to judge. AI models that aren't
downloaded are skipped, never fetched.

--no-programs leaves Darktable and GIMP out: the self-test uses it, because they aren't part of Unveil.

Exit code 0 = nothing failed. unveil/self_test.py runs it hidden, as run_tests.py."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


def _option(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv[:-1] else ""


HIDDEN = "--hidden" in sys.argv
from unveil.self_test import give_way, leave_the_computer_alone  # noqa: E402
if HIDDEN:
    give_way()
os.environ["UNVEIL_SELF_TEST"] = "1"
import cv2  # noqa: E402
import numpy as np  # noqa: E402

TMP = Path(_option("--work") or tempfile.mkdtemp(prefix="unveil_photos_"))
FOLDER = Path(_option("--photos") or ".")
PICTURES = Path(_option("--pictures") or TMP / "pictures")
NOTE = "About these pictures.txt"
MOST = 24                                  # files; from a larger folder some are taken
RESULTS = []

import ir_hotpixel_fix as H  # noqa: E402
REAL = H.app_data_dir()                    # only read: the AI models, and where Darktable and GIMP are
H.app_data_dir = lambda: TMP / "data"
(TMP / "data").mkdir(parents=True)
from unveil import core  # noqa: E402
core.data_dir = lambda: TMP / "data"
from ir_files import read_json, write_picture  # noqa: E402
from unveil import (ai_noise as NR, albums as AL, batch as BT, develop_store as DS, edit_copy as EC,  # noqa: E402
                    keywords as KW, library as LB, models as MD, people as PP, places as PL, rename as RN,
                    smart_masks as SM)
import ir_color as C  # noqa: E402
import ir_faces as FA  # noqa: E402
import ir_meta  # noqa: E402
MD.folder = lambda: REAL / "models"
MD._runtime_dir = lambda: REAL / "models" / "runtime"
leave_the_computer_alone(TMP)
core.save_state({"tools": read_json(REAL / "unveil_state.json").get("tools") or {}})


class Skip(Exception):
    pass


def check(name):
    def wrap(fn):
        print(f"[{len(RESULTS) + 1}] {name}", flush=True)
        t0 = time.time()
        try:
            note = fn() or ""
            RESULTS.append(("PASS", name, note))
        except Skip as s:
            RESULTS.append(("SKIP", name, str(s)))
        except Exception as e:  # noqa: BLE001
            RESULTS.append(("FAIL", name, f"{type(e).__name__}: {e}\n{traceback.format_exc()}"))
        print(f"    {RESULTS[-1][0]} {time.time() - t0:.0f}s", flush=True)
        return fn
    return wrap


def choose():
    """The files to test with: a RAW and its JPEG stay together, and a large folder is sampled."""
    pairs = LB.pair_up(LB.list_photos(FOLDER))
    out = [[f for f in p if f] for p in pairs]
    n = sum(map(len, out))
    if n > MOST:
        keep = max(1, int(len(out) * MOST / n))
        out = [out[round(i * (len(out) - 1) / max(1, keep - 1))] for i in range(keep)]
    return out


def state_of_folder():
    try:
        return {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in FOLDER.iterdir()}
    except OSError:
        return {}


BEFORE = state_of_folder()
WORK = TMP / "photos"
PHOTOS = []                                # [[copied files of one photo]]
SMALL = {}                                 # copied file -> its picture, 16-bit RGB, 1600 px
ISO = {}


def small(img, side=1600):
    return BT.resize_long(img, side)


def as_bytes(img):
    if img.dtype == np.uint16:
        return (img >> 8).astype(np.uint8)
    return img if img.dtype == np.uint8 else (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)


def keep_picture(name, *imgs):
    """Save pictures side by side for the user."""
    imgs = [as_bytes(i) for i in imgs]
    h = min(i.shape[0] for i in imgs)
    imgs = [i if i.shape[0] == h else cv2.resize(i, (round(i.shape[1] * h / i.shape[0]), h), interpolation=cv2.INTER_AREA) for i in imgs]
    write_picture(PICTURES / name, cv2.cvtColor(np.hstack(imgs), cv2.COLOR_RGB2BGR), (cv2.IMWRITE_JPEG_QUALITY, 90))


def raws():
    return [f for p in PHOTOS for f in p if H.is_raw(f) and f in SMALL]


def firsts():
    return [p[0] for p in PHOTOS if p[0] in SMALL]


def entry(files):
    return {"path": str(files[0]), "twin": str(files[1]) if len(files) > 1 else None, "tag": ""}


def edit(**params):
    return {"params": dict(C.default_params(), **params), "steps": []}


@check("Your photos can be read")
def _():
    chosen = choose()
    if not chosen:
        raise RuntimeError(f"There are no photos in {FOLDER}")
    need = sum(f.stat().st_size for p in chosen for f in p)
    if shutil.disk_usage(TMP).free < need * 2 + 1e9:
        raise RuntimeError(f"There isn't enough free space for copies ({need / 1e6:.0f} MB)")
    if PICTURES.is_dir() and any(PICTURES.iterdir()):
        if not (PICTURES / NOTE).is_file():             # not made by an earlier test: it could be anything
            raise RuntimeError(f"{PICTURES} has other files in it: choose an empty folder for the pictures")
        shutil.rmtree(PICTURES, ignore_errors=True)
    PICTURES.mkdir(parents=True, exist_ok=True)
    (PICTURES / NOTE).write_text("Made by Unveil's test on your own photos. The next test replaces everything in this "
                                 "folder. You can delete it.\n", encoding="utf-8")
    WORK.mkdir()
    bad = []
    for files in chosen:
        mine = []
        for f in files:
            shutil.copy2(f, WORK / f.name)
            sc = LB.sidecar(f)
            if sc.is_file():
                shutil.copy2(sc, LB.sidecar(WORK / f.name))
            mine.append(WORK / f.name)
        PHOTOS.append(mine)
        for f in mine:
            try:
                img, _info = NR.load(f, headroom=C.RAW_HEADROOM if H.is_raw(f) else 1.0)
                if img.ndim != 3 or img.std() < 1:
                    raise RuntimeError("it is empty")
                SMALL[f] = small(img)
                ISO[f] = int(ir_meta.read(f).get("iso") or 0)
            except Exception as e:  # noqa: BLE001
                bad.append(f"{f.name} ({e})")
    if bad:
        raise RuntimeError("not read: " + ", ".join(bad))
    return f"{len(PHOTOS)} photos, {len(raws())} of them RAW"


def need_photos():
    if not firsts():
        raise Skip("no photo could be read")


@check("Every photo gets a look, and the finished picture is whole")
def _():
    need_photos()
    look = next(p for p in C.BUILTIN_PRESETS if "aerochrome" in p["name"].lower())
    for f in firsts():
        head = C.RAW_HEADROOM if H.is_raw(f) else 1.0
        plain = BT.render(SMALL[f], C.default_params(), [], f, head)
        done = BT.render(SMALL[f], C.merge_params(look.get("params")), look.get("steps", []), f, head)
        assert done.shape[2] == 3 and np.isfinite(done).all() and done.std() > 0.005, f.name
        keep_picture(f"look - {f.stem}.jpg", plain, done)
    return f"{look['name']} on {len(firsts())} photos"


def grain(img):
    """How much fine noise there is: in the calmest tenth of small squares."""
    g = cv2.cvtColor(img.astype(np.float32) / 65535, cv2.COLOR_RGB2GRAY)
    d = g - cv2.GaussianBlur(g, (0, 0), 1.5)
    h, w = (n // 32 * 32 for n in d.shape)
    s = d[:h, :w].reshape(h // 32, 32, w // 32, 32).std(axis=(1, 3))
    return float(np.percentile(s, 10))


NOISY = {}


def noisy():
    """(file, a 1024 px square from the middle of the RAW with the highest ISO, without noise reduction)."""
    if not raws():
        raise Skip("there is no RAW file among the photos")
    if not NOISY:
        f = max(raws(), key=lambda x: ISO.get(x, 0))
        img, _i = C.load_photo(f, headroom=C.RAW_HEADROOM, denoise=False)
        y, x = (max(0, (n - 1024) // 2) for n in img.shape[:2])
        NOISY.update(f=f, at=(slice(y, y + 1024), slice(x, x + 1024)))
        NOISY["img"] = img[NOISY["at"]].copy()
    return NOISY["f"], NOISY["img"]


@check("RAW noise: Standard and High quality take noise away")
def _():
    f, off = noisy()
    got = {m: NR.load(f, headroom=C.RAW_HEADROOM, method=m)[0][NOISY["at"]] for m in ("standard", "hq")}
    n = {k: grain(v) for k, v in dict(got, off=off).items()}
    keep_picture(f"noise - {f.stem} - none, Standard, High quality.jpg", *(np.sqrt(i / 65535) for i in (off, *got.values())))
    assert n["standard"] < n["off"] and n["hq"] < n["off"], f"noise {n}"
    return f"{f.name}, ISO {ISO[f] or 'unknown'}: {1 - n['standard'] / n['off']:.0%} and {1 - n['hq'] / n['off']:.0%} less noise"


def need(pack):
    if not pack.works_here:
        raise Skip(MD.not_here())
    if not pack.ready():
        raise Skip(f"{pack.label}: not downloaded, and it is optional")


@check("RAW noise: the AI takes noise away")
def _():
    need(NR.PACK)
    f, off = noisy()
    t0 = time.time()
    out = NR.D.reduce_noise(off, lambda x: MD.run(NR.MODEL, {"input": x})[0], C.RAW_HEADROOM)
    MD.unload()
    a, b = grain(off), grain(out)
    keep_picture(f"noise - {f.stem} - none, AI.jpg", np.sqrt(off / 65535), np.sqrt(out / 65535))
    assert b < a, f"noise {a} before, {b} after"
    return f"{f.name}: {1 - b / a:.0%} less noise, a square of 1024 pixels in {time.time() - t0:.0f} s"


FOUND = {}                                 # photo -> {"sky": share, "subject": share}


def only(f, name):
    """The photo with everything outside the mask dark. (Red, as in Develop, doesn't show on a red infrared photo.)"""
    m = SM.S.decode(SM._read(name))
    img = as_bytes(BT.render(SMALL[f], C.default_params(), [], f, C.RAW_HEADROOM if H.is_raw(f) else 1.0)).astype(np.float32)
    m = cv2.resize(np.float32(m), (img.shape[1], img.shape[0]))[..., None]
    return (img * (0.12 + 0.88 * m)).astype(np.uint8)


@check("Masks: Sky, Subject and Object are found")
def _():
    need_photos()
    need(SM.PACK)
    objects = 0
    for f in firsts()[:12]:
        finder = SM.Finder(SMALL[f])
        got = {k: finder.find(k) for k in ("sky", "subject")}
        FOUND[f] = {k: s for k, (_n, s) in got.items()}
        shown = [only(f, n) for n, _s in got.values()]
        if FOUND[f]["subject"] > 0.01:     # a box around the subject: is that found as an object too?
            m = SM.S.decode(SM._read(got["subject"][0]))
            ys, xs = np.where(m > 0.5)
            if len(ys):
                h, w = m.shape
                n, share = finder.find("object", (xs.min() / w, ys.min() / h, xs.max() / w, ys.max() / h))
                assert 0 < share < 1, f"{f.name}: the object covers {share:.0%}"
                objects += 1
                shown.append(only(f, n))
        keep_picture(f"masks - {f.stem} - sky, subject, object.jpg", *shown)
    MD.unload()
    assert all(0 <= s <= 1 for d in FOUND.values() for s in d.values())
    n = {k: sum(d[k] > 0.01 for d in FOUND.values()) for k in ("sky", "subject")}
    if not n["sky"] and not n["subject"]:
        raise Skip("no sky and no subject was found in these photos")
    return f"in {len(FOUND)} photos: {n['sky']} with sky, {n['subject']} with a subject, {objects} with an object"


@check("Copying an edit to the other photos; a sky mask is found again on each")
def _():
    need_photos()
    if len(PHOTOS) < 2:
        raise Skip("this needs two photos")
    src = PHOTOS[0][0]
    smart = SM.PACK.ready() and SM.PACK.works_here
    own = edit(exposure=0.4, contrast=15)
    if smart:
        shape = dict(SM.new_shape("sky"))
        SM.Finder(SMALL[src]).fill(shape)
        own["params"]["local"] = [{"on": True, "name": "Sky 1", "shapes": [shape], "exposure": -1.0}]
    DS.put(src, own)
    todo = EC.targets([entry(p) for p in PHOTOS], src)
    res = EC.paste(todo, own, [p[0] for p in EC.PARTS])
    assert not res["failed"] and len(res["done"]) == len(todo), res["failed"]
    for path, _tag, _own in todo[:4]:
        f = Path(path)
        got = DS.get(f)
        assert abs(got["params"]["exposure"] - 0.4) < 1e-6, f.name
        if smart:
            assert SM.waiting(got["params"]), f"{f.name} got the other photo's sky"
        out = BT.render(SMALL[f], C.merge_params(got["params"]), [], f, C.RAW_HEADROOM if H.is_raw(f) else 1.0)
        assert np.isfinite(out).all(), f.name
        keep_picture(f"copied edit - {f.stem}.jpg", out)
    MD.unload()
    EC.take_back(res["done"])
    assert not any(DS.get(Path(t[0])) for t in todo), "Undo left an edit behind"
    return f"to {len(todo)} photos" + ("" if smart else ", without a mask (Smart masks: not downloaded)")


FACES = {}


def faces():
    if not FACES:
        for f in firsts():
            img = as_bytes(BT.render(SMALL[f], C.default_params(), [], f, C.RAW_HEADROOM if H.is_raw(f) else 1.0))
            FACES[f] = img, [x for x in FA.find(img) if x[2] >= PP.SMALLEST]
    return {f: v for f, v in FACES.items() if v[1]}


@check("Blemishes: faces are found, and spots only on their skin")
def _():
    need_photos()
    if not FA.available():
        raise RuntimeError("the face model is missing from Unveil's Models folder")
    got = faces()
    if not got:
        raise Skip("no face was found in these photos")
    n = 0
    for f, (img, found) in got.items():
        shown = img.copy()
        for x in found:
            a, b, w, h = (int(v) for v in x[:4])
            cv2.rectangle(shown, (a, b), (a + w, b + h), (212, 172, 53), 2)
            for sx, sy, r in FA.blemishes(img, x):
                assert a - r <= sx <= a + w + r and b - r <= sy <= b + h + r, f"{f.name}: a spot beside the face"
                cv2.circle(shown, (int(sx), int(sy)), int(r) + 2, (230, 30, 30), 1)
                n += 1
        keep_picture(f"faces - {f.stem}.jpg", shown)
    return f"{sum(len(v[1]) for v in got.values())} faces in {len(got)} photos, {n} spots (at 1600 pixels; Develop finds more)"


@check("People: faces are grouped, get a name, and forgetting them works")
def _():
    need_photos()
    need(PP.PACK)
    if not faces():
        raise Skip("no face was found in these photos")
    PP.turn(True)
    done, found, failed = PP.scan([str(f) for f in firsts()])
    assert done == len(firsts()) and not failed, failed
    if not found:
        raise Skip("no face large enough was found")
    st = PP.store()
    groups = st.groups()
    ids = [i for (i,) in st._all("SELECT id FROM faces")]
    st.give_name(ids[:1], "Test person")
    assert [p for p in firsts() if "Test person" in st.names_in([p])], "the name isn't found again"
    st.forget_all()
    assert not st._all("SELECT id FROM faces")
    return f"{found} faces, {len(groups)} groups"


@check("HDR: a JPEG with the bright parts and keywords in it")
def _():
    need_photos()
    f = max(raws() or firsts(), key=lambda x: float(np.percentile(SMALL[x], 99)))     # the one with the brightest parts
    KW.edit(f, ["unveil test"])
    out = BT.develop_one(f, edit(hdr=True, hdr_boost=60.0), PICTURES / f"HDR - {f.stem}.jpg", long_edge=0)
    data = out.read_bytes()
    assert b"hdr-gain-map" in data, "there is no HDR in it"
    assert "unveil test" in KW.inside(out), "the keyword isn't in it"
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    assert img is not None and max(img.shape) >= max(SMALL[f].shape), "ordinary programs can't open it"
    return f"{f.name}: {img.shape[1]} x {img.shape[0]}"


@check("Renaming: edits, keywords, places and albums go along, and Undo brings the old names back")
def _():
    need_photos()
    files = next((p for p in PHOTOS if len(p) > 1), PHOTOS[-1])       # a RAW with its JPEG if there is one
    old = [f.name for f in files]
    place = (48.8584, 2.2945)
    KW.edit(files[0], ["before rename"])
    PL.put(files[0], place)
    DS.put(files[0], edit(exposure=0.7))
    album = AL.store().create("Photo test", [str(f) for f in files])

    def follows(now):
        assert all(f.is_file() for f in now), now
        assert "before rename" in KW.of_photo(now), "keywords"
        got = PL.of_photo(now)
        assert got and abs(got[0] - place[0]) < 1e-3 and abs(got[1] - place[1]) < 1e-3, f"place {got}"
        assert (DS.get(now[0]) or {}).get("params", {}).get("exposure") == 0.7, "edit"
        assert AL.store().has(album, str(now[0])), "album"

    def to(rows):
        res = RN.run(rows)
        assert not res["failed"] and not res["problems"], (res["failed"], res["problems"])
        assert not RN.follow(res["moved"])
        return res

    plan = RN.plan([entry(files)], "unveil test {number}")
    assert not plan["problem"], plan["problem"]
    res = to(plan["rows"])
    now = [Path(res["moved"].get(str(f), f)) for f in files]
    assert all(a.name != b for a, b in zip(now, old))
    follows(now)
    back = to(res["undo"])
    assert all((WORK / n).is_file() for n in old), back
    follows(files)
    # only the capitals
    stem = files[0].stem.swapcase()
    if stem != files[0].stem and "{" not in stem:
        res = to(RN.plan([entry(files)], stem)["rows"])
        assert {stem + f.suffix for f in files} <= {p.name for p in WORK.iterdir()}, "capitals"
        to(res["undo"])
        follows(files)
    return " and ".join(old)


@check("Map: places the camera saved")
def _():
    need_photos()
    got = [f for f in firsts() if PL.camera_place(f)]
    if not got:
        raise Skip("no camera saved a place in these photos (one given by hand was tried with renaming)")
    return f"{len(got)} photos have one"


@check("Printing: two photos on a page, as a PDF")
def _():
    need_photos()
    try:
        from PySide6 import QtGui, QtWidgets
        from PySide6.QtPrintSupport import QPrinter
    except ImportError:
        raise Skip("PySide6 not installed here")
    from unveil import printing as P
    from unveil.print_window import Printing
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    main = QtWidgets.QMainWindow()
    work, said = Printing(main), []
    work.status.connect(said.append)
    pr = QPrinter(QPrinter.HighResolution)
    pr.setPageSize(QtGui.QPageSize(QtGui.QPageSize.A4))
    pdf = PICTURES / "print.pdf"
    o = dict(P.load(), per_page="2")
    todo = firsts()[:2]
    work.start(pr, [P.Item(str(f), (), edit(exposure=0.3)) for f in todo], o, (210, 297), str(pdf))
    t0 = time.time()
    while work.left and time.time() - t0 < 1800:
        app.processEvents()
        time.sleep(0.02)
    assert not work.left and pdf.is_file() and pdf.read_bytes()[:5] == b"%PDF-" and pdf.stat().st_size > 20000, said
    return f"{len(todo)} photos, {pdf.stat().st_size / 1e6:.1f} MB"


def need_programs():
    if "--no-programs" in sys.argv:
        raise Skip("left out in the self-test")


@check("Darktable is found and develops a RAW file")
def _():
    need_programs()
    from unveil import darktable as DT
    from unveil.settings_tab import find_tool
    cli = find_tool("darktable_cli")
    if not cli:
        raise Skip("Darktable wasn't found, and it is optional")
    if not raws():
        raise Skip(f"found ({cli}), but there is no RAW file to try")
    f = min(raws(), key=lambda x: x.stat().st_size)
    img, _i = DT.Darktable(cli, TMP / "darktable").develop(f, max_size=1200)
    assert img.std() > 1
    keep_picture(f"Darktable - {f.stem}.jpg", img)
    return f"{DT.version(cli)}, {f.name}"


@check("GIMP is found and answers")
def _():
    need_programs()
    from unveil import gimp as G
    from unveil.settings_tab import find_tool
    exe = find_tool("gimp")
    if not exe:
        raise Skip("GIMP wasn't found, and it is optional")
    v = G.version(exe)
    assert v, f"Unveil can't tell the version of {exe}, so it can't install its plugin there"
    return f"GIMP {v}"


@check("Your own photos weren't touched")
def _():
    assert state_of_folder() == BEFORE, f"something in {FOLDER} changed while the test ran"
    return str(FOLDER)


def main():
    out = _option("--out")
    n = {s: sum(r[0] == s for r in RESULTS) for s in ("PASS", "FAIL", "SKIP")}
    if out:
        Path(out).with_suffix(".json").write_text(json.dumps(RESULTS), encoding="utf-8")
    else:
        for r in RESULTS:
            print("  ".join(r))
    print(f"{n['PASS']} passed, {n['FAIL']} failed, {n['SKIP']} skipped")
    if not _option("--work"):
        shutil.rmtree(TMP, ignore_errors=True)
    return 1 if n["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
