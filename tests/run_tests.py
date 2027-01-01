"""Unveil self-test: checks the engines and Unveil's own logic on made-up test
images in a temporary folder. Your photos, settings and models are never touched
(Unveil's data folder is redirected to the temporary folder while it runs).

    python tests/run_tests.py            (or double-click tools\\Run_tests.bat)
    python tests/run_tests.py --raw PHOTO.NEF   also develop one RAW with Darktable (read only)

Writes tests/last_results.txt. Exit code 0 = everything passed.

Unveil itself runs it hidden (unveil/self_test.py), with:
    --hidden        no windows, and it gives way to whatever else the computer is doing
    --work FOLDER   the temporary folder to use
    --out FILE      the results go there instead
    --only FILE     only the tests named in this JSON list
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROG = HERE.parent
sys.path.insert(0, str(PROG))
import unveil  # noqa: E402,F401  (it knows where the ir_ modules are)



def _option(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv[:-1] else ""


HIDDEN = "--hidden" in sys.argv
if HIDDEN:                                                # (before numpy and Qt load: they look at this once)
    from unveil.self_test import give_way
    give_way()
os.environ["UNVEIL_SELF_TEST"] = "1"                      # a window that is tested doesn't start a self-test of its own
import numpy as np  # noqa: E402
os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")       # (some tests hand it damaged files on purpose)
import cv2  # noqa: E402

if HIDDEN:
    cv2.setNumThreads(2)
TMP = Path(_option("--work") or tempfile.mkdtemp(prefix="unveil_tests_"))
RESULTS = []
ONLY = set(json.loads(Path(_option("--only")).read_text(encoding="utf-8"))) if _option("--only") else None


def check(name):
    def wrap(fn):
        if ONLY is not None and name not in ONLY:
            return fn
        if HIDDEN:
            print(f"[{len(RESULTS) + 1}] {name}", flush=True)       # (Unveil reads how far it is)
        t0 = time.time()
        try:
            note = fn() or ""
            RESULTS.append(("PASS", name, f"{time.time() - t0:.1f}s {note}".strip()))
        except _Skip as s:
            RESULTS.append(("SKIP", name, str(s)))
        except Exception as e:                       # noqa: BLE001
            RESULTS.append(("FAIL", name, f"{type(e).__name__}: {e}\n{traceback.format_exc()}"))
        return fn
    return wrap


class _Skip(Exception):
    pass


def _keys_reach_the_test():
    """Shortcuts only work in the active window. A test's window stops being that when someone clicks
    elsewhere while the tests run, so it is made active again (for Qt) before each key."""
    try:
        from PySide6 import QtTest, QtWidgets
    except ImportError:
        return
    import warnings
    click = QtTest.QTest.keyClick

    def key_click(widget, *a, **k):
        if isinstance(widget, QtWidgets.QWidget) and widget.window().isVisible() and \
                QtWidgets.QApplication.activePopupWidget() is None and not widget.isActiveWindow():
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                QtWidgets.QApplication.setActiveWindow(widget.window())
        return click(widget, *a, **k)
    QtTest.QTest.keyClick = staticmethod(key_click)


_keys_reach_the_test()


def scene(w=1200, h=800, seed=0):
    """A detailed test picture: shapes, text and fine texture."""
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), 90, np.uint8)
    for _ in range(60):
        c = tuple(int(x) for x in rng.integers(0, 255, 3))
        x, y = int(rng.integers(0, w)), int(rng.integers(0, h))
        cv2.circle(img, (x, y), int(rng.integers(5, 60)), c, -1)
        cv2.line(img, (x, y), (int(rng.integers(0, w)), int(rng.integers(0, h))), c, 2)
    for i in range(0, w, 40):
        cv2.putText(img, "IR", (i, 50 + (i % 7) * 100), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (240, 240, 240), 2)
    img = cv2.add(img, rng.integers(0, 30, img.shape, dtype=np.uint8))
    return img


# ---- redirect Unveil's data folder before anything uses it
import ir_hotpixel_fix as H  # noqa: E402
H.app_data_dir = lambda: TMP / "data"
(TMP / "data").mkdir()
from unveil import core  # noqa: E402
core.data_dir = lambda: TMP / "data"
import ir_color as C  # noqa: E402
import ir_focus as F  # noqa: E402


from unveil import models as _models  # noqa: E402
from unveil.self_test import leave_the_computer_alone  # noqa: E402
_models.supported = lambda: True                          # the tests bring models of their own, for any Python
try:
    from updater.panel import VersionsPanel
    _AT_START = VersionsPanel.at_start
except ImportError:                                       # no PySide6
    pass
leave_the_computer_alone(TMP)

@check("colour engine: every built-in look renders")
def _():
    img = (scene(400, 260).astype(np.uint16) * 257)
    bad = []
    for p in C.BUILTIN_PRESETS:
        steps = C.build_steps(C.merge_params(p.get("params")), p.get("steps", []))
        out = C.render_full(img, steps, C.measure(steps, C.to_float(img), img.shape[1]))
        if out.shape != img.shape or not np.isfinite(out).all() or out.min() < -0.01 or out.max() > 1.01:
            bad.append(p["name"])
    assert not bad, f"looks with bad output: {bad}"
    return f"{len(C.BUILTIN_PRESETS)} looks"


@check("colour engine: 16-bit TIFF save and reload")
def _():
    img = C.to_float(scene(300, 200).astype(np.uint16) * 257)
    f = TMP / "save.tif"
    C.save_result(f, img)
    back = cv2.imread(str(f), cv2.IMREAD_UNCHANGED)
    assert back.dtype == np.uint16 and back.shape == (200, 300, 3)


@check("blur check: blurred copy scores lower, burst finds the softer frame")
def _():
    sharp = cv2.cvtColor(scene(), cv2.COLOR_BGR2GRAY).astype(np.float32) / 255
    blurry = F.analyse(cv2.GaussianBlur(sharp, (0, 0), 4))
    soft = cv2.GaussianBlur(sharp, (0, 0), 1.6)      # passes on its own, but clearly softer than its burst
    a = F.analyse(sharp)
    assert a["score"] > blurry["score"] + 10, (a["score"], blurry["score"])
    assert F.FocusModel("TEST CAM").base_status(blurry)[0] in F.BASE_FLAGGED
    recs = []
    for i, g in enumerate((sharp, soft, sharp)):
        r = dict(F.analyse(g), src=str(TMP / f"burst_{i}.NEF"), camera="TEST CAM", name=f"burst_{i}.NEF",
                 folder=str(TMP), version=F.VERSION, time=1000.0 + i * 0.5, dhash=F.dhash(g),
                 detail=F.detail_score(g), extras_version=F.EXTRAS_VERSION)
        recs.append(r)
    F.group_bursts(recs, lambda r: F.FocusModel("TEST CAM"))
    assert all(r.get("burst") for r in recs), "not grouped"
    assert recs[1]["burst"]["soft"] and not recs[0]["burst"]["soft"], [r["burst"] for r in recs]
    return f"sharp {a['score']:.0f}, blurred {blurry['score']:.0f}; softer burst frame {recs[1]['burst']['rel']:.0%} of the best"


@check("blur check: Train keeps the current model's knowledge")
def _():
    rng = np.random.default_rng(1)
    base = cv2.cvtColor(scene(800, 540), cv2.COLOR_BGR2GRAY).astype(np.float32) / 255
    lib = []
    for i in range(80):
        s = float(rng.uniform(0, 5))
        g = cv2.GaussianBlur(base, (0, 0), s) if s > 0.3 else base
        lib.append(dict(F.analyse(g), src=f"/x/{i}.NEF", camera="TEST CAM", version=F.VERSION))
    prior = F.FocusModel("TEST CAM")
    flagged = [r for r in lib if prior.base_status(r)[0] in F.BASE_FLAGGED]
    passed = [r for r in lib if prior.base_status(r)[0] not in F.BASE_FLAGGED]
    assert len(flagged) >= 5 and len(passed) >= 5, (len(flagged), len(passed))
    user = flagged[:8] + passed[:8]
    ys = [1] * len(flagged[:8]) + [0] * len(passed[:8])
    model, rep = F.update_model("TEST CAM", prior, user, ys, lib)
    assert rep["agree_with_old"] > 0.8, rep
    assert set(rep) >= {"new_accuracy", "old_accuracy", "agree_with_old"}
    return f"agrees with current model on {rep['agree_with_old']:.0%}"


@check("blur check: results saved in the background")
def _():
    svc = F.FocusService(TMP / "data")
    f = TMP / "one.jpg"
    cv2.imwrite(str(f), scene(600, 400))
    recs = svc.scan([f])
    assert recs and "score" in recs[0], recs
    svc.decide(recs[0], "keep", "sharp")
    time.sleep(1.6)
    saved = json.loads((TMP / "data" / "focus" / "results.json").read_text())
    assert any(r.get("decision") == "keep" for r in saved.values())
    lab = (TMP / "data" / "focus" / "models" / "labels.jsonl").read_text().splitlines()
    e = json.loads(lab[-1])
    assert e["label"] == "sharp" and "score" in e["analysis"], e


@check("library: ratings and colour labels in Darktable-style sidecars")
def _():
    from unveil import library as LB
    f = TMP / "DSC_0001.NEF"
    f.write_bytes(b"raw")
    LB.write_sidecar(f, rating=4, labels=["red", "green"])
    assert LB.read_sidecar(f) == (4, ["red", "green"])
    g = TMP / "DSC_0002.NEF"
    g.write_bytes(b"raw")
    LB.sidecar(g).write_text('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/'
                             '22-rdf-syntax-ns#"><rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/"'
                             ' xmlns:darktable="http://darktable.sf.net/" xmp:Rating="1"><darktable:history><rdf:Seq/>'
                             '</darktable:history></rdf:Description></rdf:RDF></x:xmpmeta>')
    LB.write_sidecar(g, rating=2, labels=["blue"])
    t = LB.sidecar(g).read_text()
    assert LB.read_sidecar(g) == (2, ["blue"]) and "darktable:history" in t


@check("keywords: saved in the sidecar beside ratings and Darktable's own data, the photo untouched")
def _():
    import threading
    import xml.etree.ElementTree as ET
    from unveil import keywords as KW
    from unveil import library as LB
    assert KW.split(" Forest, winter ;forest,, two  words\n a|b ") == ["Forest", "winter", "two words", "a b"]
    d = TMP / "keywords"
    d.mkdir()
    f = d / "Tom & Ann.NEF"
    f.write_bytes(b"raw")
    KW.edit(f, ["Café", "R&D <x>", "sea"])
    ET.fromstring(LB.sidecar(f).read_bytes())
    assert KW.of_photo([f]) == ["Café", "R&D <x>", "sea"]
    before = LB.sidecar(f).read_bytes()
    KW.edit(f, ["SEA"], ["nothing"])                             # there already: the file isn't written again
    assert LB.sidecar(f).read_bytes() == before
    LB.write_sidecar(f, rating=3, labels=["blue"])
    KW.edit(f, ["night"], ["café"])
    assert KW.of_photo([f]) == ["R&D <x>", "sea", "night"] and LB.read_sidecar(f) == (3, ["blue"])
    KW.edit(f, (), ["r&d <x>", "sea", "night"])
    assert KW.of_photo([f]) == [] and LB.read_sidecar(f) == (3, ["blue"])
    ET.fromstring(LB.sidecar(f).read_bytes())
    assert f.read_bytes() == b"raw"
    # Darktable's sidecar: its history stays, its tag tree follows, line endings stay
    g = d / "b.NEF"
    g.write_bytes(b"raw")
    head = ('<x:xmpmeta xmlns:x="adobe:ns:meta/">\r\n<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            '<rdf:Description rdf:about="a > b" xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:lr="http://ns.adobe.com/lightroom/1.0/" xmlns:darktable="http://darktable.sf.net/"')
    LB.sidecar(g).write_bytes((head + '><darktable:history><rdf:Seq><rdf:li darktable:num="0"/></rdf:Seq>'
                               '</darktable:history><dc:subject><rdf:Seq><rdf:li>places</rdf:li><rdf:li>France</rdf:li>'
                               '<rdf:li>Nice</rdf:li></rdf:Seq></dc:subject><lr:hierarchicalSubject><rdf:Bag><rdf:li>'
                               'places|France|Nice</rdf:li></rdf:Bag></lr:hierarchicalSubject></rdf:Description>'
                               '</rdf:RDF></x:xmpmeta>').encode())
    KW.edit(g, ["beach"], ["nice"])
    t = LB.sidecar(g).read_bytes().decode()
    ET.fromstring(t)
    assert KW.read(t) == ["places", "France", "beach"] and 'darktable:num="0"' in t and "\r\n" in t
    assert "<rdf:li>places|France</rdf:li><rdf:li>beach</rdf:li></rdf:Bag></lr:" in t, t
    # nothing but attributes, as other programs write it
    LB.sidecar(g).write_text(head + "/></rdf:RDF></x:xmpmeta>")
    KW.edit(g, ["one"])
    ET.fromstring(LB.sidecar(g).read_bytes())
    assert KW.of_photo([g]) == ["one"]
    # files it can't add to are left alone and named; the others still get theirs
    odd = {"x.NEF": b"not xmp", "y.NEF": b"<rdf:Description>\xff</rdf:Description>"}
    for n, b in odd.items():
        (d / n).write_bytes(b"raw")
        LB.sidecar(d / n).write_bytes(b)
    now, failed = KW.edit_many([[d / "x.NEF"], [d / "gone.NEF"], [d / "y.NEF"], [g]], ["two"])
    assert [Path(p).name for p, _e in failed] == ["x.NEF", "gone.NEF", "y.NEF"] and now[str(g)] == ["one", "two"]
    assert all(LB.sidecar(d / n).read_bytes() == b for n, b in odd.items()) and not LB.sidecar(d / "gone.NEF").exists()
    # rating while keywords are being saved: both arrive
    th = threading.Thread(target=lambda: [KW.edit(g, [f"k{i}"]) for i in range(60)])
    th.start()
    for i in range(60):
        LB.write_sidecar(g, rating=i % 6)
    th.join()
    assert len(KW.of_photo([g])) == 62 and LB.read_sidecar(g)[0] == 5


@check("keywords from other programs: inside JPEG, PNG and TIFF, and in DSC_0001.xmp; taking one away leaves those files alone")
def _():
    import struct
    import xml.etree.ElementTree as ET
    import ir_export as E
    import ir_xmp as X
    from unveil import keywords as KW
    from unveil import library as LB
    d = TMP / "kwother"
    d.mkdir()
    base = cv2.imencode(".jpg", scene(300, 200, 3))[1].tobytes()

    def iptc(*words, enc="utf-8"):
        d_ = b"".join(struct.pack(">BBBH", 0x1C, 2, 25, len(w.encode(enc))) + w.encode(enc) for w in words)
        d_ = b"Photoshop 3.0\0" + b"8BIM\x04\x25\0\0\0\0\0\x03abc\0" + b"8BIM\x04\x04\0\0" + struct.pack(">I", len(d_)) + d_
        return b"\xff\xed" + struct.pack(">H", len(d_) + 2) + d_
    f = d / "a.jpg"
    f.write_bytes(base[:2] + iptc("Zo\u00eb", "sea") + base[2:])
    assert KW.inside(f) == ["Zo\u00eb", "sea"]
    f.write_bytes(base[:2] + iptc("Zo\u00eb", enc="latin-1") + base[2:])
    assert KW.inside(f) == ["Zo\u00eb"], "read again after the file changed, also in the old alphabet"
    win = "lake;two words\0".encode("utf-16-le")
    E.embed(f, exif=E.exif_block([(0x9C9E, 1, len(win), win)], []))
    assert X.read(f)["windows"] == ["lake", "two words"] and KW.inside(f) == ["Zo\u00eb"]
    words = ["R&D <x>", "\u6d77", "forest", "a\x01b\nc"]
    E.embed(f, xmp=X.packet(words))
    want = ["R&D <x>", "\u6d77", "forest", "a b c"]
    assert KW.inside(f) == want, KW.inside(f)
    ET.fromstring(X.packet(words))
    png, tif = d / "b.png", d / "c.tif"
    cv2.imwrite(str(png), scene(300, 200, 4))
    E.embed(png, xmp=X.packet(words))
    C.save_result(tif, scene(300, 200, 5), xmp=X.packet(words))
    assert KW.inside(png) == KW.inside(tif) == want
    assert cv2.imread(str(png)) is not None and cv2.imread(str(tif), cv2.IMREAD_UNCHANGED) is not None
    assert len(X.packet(["\u6d77" * 100] * 1000)) < 65000 and X.packet([]) == b""
    # cut off or damaged anywhere: no error
    for p in (f, png, tif):
        whole = p.read_bytes()
        q = d / ("cut" + p.suffix)
        rng = np.random.default_rng(1)
        for n in range(0, min(len(whole), 1500), 7):
            q.write_bytes(whole[:n])
            X.read(q)
            bad = bytearray(whole)
            for i in rng.integers(0, min(len(bad), 1500), 6):
                bad[i] = rng.integers(0, 256)
            q.write_bytes(bad)
            X.read(q)
        q.unlink()
    # Adobe's sidecar: for the RAW, not for the JPEG beside it, unless it says so
    raw, jpg, adobe = d / "DSC_1.NEF", d / "DSC_1.JPG", d / "DSC_1.xmp"
    raw.write_bytes(b"raw")
    jpg.write_bytes(base)

    def lightroom(ext=""):
        return ('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                '<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/"' + ext + '><dc:subject><rdf:Bag><rdf:li>Iceland'
                '</rdf:li><rdf:li>Paris, France</rdf:li></rdf:Bag></dc:subject></rdf:Description></rdf:RDF></x:xmpmeta>')
    adobe.write_text(lightroom())
    real, held = Path.read_text, [2]                       # another program holds it for a moment

    def busy(p, *a, **k):
        if p == adobe and held[0]:
            held[0] -= 1
            raise PermissionError(13, "in use", str(p))
        return real(p, *a, **k)
    Path.read_text = busy
    try:
        assert KW.outside(raw) == ["Iceland", "Paris, France"] and not held[0], "a file in use counted as one without keywords"
    finally:
        Path.read_text = real
    assert KW.of_photo([raw]) == ["Iceland", "Paris, France"] and KW.of_photo([jpg]) == []
    adobe.write_text(lightroom(' photoshop:SidecarForExtension="JPG"'))
    assert KW.of_photo([raw]) == [] and KW.of_photo([jpg]) == ["Iceland", "Paris, France"]
    adobe.write_text(lightroom(' photoshop:SidecarForExtension="NEF"'))
    assert KW.of_photo([raw]) == ["Iceland", "Paris, France"] and KW.of_photo([jpg]) == []
    alone = d / "alone.jpg"
    alone.write_bytes(base)
    (d / "alone.xmp").write_text(lightroom())
    assert KW.of_photo([alone]) == ["Iceland", "Paris, France"]
    # changing them: everything goes in Unveil's sidecar, the other places stay as they are
    keep = {p: p.read_bytes() for p in (raw, jpg, adobe, f)}
    KW.edit(raw, ["ICELAND"])
    assert not LB.sidecar(raw).exists(), "there already: nothing to save"
    KW.edit(raw, ["snow"], ["iceland"])
    t = LB.sidecar(raw).read_bytes().decode()
    ET.fromstring(t)
    assert KW.read(t) == ["Paris, France", "snow"] == KW.of_photo([raw]), t
    KW.edit(raw, (), ["snow", "paris, france"])
    assert KW.of_photo([raw]) == [], "a keyword taken away came back"
    KW.edit(raw, ["Iceland"])
    assert KW.of_photo([raw]) == ["Iceland"]
    KW.edit(raw, (), ["Iceland"])
    assert KW.of_photo([raw]) == []
    LB.write_sidecar(raw, rating=2)
    assert KW.of_photo([raw]) == [] and LB.read_sidecar(raw)[0] == 2
    now, failed = KW.edit_many([[f]], (), ["forest"])          # only taking away, no sidecar yet
    assert not failed and now[str(f)] == ["R&D <x>", "\u6d77", "a b c"], now
    adobe.write_text(lightroom().replace("Iceland", "added later"))
    assert KW.of_photo([raw]) == ["added later"]
    keep.pop(adobe)
    assert all(p.read_bytes() == b for p, b in keep.items()), "a photo was changed"


@check("HEIC and HIF photos: upright, right colours, Canon's HDR at ordinary brightness, and their camera data")
def _():
    import importlib.util
    import struct
    import ir_export as E
    import ir_heif as I
    import ir_meta
    from unveil import batch as BT
    from unveil import library as LB
    from unveil import review_util as RU
    d = TMP / "heif"
    d.mkdir()
    # without the library: says what to do, and nothing else breaks
    keep = sys.modules.get("pillow_heif")
    sys.modules["pillow_heif"] = None
    try:
        (d / "none.HEIC").write_bytes(b"x")
        for read in (lambda: C.load_photo(d / "none.HEIC"), lambda: RU.load_rgb(d / "none.HEIC", 300)):
            try:
                read()
                raise AssertionError("no error")
            except ValueError as e:
                assert "nstall" in str(e), e
    finally:
        sys.modules.pop("pillow_heif")
        if keep is not None:
            sys.modules["pillow_heif"] = keep
    (d / "none.HEIC").unlink()
    assert {p.suffix for p, _t in LB.pair_up([Path("A.CR3"), Path("A.HIF"), Path("B.HIF")])} == {".CR3", ".HIF"}
    assert LB.pair_up([Path("A.CR3"), Path("A.HIF")]) == [(Path("A.CR3"), Path("A.HIF"))]
    assert LB.twin_kind(Path("A.HIF")) == "HIF" and LB.twin_kind(Path("A.jpeg")) == "JPG"
    if importlib.util.find_spec("pillow_heif") is None:
        raise _Skip("pillow-heif isn't installed")
    import pillow_heif as P
    if not P.libheif_info()["HEIF"]:
        raise _Skip("this pillow-heif can't write test photos")

    def save(name, img, **how):
        kind = "RGB" if img.dtype == np.uint8 else "RGB;16"
        P.encode(kind, img.shape[1::-1], np.ascontiguousarray(img).tobytes(), str(d / name), **{"quality": -1, "chroma": 444, **how})
        return d / name

    # taken in portrait: the file says twice how to turn it (to HEIC programs, and in the EXIF), and it is turned once
    tags = E.exif_block([(0x010F, 2, 6, b"Canon\0"), (0x0110, 2, 15, b"Canon EOS R6m2\0"), (0x0112, 3, 1, struct.pack("<H", 6))],
                        [(0x8827, 3, 1, struct.pack("<H", 400))])
    pic = scene(600, 400, 5)
    f = save("plain.HEIC", pic, exif=tags)
    img, info = C.load_photo(f)
    pic = cv2.rotate(pic, cv2.ROTATE_90_CLOCKWISE)
    assert img.dtype == np.uint8 and img.shape == pic.shape and cv2.absdiff(img, pic).max() <= 3 and info["kind"] == "image", (img.shape, img.dtype)
    m = ir_meta.read(f)
    assert m["camera"] == "Canon EOS R6m2" and m["iso"] == 400 and m["orientation"] == 1 == C.exif_orientation(f), m
    small = RU.load_rgb(f, 150)
    assert small.shape == (150, 100, 3) and small.dtype == np.uint8
    assert F.load_grey(f, 300).shape == (300, 200)
    assert f in LB.list_photos(d)

    # 10 bits: white stays white
    ramp = np.repeat(np.repeat(np.linspace(0, 65535, 64).astype(np.uint16)[None], 16, 0), 4, 1)[..., None].repeat(3, 2)
    got = C.load_photo(save("ten.hif", ramp))[0]
    assert got.dtype == np.uint16 and got.max() == 65535 and np.abs(got.astype(int) - ramp).max() < 300

    # Canon's HDR: brightness in nits, BT.2020 colours
    def hdr(light):                          # linear sRGB colours, 1 = 203 nits
        x = np.maximum(light @ np.linalg.solve(I._to_xyz(I._XYZ[9]), I._to_xyz(I._XYZ[1])).T, 0) * 203 / 10000
        y = x ** (2610 / 16384)
        return (((3424 / 4096 + 2413 / 128 * y) / (1 + 2392 / 128 * y)) ** (2523 / 32) * 65535 + 0.5).astype(np.uint16)
    cols = np.array([(0.1, 0.1, 0.1), (0.5, 0.5, 0.5), (0.4, 0.3, 0.15), (1, 1, 1), (2, 2, 2), (4.9, 4.9, 4.9), (4, 2, 1)], float)
    f = save("CANON.HIF", hdr(np.repeat(np.repeat(cols[None], 32, 0), 32, 1)), color_primaries=9, transfer_characteristics=16,
             matrix_coefficients=9, full_range_flag=1)
    img, info = C.load_photo(f)
    assert info["hdr"] and info["bits"] == 10 and img.dtype == np.uint16
    got = I._srgb_light()[img[16, 16::32]]
    assert np.abs(got[:3] - cols[:3]).max() < 0.01, got
    assert (np.diff(got[[1, 3, 4, 5], 1]) > 0.02).all() and got[5].min() > 0.99, "lights keep their detail"
    assert np.abs(got[6] / got[6].max() - (1, 0.5, 0.25)).max() < 0.03, "lights keep their colour"
    assert abs(float(I.to_srgb(np.full((4, 4, 3), 49151, np.uint16), {"nclx_profile": {"transfer_characteristics": 18, "color_primaries": 9}}).mean())
               / 65535 - 0.907) < 0.01, "HLG: 75% is white"

    # a phone's wider colours, by its profile
    def s15(*v):
        return b"".join(struct.pack(">i", round(x * 65536)) for x in v)
    parts = {b"rXYZ": b"XYZ " + bytes(4) + s15(.51512, .24120, -.00105), b"gXYZ": b"XYZ " + bytes(4) + s15(.29198, .69225, .04189),
             b"bXYZ": b"XYZ " + bytes(4) + s15(.15710, .06657, .78407),
             b"rTRC": b"para" + bytes(4) + struct.pack(">HH", 3, 0) + s15(2.4, 1 / 1.055, 0.055 / 1.055, 1 / 12.92, 0.04045)}
    table, data, at = b"", b"", 132 + 12 * len(parts)
    for k, v in parts.items():
        table, data = table + struct.pack(">4sII", k, at + len(data), len(v)), data + v
    icc = bytes(128) + struct.pack(">I", len(parts)) + table + data
    grey_red = np.zeros((2, 2, 3), np.uint8) + np.uint8([[[128, 128, 128], [200, 100, 100]]])
    out = I.to_srgb(grey_red, {"icc_profile": icc})[0] / 257
    assert np.abs(out[0] - 128).max() < 1 and out[1][0] > 210 and out[1][1] < 97, out
    assert I.to_srgb(grey_red, {"icc_profile": b"nonsense"}) is grey_red

    # develop and save one; a damaged one says so
    done = BT.develop_one(f, {"params": dict(C.default_params(), exposure=0.5), "steps": []}, d / "done.tif")
    assert done and cv2.imread(str(d / "done.tif"), -1).shape[:2] == img.shape[:2]
    (d / "cut.hif").write_bytes(f.read_bytes()[:300])
    try:
        C.load_photo(d / "cut.hif")
        raise AssertionError("no error")
    except ValueError as e:
        assert "cut.hif" in str(e), e


@check("keywords and stars inside CR3 and HEIC, and stars from other programs; taking them away sticks and changes no photo")
def _():
    import struct
    import xml.etree.ElementTree as ET
    import ir_export as E
    import ir_xmp as X
    from ir_meta import CANON_UUID
    from unveil import keywords as KW
    from unveil import library as LB
    d = TMP / "kwboxes"
    d.mkdir()

    def xmp(inner="", attrs="", words=()):
        lis = "".join(f"<rdf:li>{w}</rdf:li>" for w in words)
        return ('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                '<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
                f'xmlns:dc="http://purl.org/dc/elements/1.1/"{attrs}>{inner}<dc:subject><rdf:Bag>{lis}</rdf:Bag>'
                '</dc:subject></rdf:Description></rdf:RDF></x:xmpmeta>')

    def star(n):
        return f"<xmp:Rating>{n}</xmp:Rating>"

    def box(kind, *parts, long=False):
        b = b"".join(parts)
        return struct.pack(">I4sQ", 1, kind, len(b) + 16) + b if long else struct.pack(">I4s", len(b) + 8, kind) + b
    win = "lake;two words\0".encode("utf-16-le")
    tiff = E.exif_block([(0x4749, 3, 1, struct.pack("<H", 75)), (0x9C9E, 1, len(win), win)], [])
    tiff = tiff[tiff.index(b"II*\0"):]

    def cr3(text, long=False, tags=b""):
        return (box(b"ftyp", b"crx \0\0\0\1crx isom") +
                box(b"moov", box(b"uuid", CANON_UUID, box(b"CNCV", b"x" * 30), box(b"CMT1", tags or b"II*\0" + bytes(8)))) +
                box(b"uuid", X._XMP_UUID, text.encode(), b" " * 500) + box(b"mdat", bytes(4000), long=long))
    # as the camera writes it
    raw = d / "R.CR3"
    raw.write_bytes(cr3(xmp(star(0))))
    assert KW.inside(raw) == [] and KW.outside_rating(raw) == 0 and KW.rating([raw], [""]) == 0
    raw.write_bytes(cr3(xmp(star(4), words=("R&amp;D", "\u6d77")), long=True))
    assert KW.inside(raw) == ["R&D", "\u6d77"] and KW.outside_rating(raw) == 4
    tagged = d / "T.CR3"
    tagged.write_bytes(cr3("", tags=tiff))
    assert KW.inside(tagged) == ["lake", "two words"] and KW.outside_rating(tagged) == 4

    # HEIC: the items' places in the file, or in a box of their own
    def heic(text, how=0, ver=1):
        num = lambda n: struct.pack(">I" if ver == 2 else ">H", n)
        text = text.encode()
        half, exif = len(text) // 2, struct.pack(">I", 6) + b"Exif\0\0" + tiff
        infe = lambda i, kind, rest: box(b"infe", bytes([3 if ver == 2 else 2, 0, 0, 0]), num(i), b"\0\0", kind, rest)
        names = box(b"iinf", bytes(4), struct.pack(">H", 3), infe(1, b"hvc1", b"\0"), infe(2, b"Exif", b"\0"),
                    infe(3, b"mime", b"\0application/rdf+xml\0"))
        start = 0
        for _ in range(2):                                 # (the second time with the right places)
            def item(i, *bits):
                return (num(i) + (struct.pack(">H", how) if ver else b"") + b"\0\0" + struct.pack(">IH", start, len(bits)) +
                        b"".join(struct.pack(">II", *b) for b in bits))
            places = box(b"iloc", bytes([ver, 0, 0, 0, 0x44, 0x40]), num(3), item(1, (0, 5)), item(2, (0, len(exif))),
                         item(3, (len(exif), half), (len(exif) + half, len(text) - half)))
            top = box(b"ftyp", b"heic\0\0\0\0mif1heic")
            inner = box(b"meta", bytes(4), box(b"hdlr", bytes(24)), names, *((box(b"idat", exif, text),) if how else ()), places)
            start = 0 if how else len(top + inner) + 8
        return top + inner + box(b"mdat", exif, text)
    h = d / "p.heic"
    for how, ver in ((0, 0), (0, 1), (1, 1), (0, 2)):
        h.write_bytes(heic(xmp(star(2), words=("sea",)), how, ver))
        got = X.read(h)
        assert KW.read(got["xmp"]) == ["sea"] and got["windows"] == ["lake", "two words"] and got["rating"] == 4, (how, ver, got)
        assert KW.outside_rating(h) == 2, "the XMP counts first"
        h.unlink()
        KW._SEEN.clear()
    # cut off or damaged: no error, and no endless reading
    for whole in (cr3(xmp(star(4))), heic(xmp(star(4))), heic(xmp(star(4)), 1)):
        rng = np.random.default_rng(2)
        q = d / "cut.CR3"
        for n in range(0, 1200, 9):
            q.write_bytes(whole[:n])
            X.read(q)
            bad = bytearray(whole)
            for i in rng.integers(0, min(1200, len(bad)), 5):
                bad[i] = rng.integers(0, 256)
            q.write_bytes(bad)
            X.read(q)
        q.unlink()

    # every way of writing stars
    for text, n in ((xmp(star(5)), 5), (xmp(attrs=' xmp:Rating="3"'), 3), (xmp(attrs=" xmp:Rating='-1'"), -1),
                    ('<a xap:Rating="2"/>', 2), (xmp(star(9)), 5), (xmp(), None), ("", None),
                    ("<MicrosoftPhoto:Rating>99</MicrosoftPhoto:Rating>", 5), ('<a MicrosoftPhoto:Rating="25"/>', 2)):
        assert KW.stars(text) == n, (text, KW.stars(text))
    assert [X.stars(p) for p in (0, 1, 25, 50, 75, 99)] == [0, 1, 2, 3, 4, 5]
    jpg = d / "R.JPG"
    jpg.write_bytes(cv2.imencode(".jpg", scene(60, 40, 3))[1].tobytes())
    E.embed(jpg, exif=E.exif_block([(0x4746, 3, 1, struct.pack("<H", 2)), (0x4749, 3, 1, struct.pack("<H", 99))], []))
    assert KW.outside_rating(jpg) == 2

    # which one counts: Unveil's, Adobe's, the one inside; the RAW's before its JPEG's
    def shown(*files):
        return KW.rating(files, [LB.sidecar_text(f) for f in files])
    before = {p: p.read_bytes() for p in (raw, jpg)}
    adobe = d / "R.xmp"
    assert shown(raw, jpg) == 4 and shown(jpg) == 2
    adobe.write_text(xmp(star(3)))
    assert shown(raw, jpg) == 3 and shown(jpg) == 2
    clock = adobe.stat().st_mtime_ns
    adobe.write_text(xmp(star(0)))
    os.utime(adobe, ns=(clock, clock))                     # saved again within one tick of a coarse clock (Windows, memory cards)
    assert KW.outside_rating(raw) == 0 and shown(raw, jpg) == 2, "taken away in Lightroom"
    adobe.write_text(xmp())
    assert shown(raw) == 4, "Adobe's file says nothing about stars"
    adobe.unlink()
    KW.edit(raw, ["night"])                                # a new sidecar doesn't hide them, for Darktable either
    assert LB.read_sidecar(raw)[0] == 4 == shown(raw)
    LB.write_sidecar(jpg, labels=["red"])
    assert LB.read_sidecar(jpg) == (2, ["red"])
    LB.write_sidecar(raw, rating=1)
    assert shown(raw, jpg) == 1
    LB.write_sidecar(raw, rating=0)
    assert shown(raw, jpg) == 0, "stars taken away came back"
    KW.edit(raw, (), ["R&D"])                              # both notes in one file
    ET.fromstring(LB.sidecar(raw).read_bytes())
    assert shown(raw) == 0 and "R&D" not in KW.of_photo([raw])
    LB.write_sidecar(raw, rating=5)
    LB.write_sidecar(raw, rating=0)
    assert LB.sidecar_text(raw).count("noRating") == 1 and shown(raw) == 0
    LB.sidecar(raw).unlink()
    LB.write_sidecar(raw, rating=0)
    ET.fromstring(LB.sidecar(raw).read_bytes())
    assert shown(raw) == 0
    # a sidecar an earlier Unveil made for a keyword says 0 without meaning it; Darktable means it
    LB.sidecar(raw).write_text(LB.new_sidecar(raw, 0))
    assert shown(raw) == 4
    LB.sidecar(raw).write_text(LB.new_sidecar(raw, 0).replace("xmpMM:Der", 'darktable:xmp_version="5" xmpMM:Der'))
    assert shown(raw) == 0
    assert all(p.read_bytes() == b for p, b in before.items()), "a photo was changed"


@check("keywords in saved photos: JPEG, PNG and TIFF, only when wanted; nothing changes for a photo without any")
def _():
    from unveil import batch as BT, export_opts as EO, keywords as KW
    from unveil import library as LB
    import ir_export as E
    import ir_xmp as X
    d = TMP / "kwexport"
    d.mkdir()
    src, plain = d / "p.jpg", d / "q.jpg"
    for p in (src, plain):
        cv2.imwrite(str(p), scene(400, 300, 6))
    E.embed(src, xmp=X.packet(["secret", "forest"]))
    KW.edit(src, ["snow"], ["secret"])
    cur = {"params": C.default_params(), "steps": [], "look": "Test"}
    exiftool = list(H._EXIFTOOL)
    kinds = [None] + ([H._exiftool()] if H._exiftool() else [])
    try:
        for tool in kinds:
            H._EXIFTOOL[:] = [tool]
            for ext in (".jpg", ".png", ".tif"):
                def saved(p, **o):
                    out = d / f"out{ext}"
                    return BT.develop_one(p, cur, out, options=EO.clean(o) if o else None)

                def pixels(p):
                    return cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
                a = pixels(saved(plain))
                for o in ({}, {"meta": "camera", "keywords": True}, {"meta": "copyright", "keywords": True, "author": "Me"},
                          {"space": "srgb_icc"}):
                    out = saved(src, **o)
                    assert KW.inside(out) == ["forest", "snow"], (tool, ext, o, KW.inside(out))
                    assert np.array_equal(pixels(out), a), "the picture itself changed"
                for o in ({"keywords": False}, {"meta": "none"}, {"meta": "camera"}):
                    out = saved(src, **o)
                    assert KW.inside(out) == [] and b"secret" not in out.read_bytes(), (tool, ext, o)
            H._EXIFTOOL[:] = [None]
            C.save_result(d / "before.jpg", scene(400, 300, 7), None)
            EO.save_photo(d / "now.jpg", scene(400, 300, 7), plain)
            assert (d / "before.jpg").read_bytes() == (d / "now.jpg").read_bytes()
    finally:
        H._EXIFTOOL[:] = exiftool
    # a RAW and its JPEG share theirs; a cleaned copy gets those of its photo
    raw = d / "p.NEF"
    raw.write_bytes(b"raw")
    KW.edit(raw, ["night"])
    assert KW.for_export(raw) == KW.for_export(src) == ["night", "forest", "snow"], KW.for_export(raw)
    copy_ = d / "p_clean.tif"
    C.save_result(copy_, scene(400, 300, 6), xmp=X.packet(["secret"]))
    KW.note_cleaned([copy_], [raw, src])
    KW.edit(copy_, ["mine"])
    assert KW.for_export(copy_)[:3] == ["night", "forest", "snow"] and "mine" in KW.for_export(copy_)
    # choices saved by an earlier version keep saying no more than they did
    assert EO.clean({"meta": "camera"})["keywords"] is False and EO.clean({})["keywords"] is True
    assert "with keywords" in EO.describe(EO.clean({"meta": "camera", "keywords": True}))
    assert EO.describe(EO.clean({"keywords": False})) == "without keywords" and EO.plain(EO.DEFAULTS)
    return "also with ExifTool" if len(kinds) > 1 else "ExifTool not installed: copying with it not tested"


@check("Library search: every word must be found, in names, keywords, filter and subfolder")
def _():
    from unveil import keywords as KW
    root = Path("/photos/2026")

    def e(name, words=(), tag="", twin=None):
        return {"path": root / name, "twin": root / twin if twin else None, "keywords": list(words), "tag": tag}
    es = [e("DSC_0001.NEF", ["Café", "night sky"], "720", "DSC_0001.JPG"), e("Iceland/DSC_0002.NEF", ["sky", "night"]),
          e("b.jpg", ["forest"], "590")]

    def find(q):
        return [i for i, x in enumerate(es) if KW.matches(x, KW.terms(q), root)]
    assert find("") == find('  "" ') == [0, 1, 2]
    assert find("cafe") == find("CAFÉ") == [0] and find("jpg") == [0, 2]
    assert find("sky night") == [0, 1] and find('"night sky"') == [0] == find('"night sky')
    assert find("iceland") == [1] and find("2026") == [] and find("r72") == [0] and find("dsc forest") == []
    es[2]["keywords"] = ["sea"]                                  # changed since the last search
    assert find("forest") == [] and find("sea") == [2]
    assert KW.count(es)[0] == ("Café", 1)
    many = [e(f"DSC_{i}.NEF", ["Café"]) for i in range(20000)]
    KW.matches(many[0], ["x"], root)
    t0 = time.time()
    assert sum(KW.matches(x, KW.terms("dsc_1999"), root) for x in many) == 11
    assert time.time() - t0 < 5
    return f"20000 photos in {time.time() - t0:.2f} s"


@check("Library: keywords on several photos, search while typing, keys typed in a field don't rate (needs Qt)")
def _():
    try:
        from PySide6 import QtCore, QtWidgets
        from PySide6.QtTest import QTest
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import keywords as KW
    from unveil import library as LB
    from unveil.app import MainWindow
    d = TMP / "kwtab"
    d.mkdir()
    for i in range(4):
        cv2.imwrite(str(d / f"P{i}.jpg"), scene(300, 200, 90 + i))
    shutil.copy(d / "P0.jpg", d / "P0.NEF")                       # a RAW and its JPEG
    photos = {p.name: p.read_bytes() for p in d.iterdir()}
    KW.edit(d / "P1.jpg", ["lake"])
    w = MainWindow()

    def wait(done, what=""):
        t0 = time.time()
        while not done() and time.time() - t0 < 30:
            app.processEvents()
            time.sleep(0.01)
        assert done(), what
    try:
        lib = w.library
        w.resize(1400, 900)
        w.show()
        w.tabs.setCurrentWidget(lib)
        w.activateWindow()
        lib.show_box.setCurrentIndex(0)
        lib.open_folder(d)
        wait(lambda: len(getattr(lib, "entries", [])) == 4 and str(lib.entries[0]["path"]).startswith(str(d)), "read")
        by = {e["path"].stem: e for e in lib.entries}
        assert by["P1"]["keywords"] == ["lake"] and "lake" in lib.keywords.known and not lib.keywords.edit.isEnabled()

        def select(*stems):
            lib.grid.clearSelection()
            for i in range(lib.grid.count()):
                it = lib.grid.item(i)
                it.setSelected(lib._entry(it)["path"].stem in stems)
            app.processEvents()

        def chips():
            return [b.text() for b in lib.keywords.buttons]
        select("P0", "P1")
        assert chips() == ["lake  1 of 2"]
        lib.focus_keywords()
        QTest.keyClicks(lib.keywords.edit, "river 3, Lake, " + ", ".join(f"long keyword {i}" for i in range(12)))       # r and 3 would reject and rate
        QTest.keyClick(lib.keywords.edit, QtCore.Qt.Key_Return)
        wait(lambda: not lib.keywording, "saved")
        assert chips()[0] == "Lake" and chips()[-1] == "river 3" and len(chips()) == 14 and lib.keywords.edit.text() == "", chips()
        area, last = lib.panel_area, lib.keywords.buttons[-1]
        wait(lambda: area.viewport().rect().contains(last.mapTo(area.viewport(), last.rect().bottomRight())),
             "the keywords just added are in view")
        lib.change_keywords(remove=[f"long keyword {i}" for i in range(12)])
        wait(lambda: not lib.keywording, "taken away again")
        assert chips() == ["Lake", "river 3"], chips()
        assert KW.of_photo([d / "P0.jpg"]) == KW.of_photo([d / "P0.NEF"]) == ["river 3", "Lake"]
        assert KW.of_photo([d / "P1.jpg"]) == ["lake", "river 3"] and not LB.sidecar(d / "P2.jpg").exists()
        assert by["P0"]["rating"] == by["P1"]["rating"] == 0
        # two changes right after each other are both saved, in order
        select("P2", "P3")
        lib.change_keywords(add=["sea", "sand"])
        lib.change_keywords(remove=["sand"])
        lib.load_folder()                                         # and reading the folder meanwhile loses nothing
        assert lib.busy_tasks()
        token = lib.load_token
        old = lib.entries
        wait(lambda: not lib.keywording and lib.entries is not old and lib.load_token == token, "saved and read")
        assert [e["keywords"] for e in lib.entries[2:]] == [["sea"], ["sea"]]
        # search
        lib.focus_search()
        QTest.keyClicks(lib.search, "river")
        wait(lambda: lib.grid.count() == 2, "found while typing")
        assert all(e["rating"] == 0 for e in lib.entries)
        QTest.keyClicks(lib.search, "zz")
        wait(lambda: lib.grid.count() == 0, "nothing found")
        assert "Nothing found" in lib.count_lbl.text()
        QTest.keyClick(lib.search, QtCore.Qt.Key_Escape)
        wait(lambda: lib.grid.count() == 4, "Esc clears the search")
        select("P1", "P2")
        i = chips().index("river 3  1 of 2")
        lib.keywords.buttons[i].click()
        acts = {a.text(): a for a in lib.keywords.menu.actions()}
        assert "Add 'river 3' to all 2 photos" in acts and "Remove 'river 3' from 1 photo" in acts, list(acts)
        acts["Find photos with 'river 3'"].trigger()
        lib.keywords.menu.close()
        assert lib.search.text() == '"river 3"' and lib.grid.count() == 2
        lib.search.clear()
        # stars from another program show, and stay away once taken off
        (d / "P3.xmp").write_text('<rdf:Description xmp:Rating="4"/>')
        for want in (4, 0):
            old = lib.entries
            lib.load_folder()
            wait(lambda: lib.entries is not old and not lib.busy_tasks(), "read again")
            wait(lambda: lib.grid.count() == 4, "shown")
            assert [e["rating"] for e in lib.entries if Path(e["path"]).name == "P3.jpg"] == [want]
            select("P3")
            lib.rate(0)
        (d / "P3.xmp").unlink()
        # a sidecar that can't be changed is reported
        LB.sidecar(d / "P3.jpg").write_text("something else")
        wait(lambda: lib.grid.count() == 4, "search cleared")
        select("P3")
        lib.change_keywords(add=["x"])
        wait(lambda: not lib.keywording)
        assert "P3.jpg" in lib.keywords.note.text() and lib.keywords.note.isVisible()
        assert {n: (d / n).read_bytes() for n in photos} == photos, "a photo was changed"
    finally:
        w.server.close()
        w.close()
        w.deleteLater()
        app.processEvents()


@check("rename: names from parts, RAW+JPEG together, names in use, and what isn't a name")
def _():
    from unveil import rename as RN
    d = TMP / "renameplan"
    d.mkdir()
    for n in ("DSC_0001.NEF", "DSC_0001.JPG", "DSC_0002.NEF", "DSC_0003.jpg", "trip_2.jpg", "day_1.NEF.xmp", "day_2.xmp"):
        (d / n).write_bytes(b"x")
    es = [{"path": d / "DSC_0001.NEF", "twin": d / "DSC_0001.JPG", "tag": "720"},
          {"path": d / "DSC_0002.NEF", "twin": None, "tag": ""}, {"path": d / "DSC_0003.jpg", "twin": None, "tag": "uv"}]
    about = {str(d / "DSC_0001.NEF"): {"taken": "2026-05-02 09:08:07", "sure": True, "camera": "NIKON D90"},
             str(d / "DSC_0002.NEF"): {"taken": "2026-05-01 23:00:00", "sure": True, "camera": "a/b:c"},
             str(d / "DSC_0003.jpg"): {"taken": "2026-05-03 00:00:00", "sure": False, "camera": ""}}

    def names(pattern, **kw):
        p = RN.plan(es, pattern, about=about, **kw)
        assert not p["problem"], p["problem"]
        return [r.names for r in p["rows"]], p
    got, p = names("{date} {time}_{number}", start=9, digits=2)
    assert got == [("2026-05-02 090807_09.NEF", "2026-05-02 090807_09.JPG"), ("2026-05-01 230000_10.NEF",),
                   ("2026-05-03 000000_11.jpg",)], got
    assert (p["changed"], p["taken"], p["unsure"]) == (3, 0, 1), p
    assert names("{number}", order=RN.TAKEN, digits=1)[0] == [("1.NEF",), ("2.NEF", "2.JPG"), ("3.jpg",)]
    # an empty part takes its separator with it; what a photo says can't break the name
    assert names("{camera}_{filter}_{name}")[0] == [("NIKON D90_720nm_DSC_0001.NEF", "NIKON D90_720nm_DSC_0001.JPG"),
                                                    ("a-b-c_DSC_0002.NEF",), ("uv_DSC_0003.jpg",)]
    # the same name for all, and names other files have, also with another ending or only a sidecar left
    assert [n[0] for n in names("trip")[0]] == ["trip.NEF", "trip_3.NEF", "trip_4.jpg"]
    assert [n[0] for n in names("Day_{number}", digits=1)[0]] == ["Day_1_2.NEF", "Day_2_2.NEF", "Day_3.jpg"]
    assert [n[0] for n in names("day_1")[0]] == ["day_1_2.NEF", "day_1_3.NEF", "day_1.jpg"]
    # a photo that has its name already keeps it
    got, p = names("DSC_0002")
    assert got == [("DSC_0002_2.NEF", "DSC_0002_2.JPG"), ("DSC_0002.NEF",), ("DSC_0002_3.jpg",)] and p["changed"] == 2, got
    assert names("{name}")[1]["changed"] == 0
    assert names("con")[0][0][0] == "_con.NEF"
    for bad in ("", " ", "{wrong}", "a{", "a/b", "a:b", "x\n", ".hidden", "n" * 300):
        assert RN.plan(es, bad, about=about)["problem"], bad
    assert not RN.needs_reading("{name}_{number}") and RN.needs_reading("{number}", RN.TAKEN) and RN.needs_reading("{camera}")
    # shown apart, a RAW and its JPEG still get one name
    apart = [{"path": d / n, "twin": None, "tag": ""} for n in ("DSC_0001.JPG", "DSC_0001.NEF")]
    assert [r.names for r in RN.plan(apart, "a{number}")["rows"]] == [("a0001.JPG", "a0001.NEF")]


@check("rename: sidecars, edit, history, tag, blur check, cleaning history and thumbnails follow, swaps too, and undo")
def _():
    import html
    from unveil import develop_store as DS, edit_history as EH, library as LB, rename as RN, review_util as RU
    d, out = TMP / "renamerun", TMP / "renameout"
    d.mkdir()
    out.mkdir()
    for i, n in enumerate(("A.NEF", "A.JPG", "B&B.NEF", "C.jpg")):
        (d / n).write_bytes(bytes([65 + i]) * 5000)
        os.utime(d / n, (1.7e9, 1.7e9))                              # same size and date, as in a burst
    LB.write_sidecar(d / "A.NEF", rating=4)
    LB.write_sidecar(d / "A.JPG", rating=4)
    LB.write_sidecar(d / "B&B.NEF", rating=2)
    (d / "A_01.NEF.xmp").write_text('<x xmpMM:DerivedFrom="A.NEF"/>')   # Darktable's duplicate
    (d / "A.xmp").write_text("adobe")
    (d / "A.NEF.pp3").write_text("rawtherapee")
    (d / "notes.txt").write_text("stays")
    before = {p.name: p.read_bytes() for p in d.iterdir()}
    DS.put(d / "A.NEF", {"params": {"hue": 11}})
    DS.put(d / "B&B.NEF", {"params": {"hue": 22}})
    EH.write(d / "A.NEF", [{"name": "Mine", "when": "", "settings": {"params": {"hue": 1}}}], [], 0)
    LB.tags().set([d / "A.NEF"], "720")
    LB.tags().set([d / "B&B.NEF"], "590")
    svc = core.focus_service()
    for n, s in (("A.NEF", 10), ("B&B.NEF", 20)):
        svc.store.data[svc.store.key(d / n)] = {"src": str(d / n), "score": s, "name": n, "decision": "keep"}
    svc.registry.folder.mkdir(parents=True, exist_ok=True)
    svc.registry.add_label({"src": str(d / "A.NEF"), "camera": "RENAME CAM"}, "sharp")
    hist = H.History(out)
    (out / "A_clean.tif").write_bytes(b"clean")
    hist.record(d / "A.NEF", out / "A_clean.tif")
    thumbs = core.data_dir() / "thumbs"
    thumbs.mkdir(exist_ok=True)
    for n in ("A.NEF", "B&B.NEF"):
        RU.thumb_path(d / n, thumbs).write_bytes(n.encode())

    class Albums:
        calls = []

        def store(self):
            return self

        def renamed(self, moved):
            self.calls.append(moved)
    real, RN.albums = RN.albums, Albums()
    row = lambda files, *names: RN.Row(tuple(d / f for f in files), names)
    try:
        # A and B swap, C joins the queue for a name that comes free
        steps = []
        res = RN.run([row(["C.jpg"], "C2.jpg"), row(["A.NEF", "A.JPG"], "B&B.NEF", "B&B.JPG"), row(["B&B.NEF"], "A.NEF")],
                     lambda i, n: steps.append((i, n)))
        assert res["photos"] == 3 and not res["failed"] and not res["problems"], res
        assert steps == [(1, 3), (2, 3), (3, 3)]
        assert res["moved"] == {str(d / a): str(d / b) for a, b in (("A.NEF", "B&B.NEF"), ("A.JPG", "B&B.JPG"),
                                                                   ("B&B.NEF", "A.NEF"), ("C.jpg", "C2.jpg"))}, res["moved"]
        assert Albums.calls == [res["moved"]]
        assert sorted(p.name for p in d.iterdir()) == sorted((
            "A.NEF", "A.NEF.xmp", "B&B.NEF", "B&B.JPG", "B&B.NEF.xmp", "B&B.JPG.xmp", "B&B_01.NEF.xmp", "B&B.xmp",
            "B&B.NEF.pp3", "C2.jpg", "notes.txt"))
        assert (d / "B&B.NEF").read_bytes() == before["A.NEF"] and (d / "A.NEF").read_bytes() == before["B&B.NEF"]
        assert LB.read_sidecar(d / "B&B.NEF")[0] == 4 and LB.read_sidecar(d / "A.NEF")[0] == 2
        assert f'DerivedFrom="{html.escape("B&B.NEF")}"' in LB.sidecar_text(d / "B&B.NEF")
        assert 'DerivedFrom="A.NEF"' in LB.sidecar_text(d / "A.NEF")
        assert "B&amp;B.NEF" in (d / "B&B_01.NEF.xmp").read_text()
        assert DS.get(d / "B&B.NEF")["params"]["hue"] == 11 and DS.get(d / "A.NEF")["params"]["hue"] == 22
        assert DS.get(d / "A.NEF")["path"] == str(d / "A.NEF")
        assert EH.read(d / "B&B.NEF")["versions"][0]["name"] == "Mine" and not EH.read(d / "A.NEF")["versions"]
        assert LB.tags().get(d / "B&B.NEF") == "720" and LB.tags().get(d / "A.NEF") == "590"
        got = svc.store.get(d / "B&B.NEF")
        assert got["score"] == 10 and got["src"] == str(d / "B&B.NEF") and got["name"] == "B&B.NEF"
        assert json.loads(Path(svc.registry.labels_path).read_text().splitlines()[-1])["src"] == str(d / "B&B.NEF")
        assert RU.thumb_path(d / "B&B.NEF", thumbs).read_bytes() == b"A.NEF"
        assert RU.thumb_path(d / "A.NEF", thumbs).read_bytes() == b"B&B.NEF"
        assert LB.cleaned_outputs_of(d / "B&B.NEF", LB.cleaned_index(d, out)) == [out / "A_clean.tif"]
        # and back
        res = RN.run(res["undo"])
        assert res["photos"] == 3 and not res["failed"], res
        assert {p.name: p.read_bytes() for p in d.iterdir()} == before
        assert DS.get(d / "A.NEF")["params"]["hue"] == 11 and LB.tags().get(d / "A.NEF") == "720"
        assert svc.store.get(d / "A.NEF")["score"] == 10 and EH.read(d / "A.NEF")["versions"]
        # a cleaned copy with another name is still that photo's copy
        assert RN.run([RN.Row((out / "A_clean.tif",), ("done.tif",))])["photos"] == 1
        assert LB.cleaned_outputs_of(d / "A.NEF", LB.cleaned_index(d, out)) == [out / "done.tif"]
        # only the RAW: its JPEG keeps its tag, and the RAW takes one along
        res = RN.run([row(["A.NEF"], "raw.NEF")])
        assert LB.tags().get(d / "raw.NEF") == LB.tags().get(d / "A.JPG") == "720"
        assert (d / "raw.xmp").exists() and (d / "A.JPG.xmp").exists() and not (d / "A.NEF").exists()
        res = RN.run(res["undo"])
        assert res["photos"] == 1 and {p.name: p.read_bytes() for p in d.iterdir()} == before, res
        # an edit left by an earlier photo of that name isn't taken over
        DS.put(d / "gone.jpg", {"params": {"hue": 99}})
        RN.run([row(["C.jpg"], "gone.jpg")])
        assert DS.get(d / "gone.jpg") is None
        # capitals only
        res = RN.run([row(["A.NEF", "A.JPG"], "a.NEF", "a.JPG")])
        assert res["photos"] == 1, res
        assert DS.get(d / "a.NEF")["params"]["hue"] == 11 and LB.tags().get(d / "a.NEF") == "720"
    finally:
        RN.albums = real
        LB.tags().set([d / n for n in ("A.NEF", "a.NEF", "B&B.NEF", "raw.NEF")], "")
        for k in [k for k in svc.store.data if "renamerun" in k]:
            del svc.store.data[k]


@check("rename: a photo that can't be renamed keeps everything, the others go on, nothing is overwritten")
def _():
    from unveil import develop_store as DS, library as LB, rename as RN
    d = TMP / "renamefail"
    d.mkdir()

    def fresh(*names):
        for p in d.iterdir():
            p.unlink()
        for n in names:
            (d / n).write_text(n)
    has = lambda: {p.name: p.read_text() for p in d.iterdir()}
    row = lambda files, *names: RN.Row(tuple(d / f for f in files), names)
    real = os.rename
    stuck = set()

    def rename(a, b):
        if Path(a).name in stuck:
            raise PermissionError(13, "in use")
        real(a, b)
    waits, RN._WAITS = RN._WAITS, ()
    try:
        os.rename = rename
        # the JPEG is in use: the RAW and its sidecar go back too
        fresh("1.NEF", "1.JPG", "1.NEF.xmp", "2.jpg")
        DS.put(d / "1.NEF", {"params": {"hue": 5}})
        stuck = {"1.JPG"}
        res = RN.run([row(["1.NEF", "1.JPG"], "x.NEF", "x.JPG"), row(["2.jpg"], "y.jpg")])
        assert res["photos"] == 1 and [n for n, _w in res["failed"]] == ["1.NEF"] and "in use" not in res["failed"][0][1], res
        assert set(has()) == {"1.NEF", "1.JPG", "1.NEF.xmp", "y.jpg"} and DS.get(d / "1.NEF")["params"]["hue"] == 5
        # 1 -> 2 -> 3 with 2 in use: 1 stays as well
        fresh("1.jpg", "2.jpg")
        stuck = {"2.jpg"}
        res = RN.run([row(["1.jpg"], "2.jpg"), row(["2.jpg"], "3.jpg")])
        assert len(res["failed"]) == 2 and has() == {"1.jpg": "1.jpg", "2.jpg": "2.jpg"} and not res["undo"], res
        # a swap that stops halfway: back to the old names
        res = RN.run([row(["1.jpg"], "2.jpg"), row(["2.jpg"], "1.jpg")])
        assert len(res["failed"]) == 2 and has() == {"1.jpg": "1.jpg", "2.jpg": "2.jpg"} and not res["moved"], (res, has())
        # the edit can't be saved (disk full): the photo keeps its name
        stuck = set()
        fresh("1.NEF")
        restore = DS.restore

        def full(*_a):
            raise OSError(28, "No space left on device")
        DS.restore = full
        try:
            res = RN.run([row(["1.NEF"], "x.NEF")])
        finally:
            DS.restore = restore
        assert res["failed"] == [("1.NEF", "the disk is full")] and set(has()) == {"1.NEF"} and DS.get(d / "1.NEF"), res
        # a file that came since the names were worked out
        fresh("1.jpg", "x.jpg", "2.jpg", "z.jpg.xmp")
        res = RN.run([row(["1.jpg"], "x.jpg"), row(["2.jpg"], "z.jpg")])
        assert len(res["failed"]) == 2 and has()["x.jpg"] == "x.jpg" and "1.jpg" in has(), res
        # tags that can't be saved are reported; the photo has its name
        fresh("1.jpg")
        LB.tags().set([d / "1.jpg"], "uv")
        write, LB.write_json = LB.write_json, full
        try:
            res = RN.run([row(["1.jpg"], "x.jpg")])
        finally:
            LB.write_json = write
        assert res["photos"] == 1 and "filter tags" in res["problems"][0], res
        LB.tags().set([d / "1.jpg"], "")
        # a long queue for each other's names, in the worst order
        fresh(*(f"{i}.jpg" for i in range(300)))
        t0 = time.time()
        res = RN.run([row([f"{i}.jpg"], f"{i + 1}.jpg") for i in range(300)])
        assert res["photos"] == 300 and has() == {f"{i + 1}.jpg": f"{i}.jpg" for i in range(300)}, res["failed"][:3]
        return f"300 in a row in {time.time() - t0:.1f}s"
    finally:
        os.rename, RN._WAITS = real, waits


@check("Library: Rename window, the photo open in Develop, lists in other tabs, undo (needs Qt)")
def _():
    try:
        from PySide6 import QtCore, QtWidgets
        from PySide6.QtTest import QTest
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import develop_store as DS, library as LB, rename as RN, rename_dialog as RD
    from unveil.app import MainWindow
    d = TMP / "renametab"
    d.mkdir()
    for i in range(4):
        cv2.imwrite(str(d / f"P{i}.jpg"), scene(300, 200, 90 + i))
    w = MainWindow()

    def wait(done, what=""):
        t0 = time.time()
        while not done() and time.time() - t0 < 30:
            app.processEvents()
            time.sleep(0.01)
        assert done(), what
    real, seen = RD.RenameDialog.exec, {}

    def answer(dlg):
        dlg.show()
        wait(lambda: dlg.plan is not None or dlg.note.text().startswith("There is"), "names worked out")
        seen["first"] = dlg.edit.text(), dlg.note.text()
        dlg.edit.setText("{wrong}")
        assert not dlg.ok.isEnabled()
        dlg.accept()                                          # Enter: not with names that are out of date
        assert dlg.isVisible()
        wait(lambda: "wrong" in dlg.note.text())
        dlg.edit.setText("Lake ")
        dlg._add("number")
        dlg.digits.setValue(2)
        dlg.start.setValue(1)
        wait(lambda: dlg.plan is not None and dlg.ok.isEnabled())
        seen["names"] = [dlg.list.topLevelItem(i).text(1) for i in range(dlg.list.topLevelItemCount())]
        seen["button"] = dlg.ok.text()
        dlg.accept()
        return dlg.result()
    RD.RenameDialog.exec = answer
    try:
        core.save_state({"rename": None})
        lib, dv = w.library, w.develop
        w.resize(1400, 900)
        w.show()
        w.tabs.setCurrentWidget(lib)
        lib.show_box.setCurrentIndex(0)
        lib.open_folder(d)
        wait(lambda: len(getattr(lib, "entries", [])) == 4 and lib.entries[0]["path"] == d / "P0.jpg", "read")
        dv.load(d / "P1.jpg")
        wait(lambda: not dv.loading and dv.src is not None and len(dv.film.entries()) == 4, "opened")
        dv._slider_moved("hue", 33, False)                         # not saved yet when the rename starts
        dv.hold_settings(dv._snapshot(), d / "P2.jpg")
        w.clean.add_paths([str(d / "P1.jpg")])
        w.clean.runner.add_job(core.make_job(w.clean.settings(), [d / "P2.jpg"]))
        w.combine.stack_list.addItem(str(d / "P2.jpg"))
        lib.grid.clearSelection()
        lib.rename_photos()
        assert not seen, "nothing selected: not asked"
        for i in (2, 1):                                           # the clicked one last: numbers still follow the grid
            lib.grid.item(i).setSelected(True)
        lib.grid.setCurrentItem(lib.grid.item(1), QtCore.QItemSelectionModel.NoUpdate)
        lib.renaming = 5
        lib.rename_photos()
        assert not seen and "busy" in w.status_text(), w.status_text()
        lib.renaming = 0
        QTest.keyClick(lib.grid, QtCore.Qt.Key_R, QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier)
        assert seen["first"][0] == RN.FIRST and "2 photos don't say" in seen["first"][1], seen
        assert seen["names"] == ["Lake 01.jpg", "Lake 02.jpg"] and seen["button"] == "Rename 2 photos", seen
        assert lib.busy_tasks() and lib._working.isVisible()
        lib._working.reject()
        assert lib._working.isVisible(), "Esc doesn't let go of photos being renamed"
        wait(lambda: not lib.renaming, "renamed")
        names = lambda: [e["path"].name for e in lib.entries]
        wait(lambda: names() == ["Lake 01.jpg", "Lake 02.jpg", "P0.jpg", "P3.jpg"], "read again")
        assert {e["path"].name for e in lib._selected()} == {"Lake 01.jpg", "Lake 02.jpg"}, "still selected"
        assert "Renamed 2 photos" in lib.batch_lbl.text() and not lib.unrename_btn.isHidden()
        new = d / "Lake 01.jpg"
        assert DS.get(new)["params"]["hue"] == 33 and not DS.exists(d / "P1.jpg")
        assert dv._cur_path() == dv._settings_path == str(new) and dv.info_lbl.text().startswith("Lake 01.jpg")
        assert dv._clip_name == "Lake 02.jpg"
        wait(lambda: dv.film._index() == 0, "the filmstrip follows")
        dv._slider_moved("hue", 44, False)                         # the open photo's edit goes on under its new name
        dv.flush_settings()
        assert DS.get(new)["params"]["hue"] == 44 and not DS.exists(d / "P1.jpg")
        assert [Path(f).name for f in w.clean.files] == ["Lake 01.jpg"]
        assert [Path(f).name for f in w.clean.runner.jobs[-1]["files"]] == ["Lake 02.jpg"]
        assert w.combine._stack_files()[-1] == str(d / "Lake 02.jpg")
        assert core.load_state()["rename"]["pattern"] == "Lake {number}"
        lib.undo_rename()
        wait(lambda: not lib.renaming and names() == ["P0.jpg", "P1.jpg", "P2.jpg", "P3.jpg"], "back")
        assert DS.get(d / "P1.jpg")["params"]["hue"] == 44 and dv._cur_path() == str(d / "P1.jpg")
        assert lib.unrename_btn.isHidden() and "old names back" in lib.batch_lbl.text(), lib.batch_lbl.text()
        lib._grid_menu(lib.grid.visualItemRect(lib.grid.item(1)).center())
        assert any(a.text().startswith("Rename") for a in lib._menu.actions())
        lib._menu.close()
    finally:
        RD.RenameDialog.exec = real
        core.save_state({"rename": None, "combine": {}})
        w.clean.runner.jobs.clear()
        core.L.save_queue([])
        for n in ("P1.jpg", "Lake 01.jpg"):
            DS.forget(d / n)
        w.server.close()
        w.close()
        w.deleteLater()
        app.processEvents()


@check("library: RAW+JPEG pairing, filter tags, cleaned copies matched by content")
def _():
    from unveil import library as LB
    d = TMP / "card" / "123NCD90"
    d.mkdir(parents=True)
    for n in ("A.NEF", "A.JPG", "B.JPG"):
        (d / n).write_bytes(n.encode() * 1000)
    pairs = LB.pair_up(LB.list_photos(d))
    assert [(a.name, b.name if b else None) for a, b in pairs] == [("A.NEF", "A.JPG"), ("B.JPG", None)], pairs
    LB.tags().set([d / "A.NEF"], "590")
    assert LB.tags().get(d / "A.JPG") == "590" and LB.raw_wb_for(d / "A.NEF") == "LifePixel Super Color 590nm"
    out = TMP / "out"
    hist = H.History(out / "123NCD90")
    (out / "123NCD90").mkdir(parents=True, exist_ok=True)
    (out / "123NCD90" / "A_clean.tif").write_bytes(b"x")
    hist.record(d / "A.NEF", out / "123NCD90" / "A_clean.tif")
    other = TMP / "card" / "122NCD90"                    # a different photo with the same name
    other.mkdir()
    (other / "A.NEF").write_bytes(b"different" * 500)
    idx = LB.cleaned_index(d, out)
    assert [p.name for p in LB.cleaned_outputs_of(d / "A.NEF", idx)] == ["A_clean.tif"]
    assert LB.cleaned_outputs_of(other / "A.NEF", LB.cleaned_index(other, out)) == []


@check("library: card import skips photos already there (by content)")
def _():
    from unveil import library as LB
    card = TMP / "DCIM" / "100NCD90"
    dest = TMP / "Unprocessed"
    card.mkdir(parents=True)
    (dest / "099NCD90").mkdir(parents=True)
    (card / "DSC_0001.NEF").write_bytes(b"photo one" * 3000)
    (card / "DSC_0002.NEF").write_bytes(b"photo two" * 3000)
    (dest / "099NCD90" / "renamed.NEF").write_bytes(b"photo one" * 3000)
    todo, dup = LB.plan_import([card], dest)
    assert [s.name for s, _ in todo] == ["DSC_0002.NEF"] and [s.name for s, _ in dup] == ["DSC_0001.NEF"]
    done = LB.copy_files(todo)
    assert done[0].read_bytes() == (card / "DSC_0002.NEF").read_bytes()
    assert (card / "DSC_0002.NEF").exists()               # copied, not moved


@check("develop: per-photo settings remembered")
def _():
    from unveil import develop_store as DS
    f = TMP / "DSC_0100.NEF"
    snap = {"params": C.default_params(), "steps": [], "action_label": "", "look": "Original (no changes)",
            "raw_wb": "LifePixel Super Color 590nm", "engine": "Darktable", "highlights": "Inpaint opposed (default)"}
    snap["params"]["exposure"] = 0.7
    DS.put(f, snap)
    back = DS.get(f)
    assert DS.same({k: back[k] for k in snap}, snap) and DS.exists(f) and not DS.exists(TMP / "other.NEF")
    assert "Darktable" in DS.describe(back)


@check("develop selected: batch looks, names, own settings, skipping")
def _():
    from unveil import batch as BT
    from unveil import develop_store as DS
    d = TMP / "batch"
    d.mkdir(exist_ok=True)
    a, b = d / "IMG_0001.JPG", d / "IMG_0002.JPG"
    cv2.imwrite(str(a), cv2.cvtColor(scene(600, 400, 1), cv2.COLOR_RGB2BGR))
    cv2.imwrite(str(b), cv2.cvtColor(scene(600, 400, 2), cv2.COLOR_RGB2BGR))
    cur = {"params": C.default_params(), "steps": [], "action_label": "", "look": "Swap test (demo)",
           "raw_wb": "As shot (camera)", "engine": "Unveil (fast)", "highlights": ""}
    cur["params"]["exposure"] = 1.5                   # the open photo's own exposure: not copied by default
    cur["params"]["mixer"] = C.SWAP_RB
    own = dict(cur, look="Own look", params=C.default_params())
    DS.put(b, own)
    entries = [{"path": a, "twin": None, "outputs": [], "tag": ""}, {"path": b, "twin": None, "outputs": [], "tag": ""}]
    out = d / "Color"
    todo, left = BT.plan(entries, cur, BT.OWN_ELSE_CURRENT, out_dir=out, ext=".tif")
    names = sorted(o.name for _, _, o in todo)
    assert names == ["IMG_0001_Swap_test.tif", "IMG_0002_Own_look.tif"], names
    assert next(s for src, s, _ in todo if src == a)["params"]["exposure"] == 0, "exposure was copied"
    done, failed = BT.develop_many(todo)
    assert not failed and len(done) == 2, failed
    img = cv2.imread(str(out / "IMG_0001_Swap_test.tif"), cv2.IMREAD_UNCHANGED)
    assert img is not None and img.dtype == np.uint16 and img.shape[:2] == (400, 600), None if img is None else img.shape
    todo2, left2 = BT.plan(entries, cur, BT.OWN_ELSE_CURRENT, out_dir=out, ext=".tif")
    assert not todo2 and left2["exists"] == 2, left2
    todo3, left3 = BT.plan(entries, cur, BT.OWN_ONLY, out_dir=out, ext=".jpg")
    assert [s for s, _, _ in todo3] == [b] and left3["no_settings"] == 1
    assert a.stat().st_size and DS.get(a) is None           # the originals untouched, nothing remembered for them


@check("videos: a look on every frame, steady colours, sound kept")
def _():
    from unveil import batch as BT
    from unveil import video as V
    d = TMP / "video"
    d.mkdir(exist_ok=True)
    src = d / "DSC_0950.AVI"                   # like the D90's: Motion JPEG AVI, 24 fps
    w, h, n = 640, 360, 48
    vw = cv2.VideoWriter(str(src), cv2.VideoWriter_fourcc(*"MJPG"), 24, (w, h))
    for i in range(n):
        f = np.zeros((h, w, 3), np.uint8)
        f[:] = (40 + 2 * i, 90, 170)           # BGR: getting bluer through the clip
        cv2.rectangle(f, (50 + 8 * i, 100), (150 + 8 * i, 250), (30, 200, 60), -1)
        vw.write(f)
    vw.release()
    meta = V.info(src)
    assert meta["frames"] == n and (meta["width"], meta["height"]) == (w, h), meta
    from unveil import library as LB
    from unveil import review_util as RU
    assert src in LB.list_media(d), "the Library doesn't list videos"
    th = RU.load_rgb(src, 200)
    assert th.shape[1] == 200 and th.dtype == np.uint8, th.shape          # its thumbnail
    p = C.default_params()
    p["mixer"] = C.SWAP_RB
    steps = C.build_steps(p, [{"op": "auto_levels", "enabled": True, "supported": True}])
    ctx = C.measure(steps, V.analysis_strip(src), w)
    a = V.colour_frame(V.read_frame(src, 5), steps, ctx)
    b = V.colour_frame(V.read_frame(src, 5), steps, dict(ctx))
    assert np.array_equal(a, b), "the same frame came out differently"
    notes = []
    for label, use_ff in (("ffmpeg", True), ("no ffmpeg", False)):
        if use_ff and not V.ffmpeg():
            notes.append("ffmpeg not installed - only the silent fallback tested")
            continue
        real = V.ffmpeg
        if not use_ff:
            V.ffmpeg = lambda: None
        try:
            out = d / f"out_{'ff' if use_ff else 'cv'}{V.out_suffix(src, V.ffmpeg())}"
            note = V.export(src, out, steps, ctx)
        finally:
            V.ffmpeg = real
        got = V.info(out)
        assert abs(got["frames"] - n) <= 1 and (got["width"], got["height"]) == (w, h), (label, got)
        o = V.read_frame(out, 20).reshape(-1, 3).mean(0)
        s = V.read_frame(src, 20).reshape(-1, 3).mean(0)
        assert o[2] > o[0] and s[0] > s[2], (label, "red and blue weren't swapped", o, s)   # RGB order
        assert (note == "") == use_ff, (label, note)
    # Batch Develop picks the cleaned copy of a video and saves a video
    clean = d / "DSC_0950_clean.AVI"
    import shutil
    shutil.copyfile(src, clean)
    entry = {"path": src, "twin": None, "outputs": [clean], "tag": ""}
    cur = {"params": p, "steps": [], "look": "Swap test", "raw_wb": "As shot (camera)", "engine": "Unveil (fast)"}
    todo, _ = BT.plan([entry], cur, BT.CURRENT_ALL, out_dir=d / "Color", ext=".tif")
    assert todo[0][0] == clean and todo[0][2].suffix in (".mp4", ".avi"), todo
    done, failed = BT.develop_many(todo)
    assert done and not failed, failed
    return "; ".join(notes) or "with sound via ffmpeg"


@check("develop selected: JPEG quality, smaller size, 2 at a time, NDVI legend, video trim")
def _():
    from unveil import batch as BT
    from unveil import video as V
    d = TMP / "batch2"
    d.mkdir(exist_ok=True)
    entries = []
    for i in range(4):
        f = d / f"IMG_{i:04d}.JPG"
        cv2.imwrite(str(f), cv2.cvtColor(scene(900, 600, 40 + i), cv2.COLOR_RGB2BGR))
        entries.append({"path": f, "twin": None, "outputs": [], "tag": ""})
    ndvi = next(p for p in C.BUILTIN_PRESETS if p["name"].startswith("NDVI"))
    cur = {"params": C.default_params(), "steps": copy.deepcopy(ndvi["steps"]), "look": ndvi["name"],
           "raw_wb": "As shot (camera)", "engine": "Unveil (fast)"}
    out = d / "Color"
    todo, _ = BT.plan(entries, cur, BT.CURRENT_ALL, out_dir=out, ext=".jpg", long_edge=600)
    assert all(o.stem.endswith("_600px") for _, _, o in todo), [o.name for _, _, o in todo]
    order = []
    done, failed = BT.develop_many(todo, workers=2, quality=70, long_edge=600,
                                   progress=lambda i, n, src, err: order.append(i))
    assert not failed and len(done) == 4 and order == [1, 2, 3, 4], (failed, order)
    assert [Path(x).name for x in done] == [o.name for _, _, o in todo], "results out of order"
    img = cv2.imread(str(done[0]))
    assert img.shape[:2] == (400, 600), img.shape
    leg = done[0].with_name(done[0].stem + "_legend.png")
    assert leg.is_file() and cv2.imread(str(leg)).shape[1] == 800, "no NDVI legend"
    big, _ = BT.plan(entries[:1], cur, BT.CURRENT_ALL, out_dir=d / "q95", ext=".jpg", long_edge=600)
    BT.develop_many(big, quality=95, long_edge=600)
    assert big[0][2].stat().st_size > done[0].stat().st_size, "quality setting ignored"
    # a video saved from frame 10 to 29: 20 frames, with the content of those frames
    src = d / "DSC_0951.AVI"
    w, h, n = 320, 240, 48
    vw = cv2.VideoWriter(str(src), cv2.VideoWriter_fourcc(*"MJPG"), 24, (w, h))
    for i in range(n):
        f = np.zeros((h, w, 3), np.uint8)
        f[:] = (5 * i, 5 * i, 5 * i)
        vw.write(f)
    vw.release()
    steps = C.build_steps(C.default_params(), [])
    ctx = C.measure(steps, V.analysis_strip(src), w)
    cut = d / "cut.avi"
    real = V.ffmpeg
    V.ffmpeg = lambda: None
    try:
        V.export(src, cut, steps, ctx, trim=(10, 29))
    finally:
        V.ffmpeg = real
    got = V.info(cut)
    assert abs(got["frames"] - 20) <= 1, got
    first = float(V.read_frame(cut, 0).mean())
    assert abs(first - 50) < 8, first
    return f"4 photos 2 at a time, 600 px JPEGs, legend PNG; video cut to {got['frames']} frames"


@check("darktable: settings file matches Darktable 5.6.2's own layout")
def _():
    from unveil import darktable as DT
    assert DT.exposure_params(0.7).hex() == "00000000000080b93333333f00004842000080c00000000001000000"
    assert DT.highlight_params(5).hex().startswith("05000000") and len(DT.highlight_params(4)) == 48
    x = DT.make_xmp("DSC_0001.dng", 1.0, 4)
    assert 'operation="exposure"' in x and 'operation="highlights"' in x and 'auto_presets_applied="1"' in x


@check("outside programs: Darktable and GIMP installed for everyone, for one user or in a folder of your own are found")
def _():
    import types
    from unveil import darktable as DT, lenses as LZ, programs as PG
    d = TMP / "programs"
    env, listed = dict(os.environ), PG._listed
    keep = {k: core.load_state().get(k) for k in ("tools",)}

    def put(*parts):
        f = d.joinpath(*parts)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"")
        return str(f)
    try:
        os.environ.update(ProgramFiles=str(d / "pf"), LOCALAPPDATA=str(d / "local"), PATH=str(d / "nothing"))
        os.environ.pop("ProgramW6432", None)
        os.environ.pop("ProgramFiles(x86)", None)
        core.save_state({"tools": {}})
        PG._listed = lambda _p: [d / "own"]
        assert PG.find("darktable") == PG.find("gimp") == ""
        own = put("own", "bin", "darktable-cli.exe")
        assert DT.find_cli() == own
        user = put("local", "Programs", "darktable", "bin", "darktable-cli.exe")
        assert DT.find_cli() == user
        (d / "local" / "Programs" / "darktable" / "share" / "lensfun").mkdir(parents=True)
        share = LZ.darktable_share()                       # (Windows may spell the same folder in two ways: LONGNA~1)
        assert share and share.samefile(d / "local" / "Programs" / "darktable" / "share"), f"its lens profiles: {share}"
        assert DT.find_cli() == user and DT.find_cli(own) == own, "the one set in Settings counts first"
        put("local", "Programs", "GIMP 3", "bin", "gimp-console-3.10.exe")
        put("local", "Programs", "GIMP 3", "bin", "gimp-3.2.exe")
        new = put("local", "Programs", "GIMP 3", "bin", "gimp-3.10.exe")
        assert PG.find("gimp") == new
        try:
            from unveil.settings_tab import find_tool
        except ImportError:
            pass
        else:
            assert find_tool("darktable_cli") == user and find_tool("gimp") == new
        assert PG.find("darktable") == user
        everyone = put("pf", "darktable", "bin", "darktable-cli.exe")
        assert PG.find("darktable") == everyone
    finally:
        PG._listed = listed
        os.environ.clear()
        os.environ.update(env)
        core.save_state({"tools": keep["tools"] or {}})
    # Windows' list of installed programs
    folder = lambda v: [str(p).replace("\\", "/") for p in PG._folder_in(v)]
    assert folder("D:\\Photo\\darktable") == folder('"D:\\Photo\\darktable\\Uninstall.exe" /S') == \
        folder("D:\\Photo\\darktable\\bin\\darktable.exe,0") == ["D:/Photo/darktable"] and folder("") == []
    assert folder("D:\\My apps\\GIMP 3\\uninst\\unins000.exe") == ["D:/My apps/GIMP 3"]
    entries = {"a": {"DisplayName": "darktable 5.6", "InstallLocation": "D:\\dt"}, "b": {"DisplayName": "Other"}, "c": {}}

    class Key(str):
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    def value(k, name):
        if name not in entries[k]:
            raise FileNotFoundError(name)
        return entries[k][name], 1
    was = sys.modules.get("winreg")
    sys.modules["winreg"] = types.SimpleNamespace(
        HKEY_CURRENT_USER=1, HKEY_LOCAL_MACHINE=2, KEY_WOW64_64KEY=256, KEY_WOW64_32KEY=512, KEY_READ=1,
        OpenKey=lambda _root, name, *a: Key(name), QueryInfoKey=lambda k: (len(entries), 0, 0),
        EnumKey=lambda k, i: list(entries)[i], QueryValueEx=value)
    try:
        assert {str(p).replace("\\", "/") for p in PG._listed("darktable")} == {"D:/dt"} and PG._listed("gimp") == []
    finally:
        sys.modules.pop("winreg")
        if was is not None:
            sys.modules["winreg"] = was


@check("darktable: develop one RAW (optional)")
def _():
    from unveil import darktable as DT
    raw = None
    if "--raw" in sys.argv:
        raw = Path(sys.argv[sys.argv.index("--raw") + 1])
    if raw is None or not raw.is_file():
        raise _Skip("no --raw photo given")
    cli = DT.find_cli()
    if not cli:
        raise _Skip("darktable-cli not found")
    dt = DT.Darktable(cli, TMP / "dt")
    mp = PROG / "hotpixels_D90.npz"
    img, info = dt.develop(raw, mp if mp.is_file() else None, "590", exposure=1.0, max_size=800)
    assert img.dtype == np.uint16 and min(img.shape[:2]) > 300, img.shape
    t0 = time.time()
    dt.develop(raw, mp if mp.is_file() else None, "590", exposure=1.0, max_size=800)
    return f"{DT.version(cli)}, first {info['secs']}s, cached {time.time() - t0:.1f}s"


@check("combine: lines up a shifted and turned frame")
def _():
    from unveil import combine as CB
    a = C.to_float(scene(900, 600, seed=3))
    M = cv2.getRotationMatrix2D((450, 300), 1.2, 1.0)
    M[:, 2] += (14, -9)
    b = cv2.warpAffine(a, M, (900, 600), borderMode=cv2.BORDER_REFLECT)
    W, q = CB.align(a, b)
    assert W is not None and np.abs(W - M).max() < 1.0, (W, M)
    noise = np.random.default_rng(0).random((600, 900, 3)).astype(np.float32)
    W2, _ = CB.align(a, noise)
    assert W2 is None, "matched random noise"
    return f"match {q:.2f}"


@check("GIMP: its version is read from the Windows program, which can't be asked")
def _():
    import struct
    from unveil import gimp as G
    d = TMP / "gimpversion"
    d.mkdir()
    f = d / "gimp-3.2.exe"
    asked, G._asked = G._asked, lambda exe: f"console {exe.name}"
    try:
        f.write_bytes(b"MZ" * 500 + b"\xbd\x04\xef\xfe" + struct.pack("<III", 0x10000, 3 << 16 | 2, 8 << 16) + b"\0" * 40)
        assert G.version(f, True) == "3.2.8"
        f.write_bytes(b"MZ" * 500)
        assert G.version(f, True) == "3.2", "its name still tells which plugin folder it uses"
        (d / "gimp-console-3.2.exe").write_bytes(b"")
        assert G.version(f, True) == "console gimp-console-3.2.exe"
        assert G.version(d / "gimp.exe", True) == "" and G.version(f, False) == "console gimp-3.2.exe"
    finally:
        G._asked = asked


@check("GIMP plugin: compiles, never overwrites an earlier edit")
def _():
    src = (PROG / "unveil" / "gimp_plugin_template.txt").read_text(encoding="utf-8")
    src = src.replace("@@INBOX@@", repr(str(TMP / "inbox.jsonl"))).replace(
        "@@HEARTBEAT@@", repr(str(TMP / "hb.json"))).replace("@@LAUNCH@@", "['x']")
    compile(src, "plugin", "exec")
    ns = {}
    exec(src.split("class UnveilSendBack")[0].replace('gi.require_version("Gimp", "3.0")', "")
         .replace("import gi\n", "").replace("from gi.repository import Gimp, GLib, Gio  # noqa: E402\n", ""), ns)
    f = TMP / "P_look.tif"
    f.write_bytes(b"x")
    assert ns["_target"](str(f)).endswith("P_look_gimp.tif")
    (TMP / "P_look_gimp.tif").write_bytes(b"x")
    assert ns["_target"](str(f)).endswith("P_look_gimp_2.tif")
    assert ns["_target"](str(TMP / "P_look_gimp.tif")).endswith("P_look_gimp.tif")


@check("saving: an interrupted save never leaves a broken photo under the real name")
def _():
    f = TMP / "atomic.tif"
    C.save_result(f, C.to_float(scene(200, 120).astype(np.uint16) * 257))
    assert f.is_file() and not (TMP / "atomic.part.tif").exists()


@check("portrait photos: shown upright, boxes and faces line up")
def _():
    from PIL import Image
    img = scene(300, 200)                      # landscape pixels, as the camera stores them
    f = TMP / "portrait.jpg"
    ex = Image.Exif(); ex[0x0112] = 6          # "turn 90 degrees clockwise to view"
    Image.fromarray(img).save(f, exif=ex.tobytes(), quality=95)
    rgb, info = C.load_photo(f)
    assert rgb.shape[0] > rgb.shape[1], f"Develop shows it sideways: {rgb.shape}"
    for o in range(1, 9):                      # a box survives the round trip for every orientation
        b = (0.1, 0.2, 0.4, 0.5)
        back = F.orient_box(F.orient_box(b, o), o, inverse=True)
        assert np.allclose(back[:4], b, atol=1e-6), (o, back)
    assert F.orient_image(img, 6).shape[:2] == (300, 200)


@check("closing: asks first while work is in progress (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841
    from unveil.app import MainWindow
    w = MainWindow()
    try:
        assert w.busy_tasks() == [], w.busy_tasks()
        w.develop.loading, w.develop._loading_name = True, "DSC_0001.NEF"
        w.library.importing = 12
        tasks = [t for t, _ in w.busy_tasks()]
        assert any("DSC_0001.NEF" in t for t in tasks) and any("12 photos" in t for t in tasks), tasks
        asked = []
        w._ask_close = lambda tk: asked.append(tk) or "keep"
        w.show()
        w.close()
        assert asked and w.isVisible(), "closed without asking"
        w.develop.loading, w.library.importing = False, 0

        def never(tk):
            raise AssertionError("asked when nothing was running")
        w._ask_close = never
        w.close()
        assert not w.isVisible()
    finally:
        w.server.close()
        w.deleteLater()
    return f"listed: {'; '.join(tasks)}"


@check("hot-pixel engine: high-ISO photos also get per-photo detection")
def _():
    from types import SimpleNamespace
    from PIL import Image
    from unveil import cleaner_logic as CL
    d = TMP / "iso"
    d.mkdir(exist_ok=True)

    def jpg(name, iso=None, camera=True):
        ex = Image.Exif()
        if camera:
            ex[271], ex[272] = "NIKON CORPORATION", "NIKON D90"
        if iso:
            ex.get_ifd(0x8769)[34855] = iso
        f = d / name
        Image.fromarray(scene(64, 48)).save(f, exif=ex.tobytes())
        return f
    args = SimpleNamespace(detect_each_iso=1600)
    assert H._each_by_iso(args, jpg("hi.jpg", 3200))
    assert not H._each_by_iso(args, jpg("lo.jpg", 200))
    assert H._each_by_iso(args, jpg("hi_setting.jpg")), "a D90 Hi ISO photo (no ISO in EXIF) should count as high"
    assert not H._each_by_iso(args, jpg("plain.jpg", camera=False)), "a file without camera EXIF isn't high ISO"
    assert not H._each_by_iso(SimpleNamespace(detect_each_iso=0), jpg("hi2.jpg", 3200))
    s = dict(CL.DEFAULTS, input=str(d), output=str(d / "out"))
    assert CL.build_args(s, set_global=False).detect_each_iso == 1600          # on by default
    on_all = CL.build_args(dict(s, detect_each=True), set_global=False)
    assert on_all.detect_each and not on_all.detect_each_iso
    assert CL.build_args(dict(s, detect_each_iso=0), set_global=False).detect_each_iso == 0


def _sky(w, h, seed=0, noise=0.006):
    """A plain, slightly cloudy sky (float RGB): where dust shows best."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    base = 0.35 + 0.25 * yy / h + 0.05 * np.sin(xx / (w / 6) + seed)
    cl = cv2.resize(cv2.GaussianBlur(rng.random((max(2, h // 16), max(2, w // 16))).astype(np.float32), (0, 0), 3), (w, h))
    img = np.dstack([base * 0.9 + 0.2 * cl, base + 0.2 * cl, base * 1.1 + 0.2 * cl]).astype(np.float32)
    return np.clip(img + rng.normal(0, noise, img.shape).astype(np.float32), 0, 1)


DUST = [(0.2, 0.3, 0.004, 0.06), (0.7, 0.25, 0.006, 0.04), (0.5, 0.65, 0.003, 0.08), (0.85, 0.8, 0.005, 0.05)]


def _dusty(img, o=1):
    """Sensor dust (fixed on the sensor) added to an upright photo shot with EXIF orientation o."""
    import ir_retouch as R
    su = R.unorient(img, o)
    h, w = su.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    att = np.ones((h, w), np.float32)
    for u, v, rf, a in DUST:
        r = rf * max(w, h)
        att *= 1 - a * np.exp(-((xx - u * w) ** 2 + (yy - v * h) ** 2) / (2 * (r * 0.5) ** 2))
    return C.orient(su * att[..., None], o)


@check("retouch: heal, clone and dust lift work at any photo size and shape")
def _():
    import ir_retouch as R
    notes = []
    for w, h in ((640, 480), (801, 1203), (3000, 2000)):
        f = _sky(w, h, 1)
        f8 = (f * 255 + 0.5).astype(np.uint8)
        dirty = f.copy()
        r = max(4, int(0.01 * max(w, h)))
        cx, cy = w // 3, h // 2
        cv2.circle(dirty, (cx, cy), r, (0.02, 0.02, 0.02), -1)
        d16 = (dirty * 65535 + 0.5).astype(np.uint16)
        sx, sy = R.find_source(d16, cx, cy, r * 1.2)
        assert (sx - cx) ** 2 + (sy - cy) ** 2 > (2 * r) ** 2, "source overlaps the spot"
        spot = {"x": cx - w / 2, "y": cy - h / 2, "r": r * 1.2, "sx": sx - w / 2, "sy": sy - h / 2}
        sl = (slice(cy - r, cy + r), slice(cx - r, cx + r))
        for kind in ("heal", "clone"):
            out = C.to_float(R.apply_spots(d16, [dict(spot, kind=kind)], (w, h)))
            err = float(np.abs(out[sl] - f[sl]).mean())
            assert err < 0.03, f"{kind} {w}x{h}: error {err:.3f}"
        # the same spot list on a copy developed a few pixels smaller / half size
        for k in (0.995, 0.5):
            ww, hh = int(w * k), int(h * k)
            small = cv2.resize(d16, (ww, hh), interpolation=cv2.INTER_AREA)
            out = R.apply_spots(small, [dict(spot, kind="heal")], (w, h))
            assert out.shape == small.shape and out.dtype == small.dtype
        # a dust shadow: lifted, detail kept
        dd = _dusty(f)
        dx, dy = DUST[0][0] * w, DUST[0][1] * h
        rr = DUST[0][2] * max(w, h)
        fix = R.apply_spots(dd, [{"x": dx - w / 2, "y": dy - h / 2, "r": rr, "kind": "dust"}], (w, h))
        sl = (slice(int(dy - rr), int(dy + rr) + 1), slice(int(dx - rr), int(dx + rr) + 1))
        e0, e1 = float(np.abs(dd[sl] - f[sl]).mean()), float(np.abs(fix[sl] - f[sl]).mean())
        assert e1 < e0 * 0.6, f"dust lift {w}x{h}: {e0:.4f} -> {e1:.4f}"
        # untouched photo stays identical when there's nothing to do
        assert R.apply_spots(f8, [], None) is f8
        notes.append(f"{w}x{h}")
    return ", ".join(notes)


@check("retouch: dust map from several photos, any orientation, used on others")
def _():
    import ir_retouch as R
    from unveil import dustmap as DM
    w, h = 1800, 1200
    b = R.DustMapBuilder()
    for i in range(6):
        o = 6 if i % 3 == 0 else 1                     # some shot in portrait
        up = C.orient(_sky(w, h, i + 10), o)
        assert b.add(_dusty(up, o), o)
    assert not b.add(_sky(1000, 1000, 3), 1), "a photo of another size was added"
    res = b.result()
    found = [(s["x"] + w / 2, s["y"] + h / 2) for s in res["spots"]]
    hits = sum(any(abs(x - u * w) < 6 and abs(y - v * h) < 6 for x, y in found) for u, v, _, _ in DUST)
    assert hits == len(DUST) and len(found) == len(DUST), f"found {len(found)}, {hits} of {len(DUST)} real"
    m = {"camera": "TEST CAM", "size": res["size"], "photos": res["photos"], "spots": res["spots"], "made": "now"}
    DM.save({"maps": [m]})
    # a new portrait photo (EXIF orientation 8) gets the spots in the right place
    up = C.orient(_sky(w, h, 99), 8)
    dirty = _dusty(up, 8)
    sp = R.dust_spots_for(DM.find_map(*up.shape[1::-1], 8, "TEST CAM"), up.shape[1], up.shape[0], 8)
    fixed = R.apply_spots(dirty, [], None, sp)
    before, after = float(np.abs(dirty - up).mean()), float(np.abs(fixed - up).mean())
    assert after < before * 0.6, f"{before:.5f} -> {after:.5f}"
    # the same photo after it lost its orientation tag (e.g. a cleaned TIFF): found by looking
    sp2 = DM.spots_for(dirty, None, o=1, model="TEST CAM")
    assert len(sp2) == len(sp) and all(abs(a[0] - b2[0]) < 1 and abs(a[1] - b2[1]) < 1 for a, b2 in zip(sp, sp2))
    assert DM.find_map(640, 480, 1, "TEST CAM") is None
    return f"{len(found)} of {len(DUST)} dust spots, {before / max(after, 1e-9):.1f}x less dust"


@check("retouch: straighten, crop and detail steps (strips match the whole photo)")
def _():
    import ir_retouch as R
    img = (np.clip(_sky(1500, 1000, 4) + C.to_float(scene(1500, 1000, 4)) * 0.3, 0, 1) * 65535).astype(np.uint16)
    p = C.default_params()
    p.update(angle=3.0, crop=None, spots_ref=[1500, 1000])
    out = C.prepare(img, p)
    k = R.inscribed_scale(1500, 1000, 3.0)
    assert abs(out.shape[1] - 1500 * k) < 3 and abs(out.shape[0] - 1000 * k) < 3, out.shape
    p.update(angle=0.0, crop=[0.1, 0.2, 0.6, 0.9])
    assert C.prepare(img, p).shape[:2] == (700, 750)
    pt = C.prepare(np.ascontiguousarray(img.transpose(1, 0, 2)), p)
    assert pt.shape[:2] == (1500, 1000), "a crop made on a landscape photo was used on a portrait one"
    for ang in (0, 4.5, -20):
        c = R.auto_crop(1500, 1000, ang)
        assert R.crop_inside(1500, 1000, ang, c)
        assert R.crop_inside(1500, 1000, ang, R.fit_crop(1500, 1000, ang, [0, 0, 1, 1]))
    # auto straighten: a tilted horizon
    hz = np.full((1000, 1500, 3), 0.7, np.float32)
    hz[550:] = 0.3
    M = cv2.getRotationMatrix2D((750, 500), 2.5, 1)
    tilted = cv2.warpAffine(hz, M, (1500, 1000), borderMode=cv2.BORDER_REFLECT)
    a = R.auto_straighten(tilted)
    assert a is not None and abs(a - 2.5) < 0.3, a
    # detail steps: same result in strips (as saving does) and on the whole photo
    q = dict(C.default_params(), nr_lum=50, nr_color=50, sharpen=80, sharpen_mask=30, clarity=50,
             texture=40, dehaze=40, mixer=C.SWAP_RB, auto_levels=True)
    steps = C.build_steps(q)
    an = C.to_float(cv2.resize(img, (900, 600), interpolation=cv2.INTER_AREA))
    ctx = C.measure(steps, an, 1500)
    strips = C.render_full(img, steps, ctx, rows=200)
    whole = C.run_steps(C.to_float(img), steps, dict(ctx, scale=1.0, full_width=1500))
    diff = float(np.abs(strips - whole).max())
    assert diff < 1e-4, f"strips differ by {diff}"
    # neutral detail sliders change nothing
    assert not [s for s in C.build_steps(C.default_params()) if s["op"] in
                ("noise_reduction", "sharpen", "local_contrast", "dehaze")]
    return f"auto straighten {a:+.2f} (true +2.50)"


@check("retouch: layered .ora for GIMP / Krita, cropped saves keep the right size")
def _():
    import zipfile
    import ir_retouch as R
    a = _sky(320, 200, 5)
    m = R.spot_mask(320, 200, [(100, 80, 10)])
    f = TMP / "layers.ora"
    R.save_ora(f, [("Final", a, True), ("Before", a * 0.5, False), ("Spots", m, False)])
    z = zipfile.ZipFile(f)
    assert z.namelist()[0] == "mimetype" and z.read("mimetype") == b"image/openraster"
    assert z.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
    xml = z.read("stack.xml").decode()
    assert xml.count("<layer ") == 3 and 'visibility="hidden"' in xml
    lay = cv2.imdecode(np.frombuffer(z.read("data/layer0.png"), np.uint8), cv2.IMREAD_UNCHANGED)
    assert lay.dtype == np.uint16 and lay.shape == (200, 320, 3)
    msk = cv2.imdecode(np.frombuffer(z.read("data/layer2.png"), np.uint8), cv2.IMREAD_UNCHANGED)
    assert msk.shape == (200, 320, 4) and msk[80, 100, 3] > 60000 and msk[5, 5, 3] == 0
    t = C.save_result(TMP / "crop.tif", a[20:150, 30:300])
    back = cv2.imread(str(t), cv2.IMREAD_UNCHANGED)
    assert back.shape == (130, 270, 3) and back.dtype == np.uint16


@check("develop selected: spots, dust map and crop go along")
def _():
    from unveil import batch as BT
    from unveil import dustmap as DM
    d = TMP / "batch_rt"
    d.mkdir(exist_ok=True)
    src = d / "SKY_0001.png"
    sky = _sky(900, 600, 7)
    cv2.imwrite(str(src), cv2.cvtColor((_dusty(sky) * 65535).astype(np.uint16), cv2.COLOR_RGB2BGR))
    b = __import__("ir_retouch").DustMapBuilder()
    for i in range(4):
        b.add(_dusty(_sky(900, 600, 20 + i)))
    res = b.result()
    DM.save({"maps": [{"camera": "", "size": res["size"], "photos": 4, "spots": res["spots"], "made": "now"}]})
    p = C.default_params()
    p.update(auto_dust=True, crop=[0.0, 0.0, 0.5, 1.0], spots_ref=[900, 600],
             spots=[{"x": -300, "y": 0, "r": 8, "kind": "dust"}])
    s = {"params": p, "steps": [], "look": "Original (no changes)", "raw_wb": "As shot (camera)",
         "engine": "Unveil (fast)", "highlights": ""}
    out = BT.develop_one(src, s, d / "out.tif")
    img = cv2.imread(str(out), cv2.IMREAD_UNCHANGED)
    assert img.shape[:2] == (600, 450), img.shape
    got = C.to_float(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    u, v, rf, _ = DUST[0]
    x, y, r = int(u * 900), int(v * 600), int(rf * 900)
    sl = (slice(y - r, y + r), slice(x - r, x + r))
    e0 = float(np.abs(_dusty(sky)[sl] - sky[sl]).mean())
    e1 = float(np.abs(got[sl] - sky[sl]).mean())
    assert e1 < e0 * 0.6, f"dust {e0:.4f} -> {e1:.4f}"
    # another photo with "current settings for all": its own spots and crop aren't copied
    other = BT.settings_for(d / "x.png", None, s, BT.CURRENT_ALL)
    assert other["params"]["crop"] is None and other["params"]["spots"] == [] and other["params"]["auto_dust"]


@check("develop tab: spots, crop, detail, histogram and layered save (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets, QtCore
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    import zipfile
    from unveil.app import MainWindow
    from unveil import develop_store as DS

    def wait(cond, secs=30):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    d = TMP / "devtab"
    d.mkdir(exist_ok=True)
    f = d / "PORTRAIT_01.png"
    pic = np.clip(_sky(600, 900, 3) * 0.8 + C.to_float(scene(600, 900, 3)) * 0.2, 0, 1)
    dirty = pic.copy()
    cv2.circle(dirty, (300, 300), 9, (0.0, 0.0, 0.0), -1)
    cv2.imwrite(str(f), cv2.cvtColor((dirty * 65535).astype(np.uint16), cv2.COLOR_RGB2BGR))
    w = MainWindow()
    try:
        dv = w.develop
        dv.load(f)
        assert wait(lambda: not dv.loading and dv.base is not None), "photo didn't open"
        assert dv.src.shape[:2] == (900, 600), dv.src.shape
        dv.size_row.set_value(12)
        dv.toggle_spot_tool(True)
        assert dv.canvas.tool is dv.spot_tool
        tok = dv.prep_token
        dv.add_spot(300, 300)
        assert len(dv.params["spots"]) == 1 and "sx" in dv.params["spots"][0]
        assert wait(lambda: dv.prep_token == tok + 1 and dv.src is not dv.base), "spot not applied"
        fixed = C.to_float(dv.src)
        e0 = float(np.abs(dirty[294:306, 294:306] - pic[294:306, 294:306]).mean())
        e1 = float(np.abs(fixed[294:306, 294:306] - pic[294:306, 294:306]).mean())
        assert e1 < 0.5 * e0 and float(fixed[296:304, 296:304].mean()) > 0.15, (e0, e1)
        dv.undo_spot()
        assert dv.params["spots"] == []
        dv.undo_spot()                                  # nothing left to undo: harmless
        dv.add_spot(300, 300)
        # crop: enter, set a box, leave
        dv.toggle_crop(True)
        assert dv.crop_mode and dv.canvas.tool is dv.crop_tool
        dv.aspect_box.setCurrentText("Free")
        dv._aspect_changed()
        dv.set_crop([0.1, 0.1, 0.9, 0.6], final=True)
        dv.toggle_crop(False)
        assert wait(lambda: dv.src.shape[:2] == (450, 480)), dv.src.shape
        # a spot clicked on the cropped preview lands on the right place of the photo
        bx, by = dv._to_base(10, 10)
        assert abs(bx - 70) < 1 and abs(by - 100) < 1, (bx, by)
        sv = dv.spot_view()[0]
        assert abs(sv[0] - 240) < 1 and abs(sv[1] - 210) < 1, sv
        # straighten keeps the box inside the turned photo
        dv.params["angle"] = 5.0
        dv._angle_changed(False)
        assert __import__("ir_retouch").crop_inside(600, 900, 5.0, dv.params["crop"])
        dv.params["angle"] = 0.0
        dv._angle_changed(False)
        # detail + histogram
        dv.params.update(sharpen=60, nr_lum=30, clarity=20)
        dv.sync_controls()
        dv.request(True)
        assert wait(lambda: dv.hist.hist is not None), "no histogram"
        assert dv.hist.wave is not None and dv.hist.wave.shape[0] == 3, "no waveform"
        from unveil import library as LB_
        LB_.tags().set([f], "720")                        # a tagged photo shows what its filter gives
        try:
            dv.load(f, keep_view=False)
            assert wait(lambda: not dv.loading and dv.base is not None), "reload failed"
            assert dv.filter_lbl.isVisibleTo(dv) and "2 stops" in dv.filter_lbl.text(), dv.filter_lbl.text()
            assert not dv.light_lbl.isVisibleTo(dv)       # a TIFF has no RAW channels to judge
        finally:
            LB_.tags().set([f], "")
        dv.load(f, keep_view=False)
        assert wait(lambda: not dv.loading and dv.base is not None), "reload failed"
        assert not dv.filter_lbl.isVisibleTo(dv)
        from unveil import develop_tools as DTL_
        for m in DTL_.SCOPE_MODES:                        # every scope draws, and the choice is remembered
            dv.hist.set_mode(m)
            dv.hist.grab()
            assert core.load_state().get("scope_mode") == m
        for page, lay in dv.pages.items():                # nothing is cut off at the panel's narrowest
            inner_w = lay.parentWidget().minimumSizeHint().width()
            assert inner_w <= 326, f"the {page} panel needs {inner_w} px, more than its 340 px column has"
        par = DTL_._wave_rgb(dv.hist.wave, "parade")
        assert par.shape[1] == dv.hist.wave.shape[2] * 3 + 4 and par.dtype == np.uint8
        # remembered with the photo; a look keeps spots, crop and detail
        dv.flush_settings()
        saved = DS.get(f)
        assert saved and saved["params"]["spots"] and saved["params"]["crop"], "edit not remembered"
        dv.apply_preset(C.BUILTIN_PRESETS[1]["name"])
        assert dv.params["spots"] and dv.params["crop"] and dv.params["sharpen"] == 60
        # layered save
        job = dv._save_job()
        out = d / "PORTRAIT_01_layers.ora"
        dv._write(job, out, f)
        z = zipfile.ZipFile(out)
        xml = z.read("stack.xml").decode()
        assert xml.count("<layer ") == 4, xml
        top = cv2.imdecode(np.frombuffer(z.read("data/layer0.png"), np.uint8), cv2.IMREAD_UNCHANGED)
        assert top.shape[:2] == (dv.src.shape[0], dv.src.shape[1]), top.shape
        tif = d / "PORTRAIT_01_flat.tif"
        dv._write(job, tif, f)
        assert cv2.imread(str(tif), cv2.IMREAD_UNCHANGED).shape[:2] == top.shape[:2]
        dv.toggle_spot_tool(False)
        assert dv.canvas.tool is None
    finally:
        w.develop.flush_settings()
        w.server.close()
        w.deleteLater()
        app.processEvents()
    return "spot healed, crop 480x450, 4 layers"


def _tiff_blob(entries, exif=None):
    """A little-endian TIFF with IFD0 entries [(tag, 'ascii'|'short'|'rational', value)] (+ an EXIF IFD)."""
    import struct

    def ifd(ents, start):
        ents = sorted(ents)
        head = struct.pack("<H", len(ents))
        data = b""
        body_start = start + 2 + 12 * len(ents) + 4
        rows = b""
        for tag, typ, val in ents:
            if typ == "ascii":
                raw = val.encode() + b"\0"
                t, cnt = 2, len(raw)
            elif typ == "short":
                raw = struct.pack("<H", val)
                t, cnt = 3, 1
            elif typ == "long":
                raw = struct.pack("<I", val)
                t, cnt = 4, 1
            else:
                vals = val if isinstance(val, (list, tuple)) else [val]
                raw = b"".join(struct.pack("<II", int(round(v * 1000)), 1000) for v in vals)
                t, cnt = 5, len(vals)
            if len(raw) <= 4:
                rows += struct.pack("<HHI", tag, t, cnt) + raw.ljust(4, b"\0")
            else:
                rows += struct.pack("<HHII", tag, t, cnt, body_start + len(data))
                data += raw + (b"\0" if len(raw) % 2 else b"")
        return head + rows + struct.pack("<I", 0) + data
    ents = list(entries)
    first = ifd(ents + ([(0x8769, "long", 0)] if exif else []), 8)
    if exif:
        ex_off = 8 + len(first)
        first = ifd(ents + [(0x8769, "long", ex_off)], 8)
        return b"II*\0" + struct.pack("<I", 8) + first + ifd(exif, ex_off)
    return b"II*\0" + struct.pack("<I", 8) + first


def _box(typ, payload):
    import struct
    return struct.pack(">I", 8 + len(payload)) + typ.encode() + payload


@check("camera data: CR3 (Canon EOS R6 Mark II), NEF-style TIFF and JPEG EXIF")
def _():
    import ir_meta as M
    cmt1 = _tiff_blob([(0x010F, "ascii", "Canon"), (0x0110, "ascii", "Canon EOS R6m2"), (0x0112, "short", 6)])
    cmt2 = _tiff_blob([(0x829D, "rational", 8.0), (0x8827, "short", 6400), (0x920A, "rational", 35.0),
                       (0xA434, "ascii", "RF24-105mm F4 L IS USM")])
    canon_uuid = bytes.fromhex("85c0b687820f11e08111f4ce462b6a48")
    moov = _box("moov", _box("uuid", canon_uuid + _box("CMT1", cmt1) + _box("CMT2", cmt2)))
    f = TMP / "IMG_0001.CR3"
    f.write_bytes(_box("ftyp", b"crx \0\0\0\1crx isom") + moov + _box("mdat", b"\0" * 64))
    m = M.read(f)
    assert m["camera"] == "Canon EOS R6m2" and m["iso"] == 6400 and abs(m["fnumber"] - 8) < 1e-6, m
    assert m["focal"] == 35 and m["lens"] == "RF24-105mm F4 L IS USM" and m["orientation"] == 6, m
    t = TMP / "nef_like.tif"
    t.write_bytes(_tiff_blob([(0x010F, "ascii", "NIKON CORPORATION"), (0x0110, "ascii", "NIKON D90")],
                             exif=[(0x8827, "short", 3200), (0x829D, "rational", 14.0), (0x920A, "rational", 130.0)]))
    m2 = M.read(t)
    assert m2["camera"] == "NIKON D90" and m2["iso"] == 3200 and m2["focal"] == 130, m2
    from PIL import Image
    ex = Image.Exif()
    ex[271], ex[272] = "Canon", "Canon EOS R6m2"
    ex.get_ifd(0x8769)[34855] = 400
    j = TMP / "r6.jpg"
    Image.fromarray(scene(64, 48)).save(j, exif=ex.tobytes())
    m3 = M.read(j)
    assert m3["camera"] == "Canon EOS R6m2" and m3["iso"] == 400, m3


@check("CR3 (Canon R6 Mark II): colour previews and thumbnails from the JPEGs inside, turned upright")
def _():
    import struct
    import ir_focus as F
    from unveil import review_util as RU
    big = np.zeros((400, 600, 3), np.uint8)
    big[..., 2] = 220                                    # red in BGR
    big[:, :300, 1] = 90
    big = cv2.add(big, np.random.default_rng(1).integers(0, 30, big.shape, dtype=np.uint8))
    small = np.zeros((108, 162, 3), np.uint8)
    small[..., 0] = 200                                  # blue
    small = cv2.add(small, np.random.default_rng(2).integers(0, 40, small.shape, dtype=np.uint8))
    jb = cv2.imencode(".jpg", big)[1].tobytes()
    js = cv2.imencode(".jpg", small)[1].tobytes()
    cmt1 = _tiff_blob([(0x010F, "ascii", "Canon"), (0x0110, "ascii", "Canon EOS R6m2"), (0x0112, "short", 6)])
    canon_uuid = bytes.fromhex("85c0b687820f11e08111f4ce462b6a48")
    prvw_uuid = bytes.fromhex("eaf42b5e1c984b88b9fbb7dc406e4d16")
    prvw = _box("PRVW", b"\0\0\0\0" + struct.pack(">HHHHI", 1, 162, 108, 1, len(js)) + js)

    def build(off):
        stsz = _box("stsz", struct.pack(">IIII", 0, 0, 1, len(jb)))
        co64 = _box("co64", struct.pack(">IIQ", 0, 1, off))
        trak = _box("trak", _box("tkhd", b"\0" * 84) + _box("mdia", _box("minf", _box("stbl",
                    _box("stsd", b"\0" * 16) + stsz + co64))))
        moov = _box("moov", _box("uuid", canon_uuid + _box("CMT1", cmt1)) + trak)
        return _box("ftyp", b"crx \0\0\0\1crx isom") + moov + _box("uuid", prvw_uuid + b"\0" * 8 + prvw)
    head = build(0)
    head = build(len(head) + 8)                          # the JPEG starts right after mdat's header
    f = TMP / "4E2A0001.CR3"
    f.write_bytes(head + _box("mdat", jb + b"\0" * 4096))
    b = F.raw_preview_bytes(f)
    assert b == jb, "full-size JPEG not found"
    assert F.cr3_preview_bytes(f, small=True) == js, "1620x1080 preview not found"
    assert F.raw_orientation(f) == 6
    rgb = RU.load_rgb(f, 300)
    assert rgb.shape[0] > rgb.shape[1], rgb.shape        # portrait: turned upright
    r, g, bl = (float(rgb[..., k].mean()) for k in range(3))
    assert r > 150 and r > bl + 100 and g > 20, (r, g, bl)   # colour, not grey
    tif = TMP / "not_cr3.NEF"
    tif.write_bytes(_tiff_blob([(0x0112, "short", 3)]))
    assert F.cr3_preview_bytes(tif) is None and F.raw_orientation(tif) == 3
    return f"full JPEG {len(jb)} bytes and preview found, orientation 6, thumbnail in colour {rgb.shape[1]}x{rgb.shape[0]}"


@check("filters: 470nm and 850nm tags, filter cards (look, colour, stops) and their looks")
def _():
    from unveil import library as LB
    for k in ("470", "850"):
        assert k in LB.FILTERS and k in LB.FILTER_INFO, k
    for k in LB.FILTERS:
        if k:
            assert k in LB.FILTER_INFO, f"no filter card for {k}"
    c720, c850, c470 = LB.filter_card("720"), LB.filter_card("850"), LB.filter_card("470")
    assert "2 stops" in c720 and "4 stops" in c850 and "half a stop" in c470, (c720, c850, c470)
    assert LB.filter_card("") == "" and LB.filter_card("nonsense") == ""
    names = {p["name"]: p for p in C.BUILTIN_PRESETS}
    for fam in ("470", "850"):
        looks = [p for p in C.BUILTIN_PRESETS if fam in (p.get("filters") or [])]
        assert len(looks) >= 2, fam
    img = (np.random.default_rng(3).random((60, 90, 3)) * 0.8 + 0.1).astype(np.float32)
    bw = names["Infrared black & white - 850nm (bright foliage, dark sky)"]
    p = C.merge_params(bw["params"])
    steps = C.build_steps(p, bw.get("steps") or [], 1.0)
    ctx = C.measure(steps, img, img.shape[1], C.mask_context(p, img.shape[1], img.shape[0], None))
    o = np.asarray(C.render_full((img * 65535).astype(np.uint16), steps, ctx), np.float32)
    assert np.abs(o[..., 0] - o[..., 1]).max() < 0.02 and np.abs(o[..., 1] - o[..., 2]).max() < 0.02, "not mono"
    return f"{len(LB.FILTERS) - 1} filter tags with cards; 720: {c720[:60]}..."


@check("light check: little infrared in the light (LED / fluorescent) is spotted from the RAW's channels")
def _():
    from unveil import library as LB

    class _Raw:
        def __init__(self, r, g, b):
            m = np.zeros((40, 60), np.uint16)
            m[0::2, 0::2] = 512 + r
            m[0::2, 1::2] = 512 + g
            m[1::2, 0::2] = 512 + g
            m[1::2, 1::2] = 512 + b
            m[0, 0] = 16383                               # one clipped photosite: left out
            self.raw_image_visible = m
            self.raw_colors_visible = np.array([[0, 1], [3, 2]])
            self.color_desc = b"RGBG"
            self.black_level_per_channel = [512, 512, 512, 512]
            self.white_level = 16383

    class _Fr:
        def __init__(self, *rgb):
            self.raw = _Raw(*rgb)
    st = C.raw_stats(_Fr(4000, 1000, 500), step=1)
    assert abs(st["R"] - 4000 / 15871) < 1e-3 and abs(st["G"] - 1000 / 15871) < 1e-3, st
    assert 0 < st["clip"] < 0.01
    day590 = {"R": 0.3, "G": 0.1, "B": 0.05, "clip": 0, "level": 0.14}     # green/red 0.33: plenty of infrared
    led590 = {"R": 0.3, "G": 0.03, "B": 0.01, "clip": 0, "level": 0.09}    # 0.1: almost only visible red
    assert LB.light_check("590", day590) == "" and LB.light_check("590", led590)
    day_full = {"R": 0.4, "G": 0.34, "B": 0.27, "clip": 0, "level": 0.33}
    led_full = {"R": 0.2, "G": 0.26, "B": 0.2, "clip": 0, "level": 0.23}
    assert LB.light_check("full", day_full) == "" and LB.light_check("full", led_full)
    m_sun = {"exposure": 1 / 2000, "fnumber": 8, "iso": 200}
    m_dark = {"exposure": 1 / 15, "fnumber": 3.5, "iso": 6400}
    ir = {"R": 0.2, "G": 0.11, "B": 0.08, "clip": 0, "level": 0.12}
    dim = {"R": 0.01, "G": 0.006, "B": 0.004, "clip": 0, "level": 0.006}
    assert LB.light_check("720", ir, m_sun) == "" and LB.light_check("720", dim, m_dark)
    assert LB.light_check("", led590) == "" and LB.light_check("590", None) == ""
    assert LB.light_check("590", dict(led590, clip=0.2)) == ""            # mostly blown out: can't tell
    return "590 LED / full-spectrum LED / dim 720 flagged; daylight left alone"


LENSFUN_XML = """<lensdatabase version="1">
  <mount><name>Canon RF</name><compat>Canon EF</compat></mount>
  <camera><maker>Canon</maker><model>Canon EOS R6m2</model><model lang="en">EOS R6 Mark II</model>
    <mount>Canon RF</mount><cropfactor>1</cropfactor></camera>
  <camera><maker>Nikon Corporation</maker><model>Nikon D90</model><mount>Nikon F AF</mount><cropfactor>1.523</cropfactor></camera>
  <lens><maker>Canon</maker><model>Canon RF 24-105mm F4L IS USM</model><mount>Canon RF</mount><cropfactor>1.0</cropfactor>
    <calibration>
      <distortion model="ptlens" focal="24.0" a="0.024775" b="-0.084337" c="0.064191"/>
      <distortion model="ptlens" focal="105.0" a="0.013584" b="-0.046043" c="0.069072"/>
      <tca model="poly3" focal="24.0" vr="1.0002511" vb="1.0000958"/>
      <vignetting model="pa" focal="24" aperture="4" distance="1000" k1="-0.5432" k2="-0.6651" k3="0.4241"/>
      <vignetting model="pa" focal="24" aperture="8" distance="1000" k1="-0.7077" k2="0.1" k3="0.0"/>
    </calibration></lens>
  <lens><maker>Canon</maker><model>Canon EF 24-105mm f/4L IS USM</model><mount>Canon EF</mount><cropfactor>1.0</cropfactor>
    <calibration><distortion model="poly3" focal="24" k1="-0.02"/></calibration></lens>
  <lens><maker>Nikon</maker><model>Nikon AF-S DX VR Zoom-Nikkor 18-200mm f/3.5-5.6G IF-ED</model><mount>Nikon F AF</mount>
    <cropfactor>1.5</cropfactor><calibration><distortion model="ptlens" focal="18" a="0.03144" b="-0.10111" c="0.07201"/>
    </calibration></lens>
</lensdatabase>"""


@check("lens correction: lensfun profiles for the R6 Mark II and D90, distortion fixed")
def _():
    import ir_lens as L
    d = TMP / "lensfun"
    d.mkdir(exist_ok=True)
    (d / "test.xml").write_text(LENSFUN_XML, encoding="utf-8")
    db = L.LensDB([d])
    r6 = db.find_camera("Canon", "Canon EOS R6m2")
    assert r6 and r6["crop"] == 1.0
    best = db.find_lenses({"lens": "RF24-105mm F4 L IS USM"}, r6)
    assert best and best[0]["model"] == "Canon RF 24-105mm F4L IS USM", [b["model"] for b in best]
    assert db.find_lenses({"lens": "EF24-105mm f/4L IS USM"}, r6)[0]["model"].startswith("Canon EF"), "adapted EF lens"
    d90 = db.find_camera("NIKON CORPORATION", "NIKON D90")
    nk = db.find_lenses({"lens_range": (18.0, 200.0, 3.5, 5.6)}, d90)
    assert nk and "18-200" in nk[0]["model"]
    corr = L.Correction(best[0], 1.0, focal=24, fnumber=5.6, autoscale=False)
    assert corr.dist["model"] == "ptlens" and corr.vig and -0.71 < corr.vig[0] < -0.54   # between f/4 and f/8
    # a grid, distorted the way this lens distorts it, comes back straight
    w, h = 900, 600
    G = np.full((h, w), 0.8, np.float32)
    G[:, ::60] = 0.1
    G[::60, :] = 0.1
    G = cv2.GaussianBlur(G, (0, 0), 1.0)
    ud, _ = corr._units(w, h)
    cx, cy = (w - 1) / 2, (h - 1) / 2
    ru = np.linspace(0, 3, 20000)
    rd = corr._rd(ru)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    r = np.hypot(xx - cx, yy - cy) * ud
    f = np.where(r > 0, np.interp(r, rd, ru) / np.maximum(r, 1e-12), 1)
    D = cv2.remap(G, (cx + (xx - cx) * f).astype(np.float32), (cy + (yy - cy) * f).astype(np.float32), cv2.INTER_LINEAR)
    (mx, my), = corr.maps(w, h)
    fixed = cv2.remap(D, mx, my, cv2.INTER_LINEAR)
    e0, e1 = float(np.abs(D - G)[30:-30, 30:-30].mean()), float(np.abs(fixed - G)[30:-30, 30:-30].mean())
    assert e1 < e0 * 0.35, (e0, e1)
    g = corr.vignetting_gain(w, h)
    assert abs(g[h // 2, w // 2] - 1) < 0.02 and g[0, 0] > 1.5
    out = corr.apply((np.random.rand(301, 451, 3) * 65535).astype(np.uint16))
    assert out.shape == (301, 451, 3) and out.dtype == np.uint16
    # flat field: a hotspot divided out
    yy, xx = np.mgrid[0:300, 0:450].astype(np.float32)
    hot = 1 + 0.5 * np.exp(-((xx - 225) ** 2 + (yy - 150) ** 2) / (2 * 60 ** 2))
    flat_shot = C.to_gamma(np.clip(np.dstack([0.3 * hot] * 3), 0, 1))
    fm = L.flat_from([(flat_shot * 65535).astype(np.uint16)])
    photo = C.to_gamma(np.clip(np.dstack([0.25 * hot] * 3), 0, 1)).astype(np.float32)
    fl = C.to_linear(L.apply_flat(photo, fm))
    assert fl[..., 1].std() / fl[..., 1].mean() < 0.03, fl[..., 1].std() / fl[..., 1].mean()
    return f"distortion error {e0:.3f} -> {e1:.3f}"


@check("noise: measured per photo, camera profile by ISO, noise reduction keeps detail")
def _():
    import ir_noise as N
    import ir_retouch as R
    rng = np.random.default_rng(4)
    h, w = 900, 1300
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    lin = np.dstack([0.02 + 0.9 * (xx / w) * (0.3 + 0.7 * yy / h)] * 3) * np.array([0.8, 1, 0.6], np.float32)
    A = np.array([4e-4, 2e-4, 6e-4])
    B = np.array([2e-6, 1e-6, 3e-6])
    noisy = C.to_gamma(np.clip(lin + rng.normal(0, 1, lin.shape) * np.sqrt(A * lin + B), 0, 1)).astype(np.float32)
    m = N.fit(N.measure(noisy))
    for c in range(3):
        assert abs(m["A"][c] / A[c] - 1) < 0.2, (m["A"], A)
    prof = {"noiseprofiles": [{"maker": "Canon", "models": [{"model": "EOS R6 Mark II", "profiles": [
        {"iso": 100, "a": [1e-6, 1e-6, 1e-6], "b": [1e-9, 1e-9, 1e-9]},
        {"iso": 6400, "a": [6e-5, 3e-5, 5e-5], "b": [2e-7, 2e-7, 2e-7]}]}]}]}
    pf = TMP / "noiseprofiles.json"
    pf.write_text(json.dumps(prof), encoding="utf-8")
    P = N.load_profiles(pf)
    a, b = N.profile_for(P, "Canon", "Canon EOS R6m2", 800)
    assert 1e-6 < a[0] < 6e-5, a
    mixed = N.fit(N.measure(noisy), (a, b))
    assert mixed and mixed["A"][1] > 0
    # on a clean, detailed photo noise reduction set high must not wash detail away
    clean = cv2.GaussianBlur(C.to_float(scene(800, 600, 7)), (0, 0), 1.0)      # detail, no grain
    cl = R.op_noise_reduction(clean, 80, 0, 1.0, N.fit(N.measure(clean)))
    assert float(np.abs(cl - clean).mean()) < 0.01, float(np.abs(cl - clean).mean())
    return f"A fitted {[round(x / y, 2) for x, y in zip(m['A'], A)]} of the truth"


@check("tone: RAW headroom unchanged with 'clip', sigmoid keeps mid-grey, tone equalizer in strips")
def _():
    import ir_tone as T
    base = C.to_float(scene(600, 400, 8))
    dark = (C.to_gamma(C.to_linear(base) / 4) * 65535).astype(np.uint16)     # like a RAW developed with headroom
    p = dict(C.default_params(), mixer=C.SWAP_RB)
    a = C.run_steps(base, C.build_steps(p), {"scale": 1.0, "full_width": 600})
    b = C.run_steps(C.to_float(dark), C.build_steps(p, [], 4.0), {"scale": 1.0, "full_width": 600})
    assert float(np.abs(a - b).mean()) < 0.003, float(np.abs(a - b).mean())
    prm = T.sigmoid_params(1.0, 4.0)
    assert abs(T._sigmoid(np.float32(0.18), prm) - 0.18) < 1e-3 and abs(T._sigmoid(np.float32(4.0), prm) - 1) < 1e-3
    q = dict(p, tone_curve="sigmoid", teq=[0, 0, 0.8, 0.3, 0, -0.5, -0.5], teq_smooth=60)
    steps = C.build_steps(q, [], 4.0)
    an = cv2.resize(C.to_float(dark), (300, 200), interpolation=cv2.INTER_AREA)
    ctx = C.measure(steps, an, 600)
    whole = C.run_steps(C.to_float(dark), steps, dict(ctx, scale=1.0, full_width=600))
    strips = C.render_full(dark, steps, ctx, rows=90)
    assert float(np.abs(whole - strips).max()) < 1e-4
    assert whole.max() <= 1.0 and whole.min() >= 0.0


@check("masks: local adjustments where drawn, follow a crop, same in strips")
def _():
    img = (C.to_float(scene(800, 600, 9)) * 0.6 + 0.2).astype(np.float32)
    u16 = (img * 65535).astype(np.uint16)
    adj = {"name": "e", "on": True, "shapes": [{"type": "ellipse", "x": -200, "y": 0, "rx": 80, "ry": 80,
                                                 "angle": 0, "feather": 0.2}], "exposure": 1.0}
    grad = {"name": "g", "on": True, "shapes": [{"type": "gradient", "x1": 0, "y1": -300, "x2": 0, "y2": 0}],
            "saturation": -100}
    p = dict(C.default_params(), local=[adj, grad], spots_ref=[800, 600])
    steps = C.build_steps(p)
    ctx = C.measure(steps, cv2.resize(img, (400, 300)), 800)
    ctx.update(C.mask_context(p, 800, 600))
    out = C.render_full(u16, steps, ctx, rows=70)
    assert out[300, 200].mean() > img[300, 200].mean() + 0.1, "ellipse brightened its centre"
    assert abs(out[300, 600].mean() - C.to_float(u16)[300, 600].mean()) < 0.01, "outside untouched"
    top = out[20, 400]
    assert top.max() - top.min() < 0.02, "gradient took colour out at the top"
    whole = C.run_steps(C.to_float(u16), steps, dict(ctx, scale=1.0, full_width=800, origin=(0, 0)))
    assert float(np.abs(whole - out).max()) < 1e-4
    # cropped: the ellipse stays on the same part of the photo
    pc = dict(p, crop=[0.0, 0.25, 0.5, 0.75])
    work = C.prepare(u16, pc)
    ctx2 = C.measure(C.build_steps(pc), cv2.resize(C.to_float(work), (200, 150)), work.shape[1])
    ctx2.update(C.mask_context(pc, 800, 600))
    out2 = C.render_full(work, C.build_steps(pc), ctx2)
    assert out2.shape[:2] == (300, 400)
    assert abs(out2[150, 200].mean() - out[300, 200].mean()) < 0.01


@check("perspective: auto upright finds a tilted building, crop stays inside")
def _():
    import ir_retouch as R
    h, w = 1000, 1500
    img = np.full((h, w, 3), 0.6, np.float32)
    img[700:] = 0.35
    for x in range(150, 1400, 150):
        cv2.rectangle(img, (x, 150), (x + 30, 900), (0.1, 0.1, 0.1), -1)
    M = R._frame_matrix(w, h, 0, (7.0, 0, 28))
    tilted = cv2.warpPerspective(img, np.linalg.inv(M), (w, h), borderMode=cv2.BORDER_REPLICATE)
    a, pv, ph = R.auto_perspective(tilted, "vertical", 28)
    assert abs(pv - 7.0) < 1.0 and abs(a) < 0.5, (a, pv, ph)
    c = R.auto_crop(w, h, a, None, (pv, ph, 28))
    assert R.crop_inside(w, h, a, c, persp=(pv, ph, 28))
    out = R.apply_geometry(tilted, a, None, (pv, ph, 28))
    assert out.shape[0] > 0.7 * h
    return f"tilt {pv:+.1f} (true +7.0)"


@check("develop tab: tone, lens, perspective and masks controls (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil.app import MainWindow

    def wait(cond, secs=30):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False
    d = TMP / "devtab2"
    d.mkdir(exist_ok=True)
    f = d / "LAND_01.png"
    cv2.imwrite(str(f), cv2.cvtColor((C.to_float(scene(900, 600, 11)) * 65535).astype(np.uint16), cv2.COLOR_RGB2BGR))
    w = MainWindow()
    try:
        dv = w.develop
        dv.load(f)
        assert wait(lambda: not dv.loading and dv.base is not None)
        dv.tone_box.setCurrentText("Sigmoid (darktable-style)")
        dv._tone_changed()
        assert dv.params["tone_curve"] == "sigmoid"
        dv.add_adjustment("gradient")
        assert dv.canvas.tool is dv.mask_tool and dv.mask_tool.adding == "gradient"
        dv.shape_added({"type": "gradient", "x1": 450, "y1": 0, "x2": 450, "y2": 300})
        dv._adj_slider("exposure", -1.0, False)
        a = dv.params["local"][0]
        assert a["shapes"][0]["type"] == "gradient" and a["exposure"] == -1.0
        v = dv.shape_to_view(a["shapes"][0])
        assert abs(v["x1"] - 450) < 1 and abs(v["y2"] - 300) < 1, v
        dv.params["persp_v"] = 4.0
        dv._angle_changed(False)
        assert wait(lambda: dv.src.shape[:2] != (600, 900)), "perspective not applied"
        v2 = dv.shape_to_view(a["shapes"][0])            # the shape moves with the photo
        assert abs(v2["y2"] - v["y2"]) > 1
        dv.lens_chk.setChecked(True)                      # no lens data for a PNG: must not break
        assert wait(lambda: "lens" in dv.lens_lbl.text().lower() or "not" in dv.lens_lbl.text().lower(), 10)
        dv.show_mask_chk.setChecked(True)
        dv.request(True)
        assert wait(lambda: dv.hist.hist is not None)
        job = dv._save_job()
        out = d / "LAND_01_t.tif"
        dv._write(job, out, f)
        assert cv2.imread(str(out), cv2.IMREAD_UNCHANGED).shape[:2] == dv.src.shape[:2]
        dv.delete_adjustment()
        assert dv.params["local"] == []
    finally:
        w.develop.flush_settings()
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("tone: white point follows the photo's headroom (JPEG white stays white, RAW highlights fit)")
def _():
    import ir_tone as T
    for hr in (1.0, 4.0):
        p = dict(C.default_params(), tone_curve="sigmoid")
        st = [s for s in C.build_steps(p, [], hr) if s["op"] == "scene"][0]
        assert abs(st["white"] - hr) < 1e-6, st["white"]
        lin = np.array([[[hr, hr, hr], [hr * 0.75] * 3, [0.18] * 3]], np.float32)
        out = T.tone_curve(lin, "sigmoid", 1.0, st["white"], 100)
        assert out[0, 0, 0] > 0.985, f"headroom {hr}: brightest value shown at {out[0, 0, 0]:.3f}"
        assert out[0, 1, 0] < out[0, 0, 0] - 0.01, "highlights below white still distinct"
        assert abs(out[0, 2, 0] - 0.18) < 0.01
        soft = T.tone_curve(lin, "soft", 1.0, st["white"], 100)
        assert soft[0, 0, 0] > 0.985 and abs(soft[0, 2, 0] - 0.18) < 1e-4


@check("measure: runs only up to the last automatic step, same values")
def _():
    img = C.to_float(scene(400, 300, 12))
    p = dict(C.default_params(), mixer=C.SWAP_RB, auto_levels=True, sharpen=60, glow=30)
    steps = C.build_steps(p)
    a = C.measure(steps, img, 400)
    s = a["stats"]
    assert list(s) == [i for i, st in enumerate(steps) if st["op"] == "auto_levels"]
    full = dict(C.measure([*steps], img, 400))
    assert np.allclose(full["stats"][list(s)[0]][0], s[list(s)[0]][0])


@check("develop tab: looks keep or bring detail, reset crop, lens-corrected tools, mask preview (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil.app import MainWindow
    from unveil import develop_common as DC

    def wait(cond, secs=30):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False
    d = TMP / "devtab3"
    d.mkdir(exist_ok=True)
    f = d / "LOOKS_01.png"
    img = np.clip(C.to_float(scene(800, 500, 13)) * 0.5, 0, 1)
    cv2.imwrite(str(f), cv2.cvtColor((img * 65535).astype(np.uint16), cv2.COLOR_RGB2BGR))
    w = MainWindow()
    try:
        dv = w.develop
        dv.load(f)
        assert wait(lambda: not dv.loading and dv.base is not None)
        # 1. a built-in look keeps the photo's detail settings
        dv.params.update(nr_lum=40, clarity=25, lens_on=True)
        dv.apply_preset(C.BUILTIN_PRESETS[1]["name"])
        assert dv.params["nr_lum"] == 40 and dv.params["clarity"] == 25 and dv.params["lens_on"]
        # 2. a saved look brings its own (and leaves camera / lens settings alone)
        dv.params.update(tone_curve="sigmoid", clarity=60, nr_lum=10)
        look = {k: v for k, v in dv.params.items() if k not in DC.RETOUCH + DC.CAMERA}
        lp = dv._user_dir() / "TestLook.json"
        C.save_look(lp, "TestLook", look, [], about="test")
        dv._fill_presets()
        dv.params.update(tone_curve="clip", clarity=0, nr_lum=0, lens_on=False)
        dv.apply_preset("My look: TestLook")
        assert dv.params["tone_curve"] == "sigmoid" and dv.params["clarity"] == 60 and dv.params["nr_lum"] == 10
        assert dv.params["lens_on"] is False, "a look must not switch lens correction"
        assert "lens_on" not in json.loads(lp.read_text(encoding="utf-8")).get("params", {})
        # 3. reset crop clears the tilt
        dv.params.update(persp_v=5.0, persp_h=-3.0, angle=2.0)
        dv.reset_crop()
        assert dv.params["persp_v"] == 0 and dv.params["persp_h"] == 0 and dv.params["angle"] == 0
        # 4. the auto tools and the heal search use the lens-corrected photo
        assert dv._lc() is not None and dv._lc().shape == dv.base.shape
        shifted = np.roll(dv.base, 7, axis=1)
        dv.base_lc = shifted
        assert dv._lc() is shifted
        dv.base_lc = dv.base
        # 5. the mask preview is worked out on the finished colours, not the original
        dv.params.update(lens_on=False, tone_curve="clip", clarity=0, nr_lum=0, exposure=2.0)
        dv.add_adjustment(None)                             # range only: brightness 60..100 %
        dv.canvas.set_tool(None)
        dv.show_mask_chk.setChecked(True)
        assert wait(lambda: dv.src is not None)
        z, ox, oy, cw, ch = dv.canvas.view()
        r = {"params": dv._eff_params(copy.deepcopy(dv.params)), "steps": [], "clip": False, "zoom": z,
             "ox": ox, "oy": oy, "cw": cw, "ch": ch, "quick": False, "original": False, "src": dv.src,
             "ver": dv.src_ver, "split": False, "outclip": False, "visualize": False, "an": dv.analysis,
             "headroom": dv.headroom, "nlf": None, "maskctx": dv._mask_ctx(), "mask_show": dv._mask_shown(),
             "mask_index": 0}
        rgb, _, _ = dv._render(r)
        red = (rgb[..., 0].astype(int) - rgb[..., 1] > 60).mean()
        src_bright = (C.to_float(dv.src).mean(2) > 0.6).mean()
        assert red > src_bright + 0.2, f"preview red {red:.2f}, bright before the look {src_bright:.2f}"
    finally:
        w.develop.flush_settings()
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("speed: export bands match the whole photo exactly, fast filters stay close to exact")
def _():
    import ir_retouch as RT
    src = scene(1500, 1000, 21)
    p = dict(C.default_params(), nr_lum=40, nr_color=40, sharpen=50, clarity=30, texture=20, dehaze=25,
             tone_curve="sigmoid", teq=[0.5, 0.3, 0, 0, -0.3, -0.5, 0])
    p["local"] = [dict(shapes=[dict(kind="ellipse", cx=0, cy=0, rx=300, ry=200)], exposure=0.5, clarity=20, on=True)]
    steps = C.build_steps(p, [], 1.0)
    ctx = C.measure(steps, cv2.resize(C.to_float(src), (900, 600), interpolation=cv2.INTER_AREA), 1500,
                    C.mask_context(p, 1500, 1000))
    whole = C.run_steps(C.to_float(src), steps, dict(ctx, scale=1.0, full_width=1500, origin=(0, 0)))
    for rows, wk in ((130, 1), (97, 3), (1000, 2)):          # small bands, odd sizes, in parallel
        out = C.render_full(src, steps, ctx, rows=rows, workers=wk)
        assert np.abs(out - whole).max() == 0, f"bands of {rows} rows differ"
    y = RT.luma(C.to_float(src)).astype(np.float32)
    for r, eps in ((40, 0.008), (120, 1e-3)):                # hard-edged test picture: the worst case
        ex = RT.guided_filter(y, y, r, eps, exact=True)
        fa = RT.guided_filter(y, y, r, eps)
        d = np.abs(ex - fa)
        assert RT.guided_step(r) > 1 and d.mean() < 0.003 and d.max() < 0.07, f"r {r}: {d.mean():.4f} {d.max():.3f}"
    # spots: only their windows are worked on, same result as working on the whole photo in floating point
    f = C.to_float(src)
    spots = [dict(x=-200, y=-100, r=25, kind="heal", sx=-120, sy=-100), dict(x=740, y=490, r=30, kind="clone",
             sx=600, sy=400), dict(x=0, y=0, r=20, kind="dust")]
    a = RT.apply_spots(f, spots, (1500, 1000), [(100.0, 100.0, 8.0, 0.1)])
    assert a is not f and np.abs(a - f).max() > 0.01 and np.array_equal(f, C.to_float(src))
    b = RT.apply_spots((f * 65535 + 0.5).astype(np.uint16), spots, (1500, 1000), [(100.0, 100.0, 8.0, 0.1)])
    assert b.dtype == np.uint16 and np.abs(C.to_float(b) - a).mean() < 1e-4


@check("develop tab: spots and crop reuse the lens-corrected photo and noise model, newest change only (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil.app import MainWindow
    from unveil import develop_tab as DTB

    def wait(cond, secs=30):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False
    d = TMP / "devtab4"
    d.mkdir(exist_ok=True)
    f = d / "PREP_01.png"
    cv2.imwrite(str(f), cv2.cvtColor(scene(900, 600, 17), cv2.COLOR_RGB2BGR))
    w = MainWindow()
    calls = {"noise": 0, "prepare": 0}
    real_noise, real_prepare = DTB.LN.noise_model, DTB.C.prepare

    def noise(*a, **k):
        calls["noise"] += 1
        return real_noise(*a, **k)

    def prepare(*a, **k):
        calls["prepare"] += 1
        return real_prepare(*a, **k)
    try:
        dv = w.develop
        dv.load(f)
        assert wait(lambda: not dv.loading and dv.base is not None)
        DTB.LN.noise_model, DTB.C.prepare = noise, prepare
        lc = dv.base_lc
        ver = dv.src_ver
        dv.params["spots"] = [dict(x=10, y=10, r=12, kind="heal", sx=60, sy=10)]
        dv.params["spots_ref"] = [900, 600]
        dv._reprep()
        assert wait(lambda: dv.src_ver > ver)
        assert calls["noise"] == 0 and dv.base_lc is lc, "a spot must not redo the lens stage or the noise model"
        # several quick changes: only the newest is worked out to the end
        ver = dv.src_ver
        calls["prepare"] = 0
        for a in (0.5, 1.0, 1.5, 2.0, 2.5):
            dv.params["angle"] = a
            dv._reprep()
        assert wait(lambda: dv.src_ver > ver and not dv._prep_busy)
        assert calls["prepare"] <= 2, f"{calls['prepare']} prepares for 5 quick changes"
        assert dv.src.shape[:2] != (600, 900) or dv.params["angle"] == 2.5
        # a camera setting does redo it
        ver = dv.src_ver
        dv.params["auto_dust"] = not dv.params.get("auto_dust")
        dv._reprep()
        assert wait(lambda: dv.src_ver > ver)
        assert calls["noise"] == 1
    finally:
        DTB.LN.noise_model, DTB.C.prepare = real_noise, real_prepare
        w.develop.flush_settings()
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("aerochrome by white balance: foliage to crimson, sky to cyan, clouds white, works without sky")
def _():
    import copy as _copy
    rng = np.random.default_rng(5)
    lin = np.zeros((300, 400, 3), np.float32)
    lin[:120] = np.array([0.55, 0.32, 0.27]) * 0.6           # 590nm sky: visible red (peach)
    lin[120:] = np.array([0.20, 0.36, 0.53]) * 0.9           # foliage: infrared-bright (light cyan)
    lin[20:60, 40:160] = 0.85                                # a white cloud
    lin *= rng.uniform(0.85, 1.15, (300, 400, 1)).astype(np.float32)
    img = C.to_gamma(np.clip(lin, 0, 1))
    pr = next(p for p in C.BUILTIN_PRESETS if p["name"].startswith("Aerochrome by white balance, crimson"))
    p = C.merge_params(_copy.deepcopy(pr["params"]))
    steps = C.build_steps(p, _copy.deepcopy(pr["steps"]))
    ctx = C.measure(steps, img, 400)
    out = C.run_steps(img, steps, dict(ctx, scale=1.0, full_width=400, origin=(0, 0)))
    fol, sky, cloud = out[150:, :].reshape(-1, 3).mean(0), out[80:115, 250:].reshape(-1, 3).mean(0), \
        out[30:50, 60:140].reshape(-1, 3).mean(0)
    assert fol[0] > fol[1] + 0.25 and fol[0] > fol[2] + 0.1, f"foliage {fol}"
    assert sky[2] > sky[0] + 0.1 and sky[1] > sky[0] + 0.05, f"sky {sky}"
    assert cloud.min() > 0.75 and cloud.max() - cloud.min() < 0.08, f"cloud {cloud}"
    st = list(ctx["stats"].values())[0]
    assert st["foliage_found"] > 0.9 and st["sky_found"] > 0.9
    # foliage only: the filter's usual sky colour stands in, colours stay sensible
    ctx2 = C.measure(steps, img[150:], 400)
    out2 = C.run_steps(img[150:], steps, dict(ctx2, scale=1.0, full_width=400, origin=(0, 0)))
    st2 = list(ctx2["stats"].values())[0]
    f2 = out2.reshape(-1, 3).mean(0)
    assert st2["sky_found"] < 0.1 and f2[0] > f2[1] + 0.2 and np.abs(np.asarray(st2["M"])).max() < 12
    # export in bands matches the whole photo
    u = (img * 65535 + 0.5).astype(np.uint16)
    full = C.render_full(u, steps, ctx, rows=70, workers=2)
    whole = C.run_steps(C.to_float(u), steps, dict(ctx, scale=1.0, full_width=400, origin=(0, 0)))
    assert np.abs(full - whole).max() == 0


@check("night sky: stars matched across turned frames, stack removes a satellite trail and noise")
def _():
    import ir_astro as AS
    ref = AS.synthetic_sky(900, 600, seed=4)
    rs = AS.find_stars(ref)
    assert len(rs) > 60
    mov = AS.synthetic_sky(900, 600, seed=4, shift=(37, -21), turn=2.0)
    M, n = AS.match_stars(rs, AS.find_stars(mov))
    assert M is not None and n > 40, n
    # the sky point under reference pixel p shows at mov pixel q; M must take q back to p
    a = np.radians(2.0)
    p = np.array([500.0, 260.0])
    W, H = 900 * 1.6, 600 * 1.6
    sky = p - [450, 300] + [W / 2, H / 2]
    q = np.array([np.cos(a) * (sky[0] - W / 2 - 37) + np.sin(a) * (sky[1] - H / 2 + 21) + 450,
                  -np.sin(a) * (sky[0] - W / 2 - 37) + np.cos(a) * (sky[1] - H / 2 + 21) + 300])
    back = M[:, :2] @ q + M[:, 2]
    assert np.abs(back - p).max() < 0.5, (back, p)
    frames = {f"f{i}": AS.synthetic_sky(900, 600, seed=4, shift=(i * 3.0, -i * 2.0), turn=i * 0.2, trail=(i == 3))
              for i in range(7)}
    clean = dict(frames)
    clean["f3"] = AS.synthetic_sky(900, 600, seed=4, shift=(9.0, -6.0), turn=0.6)
    out, notes = AS.stack(list(frames), lambda k: C.to_gamma(frames[k]))
    ref_out, _ = AS.stack(list(clean), lambda k: C.to_gamma(clean[k]))
    assert notes[0].startswith("Stacked 7 of 7"), notes[0]
    assert np.abs(C.to_linear(out) - C.to_linear(ref_out)).max() < 0.012, "trail not rejected"
    hp = lambda x: float(np.std(x[480:580, 40:240, 1] - cv2.GaussianBlur(x[480:580, 40:240, 1], (0, 0), 3)))
    one, st = frames["f0"], C.to_linear(out)
    assert hp(one) / hp(st) > 2.0, f"noise only {hp(one) / hp(st):.2f}x lower"
    return f"turn fit within 0.5 px, noise {hp(one) / hp(st):.1f}x lower"


@check("night sky looks: gradient removed, palettes coloured right, bands match the whole photo")
def _():
    import copy as _copy
    import ir_astro as AS
    img = C.to_gamma(AS.synthetic_sky(1200, 800, seed=9, noise=0.002))

    def run(name, rows=None):
        pr = next(p for p in C.BUILTIN_PRESETS if p["name"].startswith(name))
        p = C.merge_params(_copy.deepcopy(pr["params"]))
        steps = C.build_steps(p, _copy.deepcopy(pr["steps"]))
        sm = cv2.resize(img, (900, 600), interpolation=cv2.INTER_AREA)
        ctx = C.measure(steps, sm, 1200, C.mask_context(p, 1200, 800))
        u = (img * 65535 + 0.5).astype(np.uint16)
        whole = C.run_steps(C.to_float(u), steps, dict(ctx, scale=1.0, full_width=1200, origin=(0, 0)))
        if rows:
            assert np.abs(C.render_full(u, steps, ctx, rows=rows, workers=2) - whole).max() == 0, name
        return whole
    nat = run("Night sky - natural colour, smaller", rows=150)
    L = nat.mean(2)
    corners = [float(np.median(c)) for c in (L[10:90, 10:90], L[10:90, -90:-10], L[-90:-10, 10:90], L[-90:-10, -90:-10])]
    assert max(corners) - min(corners) < 0.04, corners
    before = C.to_gamma(AS.synthetic_sky(1200, 800, seed=9, noise=0.002, nebula=False)).mean(2)
    assert float(before[10:90, 10:90].mean() - before[-90:-10, 10:90].mean()) > 0.02    # there was a gradient
    bg = nat[10:90, 10:90].reshape(-1, 3).mean(0)
    assert bg.max() - bg.min() < 0.03, f"sky not neutral {bg}"
    hoo = run("Nebula - HOO", rows=200)
    cy, cx = 400 + int(0.05 * 1280), 600 + int(0.1 * 1920)
    core = hoo[cy - 5:cy + 5, cx - 5:cx + 5].reshape(-1, 3).mean(0)
    ring = hoo[cy - 5:cy + 5, cx + 170:cx + 180].reshape(-1, 3).mean(0)
    assert core[2] > core[0] * 0.8 and ring[0] > ring[2] * 1.5, (core, ring)
    fx = run("Nebula - Foraxx", rows=200)
    assert fx[cy - 5:cy + 5, cx + 170:cx + 180].reshape(-1, 3).mean(0)[1] > ring[1], "Foraxx should add gold"
    ha = run("Nebula - H-alpha")
    assert np.abs(ha[..., 0] - ha[..., 1]).max() < 1e-3
    return f"sky corners within {max(corners) - min(corners):.3f}"


@check("combine tab: stack night-sky frames and save (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    import ir_astro as AS
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil.app import MainWindow
    d = TMP / "stack"
    d.mkdir(exist_ok=True)
    files = []
    for i in range(4):
        f = d / f"SKY_{i}.png"
        fr = AS.synthetic_sky(600, 400, seed=6, shift=(i * 4.0, i * 2.5), turn=i * 0.3, trail=(i == 1))
        cv2.imwrite(str(f), cv2.cvtColor((C.to_gamma(fr) * 65535 + 0.5).astype(np.uint16), cv2.COLOR_RGB2BGR))
        files.append(str(f))
    out = d / "stacked.tif"
    w = MainWindow()
    real = QtWidgets.QFileDialog.getSaveFileName
    try:
        cb = w.combine
        cb.stack_list.clear()
        for f in files:
            cb.stack_list.addItem(f)
        QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(out), ""))
        cb.run_stack()
        t = time.time()
        while cb.busy and time.time() - t < 60:
            app.processEvents()
            time.sleep(0.02)
        assert out.is_file(), cb.stack_notes.text()
        assert "Stacked 4 of 4" in cb.stack_notes.text(), cb.stack_notes.text()
        img = cv2.imread(str(out), cv2.IMREAD_UNCHANGED)
        assert img.dtype == np.uint16 and img.shape[:2] == (400, 600)
    finally:
        QtWidgets.QFileDialog.getSaveFileName = real
        w.combine.stack_list.clear()
        w.combine._remember()
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("NDVI: plants score high, soil low, water below zero; colour scales; bands match")
def _():
    import copy as _copy
    import ir_ndvi as NV
    lin = np.zeros((300, 400, 3), np.float32)
    lin[:100] = (0.15, 0.20, 0.38)                # sky
    lin[100:220, :200] = (0.55, 0.30, 0.06)       # healthy leaves (blue + IR filter: red pixels = NIR)
    lin[100:220, 200:300] = (0.35, 0.25, 0.12)    # stressed plants
    lin[100:220, 300:] = (0.24, 0.20, 0.17)       # soil
    lin[220:] = (0.04, 0.06, 0.09)                # water
    img = C.to_gamma(lin)
    v = NV.ndvi(img)
    leaves, stressed, soil, water = (float(np.median(v[sl])) for sl in (np.s_[100:220, :200], np.s_[100:220, 200:300],
                                                                        np.s_[100:220, 300:], np.s_[220:]))
    assert leaves > 0.6 and leaves > stressed > soil > 0 > water, (leaves, stressed, soil, water)
    # red + IR filter: blue pixels = NIR, red pixels = red + NIR
    lin2 = np.zeros((50, 50, 3), np.float32)
    lin2[..., 2], lin2[..., 0] = 0.5, 0.56        # NIR 0.5, red 0.06
    assert NV.ndvi(C.to_gamma(lin2), "red").mean() > 0.7
    pr = next(p for p in C.BUILTIN_PRESETS if p["name"].startswith("NDVI plant health - brown"))
    steps = C.build_steps(C.merge_params(_copy.deepcopy(pr["params"])), _copy.deepcopy(pr["steps"]))
    ctx = C.measure(steps, img, 400)
    out = C.run_steps(img, steps, dict(ctx, scale=1.0, full_width=400, origin=(0, 0)))
    g = out[100:220, :200].reshape(-1, 3).mean(0)
    s_ = out[100:220, 300:].reshape(-1, 3).mean(0)
    assert g[1] > g[0] and g[1] > g[2], f"healthy leaves should be green {g}"
    assert s_[0] > s_[2], f"soil should be brown {s_}"
    u = (img * 65535 + 0.5).astype(np.uint16)
    assert np.abs(C.render_full(u, steps, ctx, rows=70, workers=2) -
                  C.run_steps(C.to_float(u), steps, dict(ctx, scale=1.0, full_width=400, origin=(0, 0)))).max() == 0
    leg = NV.legend("fastie", -0.2, 0.9)
    assert leg.shape == (60, 600, 3)
    return f"leaves {leaves:+.2f}, stressed {stressed:+.2f}, soil {soil:+.2f}, water {water:+.2f}"


@check("film looks: LomoChrome colour shifts, skin and greys kept, grain and halation match in bands")
def _():
    import copy as _copy

    def look(name, img, rows=None):
        pr = next(p for p in C.BUILTIN_PRESETS if p["name"].startswith(name))
        steps = C.build_steps(C.merge_params(_copy.deepcopy(pr["params"])), _copy.deepcopy(pr["steps"]))
        w = img.shape[1]
        ctx = C.measure(steps, img, w)
        whole = C.run_steps(img, steps, dict(ctx, scale=1.0, full_width=w, origin=(0, 0)))
        if rows:
            u = (img * 65535 + 0.5).astype(np.uint16)
            full = C.render_full(u, steps, ctx, rows=rows, workers=2)
            ref = C.run_steps(C.to_float(u), steps, dict(ctx, scale=1.0, full_width=w, origin=(0, 0)))
            assert np.abs(full - ref).max() == 0, name + ": bands differ"
        return whole
    cols = {"green": (0.2, 0.6, 0.15), "blue": (0.15, 0.25, 0.8), "yellow": (0.9, 0.85, 0.15),
            "red": (0.8, 0.1, 0.1), "skin": (0.85, 0.65, 0.52), "grey": (0.5, 0.5, 0.5)}
    chart = np.zeros((60, 60 * len(cols), 3), np.float32)
    for i, c in enumerate(cols.values()):
        chart[:, i * 60:(i + 1) * 60] = c
    out = look("Film - LomoChrome Purple (ISO 100", chart)
    got = {k: out[20:40, i * 60 + 20:i * 60 + 40].reshape(-1, 3).mean(0) for i, k in enumerate(cols)}
    g, b, y, r, sk, gr = (got[k] for k in ("green", "blue", "yellow", "red", "skin", "grey"))
    assert g[0] > g[1] and g[2] > g[1], f"green should turn purple {g}"
    assert b[1] > b[0] and b[1] > b[2] * 0.9, f"blue should turn green {b}"
    assert y[0] > y[1] and y[2] > y[1], f"yellow should turn pink {y}"
    assert r[0] > 2 * r[1] and r[0] > 2 * r[2], f"red should stay red {r}"
    hue = lambda c: float(cv2.cvtColor(np.clip(c, 0, 1).reshape(1, 1, 3).astype(np.float32), cv2.COLOR_RGB2HSV)[0, 0, 0])
    assert abs(((hue(sk) - hue(np.array(cols["skin"])) + 180) % 360) - 180) < 12, "skin should stay natural"
    assert gr.max() - gr.min() < 0.04, f"grey should stay grey {gr}"
    tq = look("Film - LomoChrome Turquoise", chart)
    rt = tq[20:40, 3 * 60 + 20:3 * 60 + 40].reshape(-1, 3).mean(0)
    bt = tq[20:40, 60 + 20:60 + 40].reshape(-1, 3).mean(0)
    assert rt[2] > rt[0] and bt[0] > bt[2], f"Turquoise: red to blue {rt}, blue to gold {bt}"
    # grain and halation: the same in bands as on the whole photo, and fixed to the photo
    pic = C.to_float(scene(500, 340, 8))
    pic[100:110, 200:210] = 1.0                       # a bright light for the halation
    look("Film - CineStill 800T", pic, rows=60)
    look("Film - Kodak Tri-X", pic, rows=45)
    import ir_film as FM
    a = FM.op_grain(pic, {"full_width": 500, "scale": 1.0, "origin": (0, 0)})
    b2 = FM.op_grain(pic[50:150, 100:300], {"full_width": 500, "scale": 1.0, "origin": (100, 50)})
    assert np.abs(a[50:150, 100:300] - b2).max() < 1e-5, "grain must stay put in a crop"
    return f"green {np.round(g, 2)}, blue {np.round(b, 2)}"


@check("brush masks: painted where drawn, erase works, follow a crop, same in strips")
def _():
    img = (C.to_float(scene(800, 600, 19)) * 0.6 + 0.2).astype(np.float32)
    u16 = (img * 65535).astype(np.uint16)
    strokes = [{"pts": [[-300, 0], [-100, 0], [100, 0]], "r": 40, "feather": 0.4, "strength": 1.0},
               {"pts": [[-100, 0]], "r": 30, "feather": 0.1, "strength": 1.0, "erase": True}]
    adj = {"name": "b", "on": True, "shapes": [{"type": "brush", "strokes": strokes}], "exposure": 1.0}
    p = dict(C.default_params(), local=[adj], spots_ref=[800, 600])
    steps = C.build_steps(p)
    ctx = C.measure(steps, cv2.resize(img, (400, 300)), 800)
    ctx.update(C.mask_context(p, 800, 600))
    out = C.render_full(u16, steps, ctx, rows=70)
    src = C.to_float(u16)
    assert out[300, 150].mean() > src[300, 150].mean() + 0.1, "painted stroke brightened"
    assert abs(out[300, 300].mean() - src[300, 300].mean()) < 0.01, "erased part untouched"
    assert abs(out[100, 400].mean() - src[100, 400].mean()) < 0.01, "outside untouched"
    whole = C.run_steps(src, steps, dict(ctx, scale=1.0, full_width=800, origin=(0, 0)))
    assert float(np.abs(whole - out).max()) < 1e-4
    pc = dict(p, crop=[0.0, 0.25, 0.5, 0.75])
    work = C.prepare(u16, pc)
    ctx2 = C.measure(C.build_steps(pc), cv2.resize(C.to_float(work), (200, 150)), work.shape[1])
    ctx2.update(C.mask_context(pc, 800, 600))
    out2 = C.render_full(work, C.build_steps(pc), ctx2)
    assert abs(out2[150, 150].mean() - out[300, 150].mean()) < 0.01, "brush follows the crop"


@check("develop tab: brush tool paints, erases, undoes, keeps strokes per photo (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil.app import MainWindow

    def wait(cond, secs=30):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False
    d = TMP / "devbrush"
    d.mkdir(exist_ok=True)
    f = d / "BRUSH_01.png"
    cv2.imwrite(str(f), cv2.cvtColor(scene(900, 600, 23), cv2.COLOR_RGB2BGR))
    w = MainWindow()
    try:
        dv = w.develop
        dv.load(f)
        assert wait(lambda: not dv.loading and dv.base is not None)
        dv.add_adjustment("brush")
        assert dv.canvas.tool is dv.brush_tool and dv.paint_btn.isChecked()
        assert dv.brush_radius_view() > 1
        dv.brush_stroke_done([(100, 300), (250, 300), (400, 310)], False)
        dv.brush_stroke_done([(250, 300)], True)
        sh = dv._brush_shape()
        assert sh and len(sh["strokes"]) == 2 and sh["strokes"][1]["erase"]
        assert abs(sh["strokes"][0]["pts"][0][0] - (100 - 450)) < 2, sh["strokes"][0]["pts"][0]
        dv.brush_undo()
        assert len(dv._brush_shape()["strokes"]) == 1
        dv._adj_slider("exposure", 1.0, False)
        dv.show_mask_chk.setChecked(True)
        assert wait(lambda: dv.src is not None)
        dv.toggle_brush_tool(False)
        assert dv.canvas.tool is None and not dv.paint_btn.isChecked()
        dv.brush_clear()
        assert dv._brush_shape() is None
    finally:
        w.develop.flush_settings()
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("HDR merge and panorama: shadows and highlights kept, overlapping photos stitched")
def _():
    from unveil import combine as CB
    base = C.to_linear(C.to_float(scene(600, 400, 5)))
    ramp = np.exp(np.linspace(np.log(0.03), np.log(6), 600, dtype=np.float32))[None, :, None]
    rad = base * ramp
    frames = []
    for ev, sh in ((-2, (3, -2)), (0, (0, 0)), (2, (-4, 3))):
        f = cv2.warpAffine(np.clip(rad * 2.0 ** ev, 0, 1), np.float32([[1, 0, sh[0]], [0, 1, sh[1]]]), (600, 400),
                           borderMode=cv2.BORDER_REFLECT)
        frames.append(C.to_gamma(f))
    out, notes = CB.hdr_merge([frames[2], frames[0], frames[1]])          # any order
    clipped = lambda x: float((x.max(2) > 0.99).mean())
    assert clipped(out) < 0.3 * clipped(frames[1]), (clipped(out), clipped(frames[1]))
    g = lambda x: float(np.std(x[60:340, 20:130].mean(2) - cv2.GaussianBlur(x[60:340, 20:130].mean(2), (0, 0), 3)))
    assert g(out) > g(frames[0]) * 1.5, "shadow detail from the bright frame"
    assert sum("lined up (match" in n for n in notes) == 2, notes
    big = C.to_float(scene(1500, 500, 12))
    pano, pn = CB.pano_stitch([big[:, 0:700], big[:, 400:1100], big[:, 800:1500]], "scans")
    assert pano.shape[1] > 1300 and pano.shape[0] > 430, pano.shape
    return f"clipped {clipped(frames[1]) * 100:.0f}% -> {clipped(out) * 100:.1f}%, panorama {pano.shape[1]}x{pano.shape[0]}"


@check("panels: nothing cut off or squeezed in the Library, Clean and Combine (needs Qt)")
def _():
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 is not installed in this Python")
    from unveil.app import MainWindow
    from unveil.widgets import apply_dark_theme
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    old = app.styleSheet()
    apply_dark_theme(app)
    w = MainWindow()
    try:
        w.resize(1100, 700)
        w.show()
        n = 0
        for tab in (w.library, w.clean, w.combine):
            w.tabs.setCurrentWidget(tab)
            end = time.time() + 0.4
            while time.time() < end:
                app.processEvents()
                time.sleep(0.01)
            for area in tab.findChildren(QtWidgets.QScrollArea, "panel"):
                inner = area.widget()
                assert inner.minimumSizeHint().width() <= area.viewport().width(), "a panel is cut off at its right edge"
                for b in inner.findChildren(QtWidgets.QPushButton):
                    if b.isVisible():
                        n += 1
                        assert b.height() >= b.minimumSizeHint().height() - 1, f"'{b.text()}' is squeezed"
        assert n > 10
    finally:
        w.develop.flush_settings()
        w.server.close()
        w.close()
        w.deleteLater()
        app.setStyleSheet(old)
        app.processEvents()
    return f"{n} buttons"


@check("develop tab: undo / redo, trying looks, before / after and saved size (needs Qt)")
def _():
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        raise _Skip("PySide6 is not installed in this Python")
    from unveil import core
    from unveil.develop_tab import DevelopTab
    from unveil import develop_store as DS
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    photos = []
    for i in range(2):
        f = TMP / "undo" / f"photo{i}.tif"
        f.parent.mkdir(exist_ok=True)
        C.save_result(f, cv2.cvtColor(scene(900, 600, seed=30 + i), cv2.COLOR_BGR2RGB).astype(np.float32) / 255)
        photos.append(f)

    class Main:
        settings_tab = None

        def status_text(self):
            return ""

        def app_settings(self):
            return core.load_settings()
    dv = DevelopTab(Main())

    def wait(cond, secs=30):
        end = time.time() + secs
        while time.time() < end and not cond():
            app.processEvents()
            time.sleep(0.005)
        return cond()

    def key(k, mods=QtCore.Qt.NoModifier):
        dv.keyPressEvent(QtGui.QKeyEvent(QtCore.QEvent.KeyPress, k, mods))
    ctrl, shift = QtCore.Qt.ControlModifier, QtCore.Qt.ShiftModifier
    try:
        dv.resize(1400, 900)
        dv.show()
        dv.load(photos[0], fresh=True)
        assert wait(lambda: not dv.loading and dv.base is not None), "photo did not load"
        assert not dv.undo_btn.isEnabled()
        start = dv._snapshot()
        # each finished change is one step: a slider, a spot, a look
        dv.params["contrast"] = 25.0
        dv.request(True)
        dv._commit_edit()
        dv.add_spot(100, 100)
        look = next(p["name"] for p in C.BUILTIN_PRESETS if p["name"].startswith("Red/blue"))
        dv.apply_preset(look)
        dv._commit_edit()
        end = dv._snapshot()
        assert dv.preset_box.currentText() == look and len(dv.params["spots"]) == 1
        key(QtCore.Qt.Key_Z, ctrl)
        assert dv.preset_box.currentText() != look and dv.params["contrast"] == 25.0 and len(dv.params["spots"]) == 1
        key(QtCore.Qt.Key_Z, ctrl)
        assert dv.params["spots"] == [] and dv.params["contrast"] == 25.0
        key(QtCore.Qt.Key_Z, ctrl)
        assert DS.same(dv._snapshot(), start) and dv.sliders["contrast"].value() == 0
        assert not dv.undo_btn.isEnabled() and dv.redo_btn.isEnabled()
        for _i in range(3):
            key(QtCore.Qt.Key_Z, ctrl | shift)
        assert DS.same(dv._snapshot(), end), "redo did not bring the edit back"
        # the look under the mouse is only shown: nothing of the edit changes, and it isn't saved
        other = next(k["name"] for k in dv.looks.looks if k["name"] != look and "NDVI" not in k["name"])
        dv.show_tool("look")
        dv._look_hovered(other)
        dv._try_look()
        assert dv._trying and dv.canvas.badge and dv.req["params"]["contrast"] != dv.params["contrast"] or \
            dv.req["steps"] != dv.action_steps or dv.req["params"] != dv._eff_params(dv.params)
        dv._commit_edit()
        assert DS.same(dv._snapshot(), end)
        dv._look_hovered("")
        assert dv._trying is None and not dv.canvas.badge
        # thumbnails of the looks come, and differ from each other
        assert wait(lambda: len(dv.looks.thumbs) > 5), "no look thumbnails"
        # before / after: both halves arrive, the same size, and Before is the photo without the look
        dv.split_chk.setChecked(True)
        assert wait(lambda: dv.canvas.before is not None), "no Before picture"
        d = dv.canvas.divider
        key(QtCore.Qt.Key_Right, shift)
        assert dv.canvas.divider > d
        dv.split_chk.setChecked(False)
        assert wait(lambda: dv.canvas.before is None), "Before stayed on the photo"
        # the tools: crop opens the box, another tool ends it
        key(QtCore.Qt.Key_C)
        assert dv.crop_mode and dv.stack.currentWidget() is dv.page_areas["crop"]
        key(QtCore.Qt.Key_S)
        assert not dv.crop_mode and dv.canvas.tool is dv.spot_tool
        key(QtCore.Qt.Key_E)
        assert dv.canvas.tool is None and dv.tool == "adjust"
        # one group's Reset leaves the others alone
        dv.params["saturation"] = 30.0
        dv._reset_keys(("contrast",))
        assert dv.params["contrast"] == 0 and dv.params["saturation"] == 30.0
        # another photo starts with nothing to undo
        dv.load(photos[1])
        assert wait(lambda: not dv.loading and Path(dv.src_info["path"]) == photos[1])
        assert not dv.undo_btn.isEnabled()
        # asked for while one is loading, it still opens, and what was done to it can still be undone
        dv.load(photos[1], fresh=True)
        dv.load(photos[0])
        assert wait(lambda: not dv.loading and Path(dv.src_info["path"]) == photos[0] and dv._film_wanted is None)
        assert dv.undo_btn.isEnabled()
        # a smaller copy
        out = TMP / "undo" / "small.jpg"
        ask = QtWidgets.QFileDialog.getSaveFileName
        QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(out), ""))
        try:
            dv.fmt_box.setCurrentIndex(next(i for i in range(dv.fmt_box.count())
                                            if "JPEG" in dv.fmt_box.itemText(i).upper()))
            from unveil import batch as BT
            BT.SIZES["test"] = 300
            dv.export_size_box.addItem("test")
            dv.export_size_box.setCurrentText("test")
            dv.save_dialog()
            assert wait(lambda: out.is_file()), "nothing saved"
        finally:
            QtWidgets.QFileDialog.getSaveFileName = ask
            BT.SIZES.pop("test", None)
        assert wait(lambda: not dv._saving)
        assert max(cv2.imread(str(out)).shape[:2]) == 300
    finally:
        for f in photos:
            DS.forget(f)
        dv.close()


@check("develop tab: video start/end kept with its settings, Apply to more photos, smooth dragging (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import develop_store as DS
    from unveil.app import MainWindow

    def wait(cond, secs=30):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False
    d = TMP / "devtrim"
    d.mkdir(exist_ok=True)
    src = d / "DSC_0960.AVI"
    vw = cv2.VideoWriter(str(src), cv2.VideoWriter_fourcc(*"MJPG"), 24, (320, 240))
    for i in range(48):
        vw.write(np.full((240, 320, 3), 4 * i, np.uint8))
    vw.release()
    ph = d / "IMG_0100.png"
    cv2.imwrite(str(ph), cv2.cvtColor(scene(600, 400, 3), cv2.COLOR_RGB2BGR))
    w = MainWindow()
    try:
        dv = w.develop
        dv.load(src)
        assert wait(lambda: not dv.loading and dv.is_video())
        dv.vid_slider.setValue(12)
        dv._set_trim(0)
        dv.vid_slider.setValue(30)
        dv._set_trim(1)
        assert dv.trim() == [12, 30] and "saves" in dv.trim_lbl.text(), dv.trim()
        dv.flush_settings()
        assert (DS.get(src) or {}).get("trim") == [12, 30], DS.get(src)
        dv.load(ph)
        assert wait(lambda: not dv.loading and not dv.is_video())
        assert dv.trim() is None
        dv._trims.clear()
        dv.load(src)
        assert wait(lambda: not dv.loading and dv.is_video())
        assert dv.trim() == [12, 30], "the cut wasn't remembered"
        dv._set_trim(None)
        assert dv.trim() is None
        # Apply to more photos: nothing selected -> the Library opens on the photo's folder
        dv.load(ph)
        assert wait(lambda: not dv.loading and dv.src is not None)
        w.library.grid.clearSelection()
        dv.batch_more()
        assert w.library.folder == d
        # dragging stays smooth: slow quick previews get coarser, quick ones finer again
        dv._quick_q = 2
        dv._adapt_quick(0.2)
        dv._adapt_quick(0.2)
        assert dv._quick_q == 4, dv._quick_q
        dv._adapt_quick(0.08)
        assert dv._quick_q == 4, "flapped back too soon"
        dv._adapt_quick(0.01)
        dv._adapt_quick(0.01)
        assert dv._quick_q == 2, dv._quick_q
    finally:
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("combine tab: HDR and panorama sections save a photo (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil.app import MainWindow
    d = TMP / "multi"
    d.mkdir(exist_ok=True)
    big = scene(1200, 400, 31)
    pano_files, hdr_files = [], []
    for i, (a, b) in enumerate(((0, 560), (320, 880), (640, 1200))):
        f = d / f"PANO_{i}.png"
        cv2.imwrite(str(f), cv2.cvtColor(big[:, a:b], cv2.COLOR_RGB2BGR))
        pano_files.append(str(f))
    for i, g in enumerate((0.35, 1.0, 2.4)):
        f = d / f"HDR_{i}.png"
        cv2.imwrite(str(f), cv2.cvtColor(np.clip(big[:, :560].astype(np.float32) * g, 0, 255).astype(np.uint8),
                                         cv2.COLOR_RGB2BGR))
        hdr_files.append(str(f))
    w = MainWindow()
    real = QtWidgets.QFileDialog.getSaveFileName
    try:
        cb = w.combine
        for key, files in (("hdr", hdr_files), ("pano", pano_files)):
            out = d / f"{key}_out.tif"
            cb.multi[key]["list"].clear()
            for f in files:
                cb.multi[key]["list"].addItem(f)
            if key == "pano":
                cb.multi[key]["mode"].setCurrentText("Flat scan / mosaic (camera moved)")
            QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, o=out, **k: (str(o), ""))
            cb.run_multi(key)
            t = time.time()
            while cb.busy and time.time() - t < 60:
                app.processEvents()
                time.sleep(0.02)
            assert out.is_file(), cb.multi[key]["notes"].text()
    finally:
        QtWidgets.QFileDialog.getSaveFileName = real
        for m in w.combine.multi.values():
            m["list"].clear()
        w.combine._remember()
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("combine tab: night burst section merges and saves; settings remembered (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil.app import MainWindow
    from unveil import combine as CBm
    import ir_hotpixel_fix as Hm
    d = TMP / "burst_tab"
    d.mkdir(exist_ok=True)
    files = []
    for i in range(3):
        f = d / f"DSC_90{i}.NEF"
        f.write_bytes(b"not really a raw file")
        files.append(str(f))
    out = d / "burst_out.tif"
    seen = {}

    def fake_run(paths, mp=None, size=1.0, noise="Normal", raw_wb="as-shot", sharpen=True, motion=True,
                 progress=None, stop=None):
        seen.update(paths=list(paths), size=size, noise=noise, motion=motion, sharpen=sharpen)
        if progress:
            progress(0.5)
        return (scene(300, 200, 3).astype(np.uint16) * 257), ["Merged 3 of 3 shots"]

    def fake_scenes(paths, *a, **k):
        img, notes = fake_run(paths, *a, **k)
        return [(img, notes, list(paths)[:2]), (img, ["other scene"], list(paths)[2:])]
    w = MainWindow()
    real_save, real_run, real_raw = QtWidgets.QFileDialog.getSaveFileName, CBm.burst_run, Hm.is_raw
    real_scenes = CBm.burst_scenes
    try:
        cb = w.combine
        CBm.burst_run = fake_run
        CBm.burst_scenes = fake_scenes
        cb.burst_split.setChecked(True)
        Hm.is_raw = lambda p: True
        QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(out), ""))
        cb.burst_list.clear()
        for f in files:
            cb.burst_list.addItem(f)
        cb.burst_size.setCurrentText("2 x larger (most detail, big files)")
        cb.burst_noise.setCurrentText("High quality (slower)")
        cb.run_burst()
        t = time.time()
        while cb.busy and time.time() - t < 30:
            app.processEvents()
            time.sleep(0.02)
        assert out.is_file(), cb.burst_notes.text()
        assert (d / "burst_out_scene2.tif").is_file() and "2 scenes found" in cb.burst_notes.text()
        assert seen["size"] == 2.0 and seen["noise"] == "High quality (slower)" and len(seen["paths"]) == 3, seen
        st = core.load_state().get("combine", {})
        assert st.get("burst_size", "").startswith("2 x") and len(st.get("burst", [])) == 3, st
    finally:
        QtWidgets.QFileDialog.getSaveFileName = real_save
        CBm.burst_run, Hm.is_raw, CBm.burst_scenes = real_run, real_raw, real_scenes
        w.combine.burst_list.clear()
        w.combine._remember()
        w.server.close()
        w.deleteLater()
        app.processEvents()
    return "saved; size and noise choices passed on"


@check("night sky: dark and flat frames remove warm pixels, amp glow and vignetting")
def _():
    import ir_astro as AS
    h, w = 400, 600
    rng = np.random.default_rng(3)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    vig = (1 - 0.45 * (((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2) / 2)[..., None]
    pattern = np.zeros((h, w, 3), np.float32)
    pattern.reshape(-1, 3)[rng.integers(0, h * w, 200)] = 0.2
    pattern += (0.02 * np.exp(-((xx - w) ** 2 + (yy - h) ** 2) / (2 * 100 ** 2)))[..., None]
    fr = {}
    for i in range(5):
        sky = AS.synthetic_sky(w, h, seed=7, shift=(i * 2.0, -i * 1.5), noise=0.004, gradient=False)
        fr[f"L{i}"] = np.clip(sky * vig + pattern + 0.003 + rng.normal(0, .002, sky.shape).astype(np.float32), 0, 1)
        fr[f"D{i}"] = np.clip(pattern + 0.003 + rng.normal(0, .002, (h, w, 3)).astype(np.float32), 0, 1)
        fr[f"F{i}"] = np.clip(0.6 * vig + rng.normal(0, .004, (h, w, 3)).astype(np.float32), 0, 1)
    load = lambda k: C.to_gamma(fr[k])
    L = [f"L{i}" for i in range(5)]
    truth = AS.synthetic_sky(w, h, seed=7, noise=0.0, gradient=False)
    plain = C.to_linear(AS.stack(L, load)[0])
    out, notes = AS.stack(L, load, darks=[f"D{i}" for i in range(5)], flats=[f"F{i}" for i in range(5)])
    cal = C.to_linear(out)
    corner = lambda x: float(np.median(x[15:80, 15:80, 1]) / np.median(truth[15:80, 15:80, 1]))
    assert corner(plain) < 0.85 and abs(corner(cal) - 1) < 0.05, (corner(plain), corner(cal))
    glow = float(np.median(cal[-60:-15, -60:-15, 0] - truth[-60:-15, -60:-15, 0]))
    assert abs(glow) < 0.002, glow
    assert "dark frames subtracted" in notes[0] and "flats" in notes[0], notes[0]
    return f"corners {corner(plain):.2f} -> {corner(cal):.2f} of true brightness"


@check("library: similar photos grouped, sharpest picked, different scenes kept apart")
def _():
    from unveil import library as LB
    imgs = {}
    for k in range(4):
        b = scene(600, 400, 50 + k)
        imgs[f"s{k}_a"] = b
        M = np.float32([[1, 0, 5], [0, 1, -3]])
        imgs[f"s{k}_b"] = cv2.GaussianBlur(cv2.warpAffine(b, M, (600, 400), borderMode=cv2.BORDER_REFLECT), (0, 0), 2)
        imgs[f"s{k}_c"] = np.clip(b.astype(np.int16) + 15, 0, 255).astype(np.uint8)
    for k in range(12):
        imgs[f"u{k}"] = scene(600, 400, 80 + k)
    t = time.time()
    gs = LB.similar_groups(list(imgs), lambda p: imgs[p])
    secs = time.time() - t
    got = sorted(sorted(d["path"] for d in g) for g in gs)
    want = [[f"s{k}_a", f"s{k}_b", f"s{k}_c"] for k in range(4)]
    assert got == want, got
    for g in gs:
        assert not g[0]["path"].endswith("_b") and g[-1]["path"].endswith("_b"), [(d["path"], d["sharp"]) for d in g]
        assert sum(d["best"] for d in g) == 1
    strict = LB.similar_groups(list(imgs), lambda p: imgs[p], "Identical or near-identical")
    assert all(len(g) <= 3 for g in strict)
    return f"{len(gs)} sets in {len(imgs)} photos, {secs:.2f} s"


@check("library tab: find similar photos and reject all but the sharpest (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import library as LB
    from unveil.app import MainWindow
    d = TMP / "similar"
    d.mkdir(exist_ok=True)
    b = scene(600, 400, 61)
    shots = {"DSC_1001.jpg": b, "DSC_1002.jpg": cv2.GaussianBlur(b, (0, 0), 2.2),
             "DSC_1003.jpg": np.clip(b.astype(np.int16) + 12, 0, 255).astype(np.uint8),
             "DSC_1004.jpg": scene(600, 400, 62)}
    for n, im in shots.items():
        cv2.imwrite(str(d / n), cv2.cvtColor(im, cv2.COLOR_RGB2BGR))
    w = MainWindow()
    real = QtWidgets.QMessageBox.question
    try:
        lib = w.library
        lib.open_folder(d)
        t = time.time()
        while len(getattr(lib, "entries", [])) < 4 and time.time() - t < 30:
            app.processEvents()
            time.sleep(0.02)
        lib.find_similar()
        t = time.time()
        while (lib.sim_busy or not lib.sim) and time.time() - t < 60:
            app.processEvents()
            time.sleep(0.02)
        assert len(lib.sim_groups) == 1 and len(lib.sim_groups[0]) == 3, lib.sim_lbl.text()
        assert lib.show_box.currentText().startswith("Similar") and len(lib.view) == 3
        QtWidgets.QMessageBox.question = staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Yes)
        lib.grid.clearSelection()
        lib.reject_similar()
        rated = {n: LB.read_sidecar(d / n)[0] for n in shots}
        assert sum(1 for v in rated.values() if v == -1) == 2 and rated["DSC_1002.jpg"] == -1, rated
        assert rated["DSC_1004.jpg"] != -1, rated
        assert all((d / n).is_file() for n in shots)
    finally:
        QtWidgets.QMessageBox.question = real
        w.library.show_box.setCurrentIndex(0)
        w.server.close()
        w.deleteLater()
        app.processEvents()
    return f"kept {[n for n, v in rated.items() if v != -1]}"


@check("library tab: folder tree shows the new folders after a card import (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil.app import MainWindow
    root = TMP / "lib_refresh"
    card = TMP / "lib_refresh_card" / "DCIM" / "105NCD90"
    for f in (root / "Unprocessed" / "100NCD90", card):
        f.mkdir(parents=True, exist_ok=True)
    for i in range(3):
        cv2.imwrite(str(card / f"DSC_{900 + i}.jpg"), cv2.cvtColor(scene(300, 200, 70 + i), cv2.COLOR_RGB2BGR))
    w = MainWindow()
    real = QtWidgets.QMessageBox.question
    try:
        lib = w.library
        lib.set_root(str(root))
        lib.open_folder(root / "Unprocessed" / "100NCD90")
        t = time.time()
        while time.time() - t < 2:                     # let the folder model read the tree first
            app.processEvents()
            time.sleep(0.02)
        QtWidgets.QMessageBox.question = staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Yes)
        lib._import_opts = (str(root / "Unprocessed"), None, False)
        from unveil import library as LB
        todo, dup = LB.plan_import([str(card)], str(root / "Unprocessed"))
        lib._import_planned(todo, dup)
        new = root / "Unprocessed" / "105NCD90"
        t = time.time()
        while (lib.importing or lib.folder != new) and time.time() - t < 30:
            app.processEvents()
            time.sleep(0.02)
        assert lib.folder == new, f"opened {lib.folder}"
        assert lib.tree.item_for(str(new)) is not None and Path(lib.tree.current_path()) == new, \
            "new folder not selected in the tree"
        assert lib.tree.is_expanded(str(root / "Unprocessed")), "parent folder not opened"
        t = time.time()
        while len(getattr(lib, "entries", [])) < 3 and time.time() - t < 30:
            app.processEvents()
            time.sleep(0.02)
        assert len(lib.entries) == 3, len(lib.entries)
        # a folder made behind the tree's back shows up after refresh_folders, open folders stay open
        extra = root / "Unprocessed" / "106NCD90"
        extra.mkdir()
        lib.refresh_folders()
        assert lib.tree.item_for(str(extra)) is not None and lib.folder == new
        assert lib.tree.is_expanded(str(root / "Unprocessed"))
    finally:
        QtWidgets.QMessageBox.question = real
        w.server.close()
        w.deleteLater()
        app.processEvents()
    return "105NCD90 shown and opened after import"


@check("library tab: the library can hold several folders (e.g. two cameras) (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import core
    from unveil.app import MainWindow
    a = TMP / "multi" / "ND90" / "Unprocessed" / "100NCD90"
    b = TMP / "multi" / "CR6MII" / "100CANON"
    for f in (a, b):
        f.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(b / "IMG_0001.jpg"), cv2.cvtColor(scene(300, 200, 1), cv2.COLOR_RGB2BGR))
    w = MainWindow()
    try:
        lib = w.library
        lib.set_roots([str(TMP / "multi" / "ND90")])
        lib.add_root(str(TMP / "multi" / "CR6MII"))
        assert len(lib.roots()) == 2 and lib.tree.topLevelItemCount() == 2, lib.roots()
        lib.add_root(str(b))                                      # already inside the library: no new entry
        assert len(lib.roots()) == 2
        assert core.load_state()["library_roots"] == lib.roots()
        assert lib.tree.reveal(str(b)) and Path(lib.tree.current_path()) == b
        lib.open_folder(b)
        t = time.time()
        while len(getattr(lib, "entries", [])) < 1 and time.time() - t < 20:
            app.processEvents()
            time.sleep(0.02)
        assert len(lib.entries) == 1
        assert lib._inside_root(str(a)) and not lib._inside_root(str(TMP))
        # restored the same way on the next start
        w2_roots = core.load_state()["library_roots"]
        lib.set_roots([])
        lib.set_roots(w2_roots)
        assert lib.tree.topLevelItemCount() == 2
        lib.remove_root(str(TMP / "multi" / "CR6MII"))
        assert lib.roots() == [str(TMP / "multi" / "ND90")] and lib.folder is None and b.is_dir()
        # a folder that holds library folders replaces them
        lib.add_root(str(TMP / "multi"))
        assert lib.roots() == [str(TMP / "multi")], lib.roots()
    finally:
        w.server.close()
        w.deleteLater()
        app.processEvents()
    return "two folders shown, kept between starts, one removed (nothing deleted)"


@check("library tab: right-click sets the filter tag of every selected photo (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import library as LB
    from unveil.app import MainWindow
    d = TMP / "tagmenu"
    d.mkdir(exist_ok=True)
    names = [f"DSC_{1100 + i}.jpg" for i in range(4)]
    for i, n in enumerate(names):
        cv2.imwrite(str(d / n), cv2.cvtColor(scene(300, 200, 80 + i), cv2.COLOR_RGB2BGR))
    w = MainWindow()
    try:
        lib = w.library
        w.resize(1400, 900)
        w.show()
        lib.open_folder(d)
        t = time.time()
        while len(getattr(lib, "entries", [])) < 4 and time.time() - t < 30:
            app.processEvents()
            time.sleep(0.02)
        items = [lib.grid.item(i) for i in range(lib.grid.count())]
        by_name = {Path(lib._entry(it)["path"]).name: it for it in items}
        lib.grid.clearSelection()
        for n in names[:3]:
            by_name[n].setSelected(True)
        pos = lib.grid.visualItemRect(by_name[names[1]]).center()
        lib._grid_menu(pos)
        acts = {a.text(): a for a in lib._menu.actions()}
        assert acts and next(iter(acts)).startswith("Filter for 3 photos"), list(acts)
        acts[LB.FILTERS["720"][0]].trigger()
        lib._menu.close()
        got = {n: LB.tags().get(d / n) for n in names}
        assert all(got[n] == "720" for n in names[:3]) and got[names[3]] != "720", got
        # mixed selection is shown as such; right-click on a photo outside the selection picks just it
        by_name[names[3]].setSelected(True)
        lib._grid_menu(pos)
        assert any("mixed" in a.text() for a in lib._menu.actions())
        lib._menu.close()
        lib.grid.clearSelection()
        by_name[names[0]].setSelected(True)
        lib._grid_menu(lib.grid.visualItemRect(by_name[names[2]]).center())
        assert [Path(e["path"]).name for e in lib._selected()] == [names[2]]
        acts = {a.text(): a for a in lib._menu.actions()}
        assert acts[LB.FILTERS["720"][0]].isChecked()
        acts[LB.FILTERS[""][0]].trigger()
        lib._menu.close()
        assert not LB.tags().get(d / names[2]) and LB.tags().get(d / names[0]) == "720"
    finally:
        w.server.close()
        w.deleteLater()
        app.processEvents()
    return "3 photos tagged 720nm in one go; mixed selection flagged; untag works"


@check("paste edit: chosen parts only, own edits kept, undo, spots of another size")
def _():
    from unveil import develop_store as DS, edit_copy as EC, library as LB
    d = TMP / "pasteparts"
    d.mkdir(exist_ok=True)
    files = [d / f"DSC_{1500 + i}.jpg" for i in range(4)]
    for f in files:
        f.write_bytes(b"x")
    # every setting belongs to exactly one part
    keys = [k for p in EC.NAMES for k in EC.keys_of(p)]
    assert sorted(keys + ["spots_ref"]) == sorted(C.default_params()), set(C.default_params()) ^ set(keys)
    top = [k for p in EC.PARTS for k in p[4]]
    assert sorted(top + ["params", "trim"]) == sorted(EC.fresh(files[0])), top
    ell = {"type": "ellipse", "x": 0, "y": 0, "rx": 50, "ry": 50, "angle": 0, "feather": 0.3}
    src = EC.fresh(files[0])
    src.update(look="A look", steps=[{"op": "x"}], raw_wb="Hoya R72 infrared")
    src["params"].update(hue=40, exposure=1.0, crop=[0.1, 0.1, 0.9, 0.9], sharpen=30, vignette=-20, foliage_hue=15,
                         spots=[{"x": 5, "y": 5, "r": 9}], spots_ref=[600, 400])
    own = EC.fresh(files[1])
    own["params"].update(exposure=-0.5, sharpen=80, angle=2.0, local=[{"name": "m", "shapes": [ell]}],
                         spots_ref=[3000, 2000])
    own["trim"] = [1, 5]
    got, left = EC.merge(own, src, ["look", "raw_wb"])
    p = got["params"]
    assert not left and (got["look"], got["raw_wb"], got["steps"]) == ("A look", "Hoya R72 infrared", [{"op": "x"}])
    assert (p["hue"], p["vignette"], p["foliage_hue"]) == (40, -20, 15) and got["trim"] == [1, 5]
    assert (p["exposure"], p["sharpen"], p["angle"], p["crop"], p["spots"]) == (-0.5, 80, 2.0, None, [])
    assert own["params"]["hue"] == 0 and own["look"] == EC.NO_LOOK, "the originals aren't touched"
    # spots placed for a 600 px photo don't go beside masks placed for a 3000 px one
    got, left = EC.merge(own, src, ["spots", "crop"])
    assert left == ["spots"] and got["params"]["spots"] == [] and got["params"]["spots_ref"] == [3000, 2000]
    assert got["params"]["crop"] == [0.1, 0.1, 0.9, 0.9]
    got, left = EC.merge(own, src, ["spots", "masks"])
    assert not left and got["params"]["spots_ref"] == [600, 400] and got["params"]["local"] == []
    got, left = EC.merge(EC.fresh(files[2]), src, ["spots"])
    assert not left and got["params"]["spots_ref"] == [600, 400] and len(got["params"]["spots"]) == 1
    # a painted skin area is placed in the same way; picked skin goes without it
    st = {"pts": [[1, 2]], "r": 9, "feather": 0.5, "strength": 1.0, "erase": False}
    face = EC.fresh(files[0])
    face["params"].update(skin=[[0.1, 0.2, 0.3]], skin_area=[st], spots_ref=[600, 400])
    got, left = EC.merge(own, face, ["skin", "skin_area"])
    assert left == ["skin_area"] and got["params"]["skin"] and not got["params"]["skin_area"]
    got, left = EC.merge(own, face, ["skin_area", "spots", "masks"])
    assert not left and got["params"]["skin_area"] == [st] and got["params"]["spots_ref"] == [600, 400]
    got, left = EC.merge(face, src, ["spots"])
    assert not left and got["params"]["skin_area"] == [st] and len(got["params"]["spots"]) == 1
    assert EC.merge(face, dict(src, params=dict(src["params"], spots_ref=[3000, 2000])), ["spots"])[1] == ["spots"]
    assert EC.used(src, "look") and EC.used(src, "crop") and not EC.used(src, "masks") and not EC.used(src, "tone")
    # onto photos: one with an edit, one tagged, one without anything; the edit's own photo is left out
    DS.put(files[0], src)
    DS.put(files[1], own)
    before = DS.get(files[1])
    LB.tags().set([files[2]], "590")
    entries = [{"path": f, "twin": None, "outputs": [], "tag": LB.tags().get(f)} for f in files]
    todo = EC.targets(entries, files[0])
    assert [t[0] for t in todo] == files[1:]
    res = EC.paste(todo, src, ["look"])
    assert len(res["done"]) == 3 and not res["failed"] and not res["same"]
    assert DS.get(files[1])["params"]["sharpen"] == 80 and DS.get(files[1])["look"] == "A look"
    assert DS.get(files[2])["raw_wb"] == LB.wb_for(files[2], "590") and DS.get(files[3])["raw_wb"] == "As shot (camera)"
    assert DS.get(files[2])["params"]["gamut"] == "soft"
    again = EC.paste(EC.targets(entries, files[0]), src, ["look"])
    assert again["same"] == 3 and not again["done"]
    # taking it back: a photo edited since then stays; the others are exactly as before
    later = dict(DS.get(files[3]), look="changed later")
    DS.put(files[3], later)
    back, kept = EC.take_back(res["done"])
    assert kept == [str(files[3])] and DS.get(files[3])["look"] == "changed later"
    assert DS.get(files[1]) == before and not DS.exists(files[2])
    LB.tags().set([files[2]], "")
    # one that can't be written doesn't stop the others
    real = DS.put

    def put(path, s):
        if Path(path) == files[1]:
            raise OSError("disk full")
        real(path, s)
    DS.put = put
    try:
        res = EC.paste(EC.targets(entries, files[0]), src, ["look"])
    finally:
        DS.put = real
    assert [f for f, _e in res["failed"]] == [str(files[1])] and str(files[2]) in res["done"]
    for f in files:
        DS.forget(f)


@check("Library: copy an edit, paste it onto several photos, Undo paste; the open photo follows (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import core, develop_store as DS, library_tab as LT, develop_panels as DP, edit_copy as EC
    from unveil.app import MainWindow

    def wait(cond, secs=30):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return
            time.sleep(0.01)
        raise AssertionError("timed out")
    d = TMP / "pasteui"
    d.mkdir(exist_ok=True)
    files = [d / f"DSC_{1600 + i}.png" for i in range(4)]
    for i, f in enumerate(files):
        cv2.imwrite(str(f), cv2.cvtColor(scene(300, 200, 90 + i), cv2.COLOR_RGB2BGR))
    w = MainWindow()
    real = DP.PasteDialog.exec
    asked = []

    def answer(dlg):
        asked.append((dlg.windowTitle(), dlg.parts()))
        for k, b in dlg.boxes.items():
            b.setChecked(k in want)
        dlg.accept()
        return QtWidgets.QDialog.Accepted
    DP.PasteDialog.exec = answer
    try:
        core.save_state({"paste_parts": None})
        lib, dv = w.library, w.develop
        w.show()
        lib.open_folder(d)
        wait(lambda: len(getattr(lib, "entries", [])) == 4)

        def select(*names):
            lib.grid.clearSelection()
            for i in range(lib.grid.count()):
                it = lib.grid.item(i)
                if Path(lib._entry(it)["path"]) in names:
                    it.setSelected(True)
        # nothing copied, or nothing to copy: said, not asked
        dv._clip_settings = None
        select(files[1])
        lib.paste_edit()
        lib.copy_edit()
        assert not asked and dv._clip_settings is None
        # an edit made in Develop, copied in the Library
        dv.load(files[0])
        wait(lambda: not dv.loading and dv.src is not None)
        dv._slider_moved("hue", 50, False)
        dv._slider_moved("sharpen", 40, False)
        dv._commit_edit()
        select(files[0])
        lib.copy_edit()
        assert dv._clip_name == files[0].name and dv.paste_btn.isEnabled() and dv.part_btn.isEnabled()
        # the photo open in Develop is one of those that get it
        dv.load(files[1])
        wait(lambda: not dv.loading and str(dv.src_info["path"]) == str(files[1]))
        dv._reset_look_params() if dv.params["hue"] else None
        dv._slider_moved("hue", 0, False)
        dv._slider_moved("sharpen", 7, False)
        dv._commit_edit()
        want = ["look"]
        select(*files)
        lib.paste_edit()
        wait(lambda: not lib.pasting)
        # parts this edit doesn't use aren't ticked: pasting them would only clear the others' own
        assert asked[0][1] == ["look", "raw_wb", "raw", "detail"] and len(asked) == 1, asked
        assert set(EC.FIRST) - set(asked[0][1]) <= set(core.load_state()["paste_parts"]), "but stay the usual choice"
        assert dv.params["hue"] == 50 and dv.params["sharpen"] == 7 and dv.sliders["hue"].value() == 50
        for f in files[1:]:
            assert DS.get(f)["params"]["hue"] == 50, f
        assert DS.get(files[2])["params"]["sharpen"] == 0
        marked = lambda: {Path(e["path"]) for e in lib.entries if e["dev"]}
        assert marked() == set(files) and not lib.unpaste_btn.isHidden()
        assert "3 photos" in lib.batch_lbl.text(), lib.batch_lbl.text()
        dv.undo()                                                # in Develop it is one step
        assert (dv.params["hue"], dv.params["sharpen"]) == (0, 7), (dv.params["hue"], dv.params["sharpen"])
        dv.redo()
        assert dv.params["hue"] == 50, "redo"
        dv.flush_settings()
        # Undo paste: everything as before, also on screen
        lib.undo_paste()
        assert dv.params["hue"] == 0 and dv.params["sharpen"] == 7, (dv.params["hue"], lib.batch_lbl.text())
        assert DS.get(files[1])["params"]["hue"] == 0 and not DS.exists(files[2]) and not DS.exists(files[3]), \
            [bool(DS.exists(f)) for f in files]
        assert lib.unpaste_btn.isHidden() and marked() == set(files[:2]), marked()
        # pasted while a photo is opening: it still ends up with the new edit
        want = ["look", "detail"]
        dv.load(files[2])
        select(files[2])
        lib.paste_edit()
        assert asked[-1][1] == ["look"], ("the ticks are remembered", asked)
        wait(lambda: not lib.pasting and not dv.loading and not dv._late_settings
             and str(dv.src_info["path"]) == str(files[2]) and dv.params["hue"] == 50)
        dv.flush_settings()
        assert dv.params["sharpen"] == 40 and DS.get(files[2])["params"]["hue"] == 50, dv.params["sharpen"]
        # part of an edit in Develop, and from Develop onto the Library's selection
        dv.load(files[3])
        wait(lambda: not dv.loading and str(dv.src_info["path"]) == str(files[3]))
        dv._slider_moved("hue", 5, False)
        dv._slider_moved("sharpen", 0, False)
        want = ["detail"]
        dv.paste_part()
        assert dv.params["sharpen"] == 40 and dv.params["hue"] == 5
        select(files[1], files[3])
        dv.paste_more()
        wait(lambda: not lib.pasting)
        got = DS.get(files[1])["params"]
        assert got["sharpen"] == 40 and got["hue"] == 0 and dv._clip_name == files[3].name
        # the menu
        lib._grid_menu(lib.grid.visualItemRect(lib.grid.item(0)).center())
        assert any(a.text().startswith("Paste edit") and a.isEnabled() for a in lib._menu.actions())
        lib._menu.close()
    finally:
        DP.PasteDialog.exec = real
        core.save_state({"paste_parts": None})
        for f in files:
            DS.forget(f)
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("edit history: steps named, stored small, read back; damaged and too long files")
def _():
    from unveil import develop_store as DS, edit_copy as EC, edit_history as EH
    f = TMP / "history" / "DSC_1700.jpg"
    f.parent.mkdir(exist_ok=True)
    f.write_bytes(b"x")
    sl = {"contrast": ("Contrast", "{:+.0f}"), "exposure": ("Exposure", "{:+.2f} EV"), "hot_size": ("Size", "{:.0f}%")}

    def change(s, **k):
        s = json.loads(json.dumps(s))
        top = {x: k.pop(x) for x in list(k) if x in s}
        s["params"].update(k)
        return dict(s, **top)
    a = EC.fresh(f)
    assert EH.describe(a, change(a, contrast=25.0), sl) == "Contrast +25"
    assert EH.describe(a, change(a, contrast=25.0, exposure=0.5), sl) == "Exposure +0.50 EV, Contrast +25"
    assert EH.describe(a, change(a, hot_size=30), sl) == "Hotspot size 30%"
    assert EH.describe(a, change(a, look="Pink", contrast=9.0, hue=4), sl) == "Look: Pink"
    assert EH.describe(a, change(a, look="", action_label="Faux", steps=[{"op": "x"}]), sl) == "Photoshop action: Faux"
    assert EH.describe(a, change(a, raw_wb="Hoya R72 infrared"), sl) == "RAW white balance: Hoya R72 infrared"
    one = change(a, spots=[{"x": 5, "y": 5, "r": 9}], spots_ref=[600, 400])
    assert EH.describe(a, one, sl) == "Spot removed" and EH.describe(one, a, sl) == "Spot taken back"
    assert EH.describe(a, change(a, hue=1, contrast=2, vignette=3, grain=4), sl) == "4 settings"
    assert EH.describe(a, a, sl) == "Changed"
    # there and back
    steps = [EH.Step(a, "Photo opened", "2026-01-01 10:00")]
    for i in range(1, 100):
        steps.append(EH.Step(change(steps[-1], contrast=float(i)), f"Contrast {i:+d}", "2026-01-01 10:01"))
    steps[50] = EH.Step(change(steps[50], look="Pink"), "Look: Pink", "x")
    EH.write(f, [{"name": "BW", "when": "x", "settings": one}], steps, 60)
    size = EH._file(f).stat().st_size
    assert size < 40_000, size
    h = EH.read(f)
    assert h["at"] == 60 and len(h["steps"]) == 100 and h["versions"][0]["settings"] == one
    assert all(DS.same(x, y) and (x.what, x.when) == (y.what, y.when) for x, y in zip(h["steps"], steps))
    # settings a later Unveil adds don't make it another edit
    old = change(a)
    del old["params"]["grain"]
    assert EH.same_edit(old, a) and not EH.same_edit(change(a, grain=5), old) and not EH.same_edit(None, a)
    # too much: the oldest steps go, never the one the photo is at or what follows
    was, EH.MAX_BYTES = EH.MAX_BYTES, 8000
    try:
        EH.write(f, [], steps, 60)
        h = EH.read(f)
        assert 40 <= len(h["steps"]) < 100 and DS.same(h["steps"][h["at"]], steps[60]) and DS.same(h["steps"][-1], steps[-1])
    finally:
        EH.MAX_BYTES = was
    # a damaged file is put aside, not written over
    EH._file(f).write_text("{broken", encoding="utf-8")
    assert EH.read(f) == EH.EMPTY and EH._file(f).with_suffix(".bad").exists()
    EH.write(f, [], steps[:2], 1)
    EH.write(f, [], steps[:1], 0)
    assert not EH._file(f).exists() and EH.read(f)["steps"] == []
    vs = [{"name": "Version 1"}, {"name": "Sunset"}]
    assert (EH.free_name(vs), EH.free_name(vs, " sunset "), EH.free_name(vs, "BW")) == ("Version 2", "sunset (2)", "BW")


@check("develop tab: History - versions and steps, still there after closing Unveil (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import core, develop_store as DS, develop_tab as DT, edit_copy as EC, edit_history as EH

    class Main:
        settings_tab = None

        def status_text(self):
            return ""

        def app_settings(self):
            return core.load_settings()
    d = TMP / "historyui"
    d.mkdir(exist_ok=True)
    files = [d / f"DSC_{1800 + i}.png" for i in range(2)]
    for i, f in enumerate(files):
        cv2.imwrite(str(f), cv2.cvtColor(scene(300, 200, 95 + i), cv2.COLOR_RGB2BGR))

    def wait(cond, what="", secs=30):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return
            time.sleep(0.01)
        raise AssertionError("timed out " + what)

    def opened(dv, f):
        dv.load(f)
        wait(lambda: not dv.loading and dv.src is not None and str(dv.src_info["path"]) == str(f), f.name)

    def rows(w):
        return [w.item(i).text() for i in range(w.count())]
    ask, text = QtWidgets.QMessageBox.question, QtWidgets.QInputDialog.getText
    answer = [QtWidgets.QMessageBox.Yes]
    names = []
    QtWidgets.QMessageBox.question = staticmethod(lambda *a, **k: answer[0])
    QtWidgets.QInputDialog.getText = staticmethod(lambda *a, **k: (names.pop(0) or k.get("text", ""), True))
    tabs = []
    try:
        dv = DT.DevelopTab(Main())
        tabs.append(dv)
        dv.show()
        dv.show_tool("history")
        dv.save_version()                                       # no photo: nothing happens
        opened(dv, files[0])
        assert rows(dv.history_list) == ["Photo opened"] and not dv.clear_steps_btn.isEnabled()
        dv._slider_moved("contrast", 20, False)
        dv._commit_edit()
        names.append("")
        dv.save_version()
        assert rows(dv.version_list) == ["Version 1"] and dv.version_btns[0].isEnabled()
        dv._slider_moved("contrast", 40, False)
        dv._slider_moved("hue", 10, False)
        dv._commit_edit()
        names.append("Second")
        dv.save_version()
        dv.reset_all()
        dv._commit_edit()
        got = rows(dv.history_list)
        assert got[0] == "Reset photo" and got[-1] == "Photo opened" and "Contrast" in got[2] and len(got) == 4, got
        # a version is one step, and gives back exactly what was saved
        dv.version_list.setCurrentRow(0)
        dv.use_version()
        assert dv.params["contrast"] == 20 and dv.params["hue"] == 0 and dv.sliders["contrast"].value() == 20
        assert rows(dv.history_list)[0] == "Version: Version 1"
        dv.undo()
        assert dv.params["contrast"] == 0 and dv.history_list.currentRow() == 1
        # any step, back and forward again
        dv.go_to_step(2)
        assert dv.params["contrast"] == 40 and dv.params["hue"] == 10 and len(rows(dv.history_list)) == 5
        dv.go_to_step(4)
        assert dv.params["contrast"] == 20 and dv.params["hue"] == 0
        dv.go_to_step(1)
        assert dv.params["contrast"] == 20 and dv.history_list.currentItem().text().startswith("Contrast")
        names.append("Soft")
        dv.version_list.setCurrentRow(0)
        dv.rename_version()
        names.append("second")                                  # taken
        dv.rename_version()
        assert rows(dv.version_list) == ["second (2)", "Second"]
        # another photo has its own; then as after closing and starting again
        opened(dv, files[1])
        assert rows(dv.history_list) == ["Photo opened"] and rows(dv.version_list) == []
        opened(dv, files[0])
        assert len(rows(dv.history_list)) == 5 and dv.history_list.currentRow() == 3 and dv.redo_btn.isEnabled()
        dv._slider_moved("hue", 0, False)                    # clicked, not moved: no step
        dv.close()
        dv = DT.DevelopTab(Main())
        tabs.append(dv)
        dv.show()
        opened(dv, files[0])
        dv.show_tool("history")
        assert len(rows(dv.history_list)) == 5 and rows(dv.version_list) == ["second (2)", "Second"]
        dv.redo()
        assert dv.params["contrast"] == 40
        dv.undo()
        dv.undo()
        assert dv.params["contrast"] == 0 and not dv.undo_btn.isEnabled(), \
            (dv.params["contrast"], rows(dv.history_list), dv.history_list.currentRow())
        dv.redo()
        # a change drops what was undone; one made just before another photo is opened is kept
        dv._slider_moved("saturation", 33, False)
        opened(dv, files[1])
        h = EH.read(files[0])
        assert len(h["steps"]) == 3 and h["at"] == 2 and h["steps"][2]["params"]["saturation"] == 33, \
            (h["at"], [x.what for x in h["steps"]])
        # given another edit in the Library while closed: one more step, the old one can be had back
        s = EC.fresh(files[0])
        s["params"]["hue"] = 77
        DS.put(files[0], s)
        opened(dv, files[0])
        assert rows(dv.history_list)[0] == "Changed in the Library" and dv.params["hue"] == 77
        dv.undo()
        assert dv.params["saturation"] == 33 and dv.params["hue"] == 0
        # update, delete, clear; saying No changes nothing
        answer[0] = QtWidgets.QMessageBox.No
        dv.version_list.setCurrentRow(0)
        dv.update_version()
        dv.delete_version()
        dv.clear_steps()
        assert len(dv._versions) == 2 and dv._versions[0]["settings"]["params"]["saturation"] == 0 and dv._redo
        answer[0] = QtWidgets.QMessageBox.Yes
        dv.update_version()
        assert dv._versions[0]["settings"]["params"]["saturation"] == 33
        dv.clear_steps()
        assert rows(dv.history_list) == ["Edit so far"] and dv.params["saturation"] == 33 and not dv.undo_btn.isEnabled()
        dv.delete_version()
        dv.delete_version()
        assert rows(dv.version_list) == [] and not dv.version_btns[0].isEnabled() and not EH._file(files[0]).exists()
    finally:
        QtWidgets.QMessageBox.question, QtWidgets.QInputDialog.getText = ask, text
        for dv in tabs:
            dv.close()
            dv.deleteLater()
        for f in files:
            DS.forget(f)
            EH.write(f, [], [], 0)
        app.processEvents()


@check("start-up: splash shows first, steps through loading, then closes on the window (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    import subprocess
    # importing the splash module must not load the heavy parts (so it can appear before them)
    code = ("import sys; sys.path.insert(0, r'%s'); import unveil.boot; "
            "print(sorted(m for m in ('numpy', 'cv2', 'ir_color', 'ir_hotpixel_fix', 'unveil.core') "
            "if m in sys.modules))") % HERE.parent
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and out.stdout.strip() == "[]", out.stdout + out.stderr
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import boot
    from unveil import core
    from unveil.app import MainWindow
    assert boot.version() == core.VERSION
    sp = boot.Splash()
    sp.show()
    seen, values = [], []

    def step(key, text=None):
        seen.append(key)
        sp.step(key, text)
        values.append(sp.bar.value())
    for k in ("numpy", "engine", "color", "tools", "settings"):
        step(k)
    w = MainWindow(progress=step)
    try:
        step("window")
        assert "Opening the window" in sp.what.text()
        sp.finish(w)
        app.processEvents()
        keys = [k for k, _, _ in boot.STEPS]
        assert seen == keys, f"steps out of order or missing: {seen}"
        assert values == sorted(values) and values[0] == 0 and values[-1] < 1000, values
        assert sp.closed
        summary = sp.summary()
    finally:
        w.server.close()
        w.deleteLater()
        app.processEvents()
    return f"{len(seen)} steps; {summary[-40:]}"


def _ml_store(folder, warm_prob=0.3, n_sess=4, per=40, seed=1):
    """A map-training store filled with made-up photos: random specks plus 30 recurring warm photosites."""
    import os
    import ir_maplearn as ML
    rng = np.random.default_rng(seed)
    W_, H_ = 400, 200
    npx = W_ * H_
    warm = rng.choice(npx, 30, replace=False)
    st = ML.Store(folder / "store")
    t0 = 1.79e9
    for s in range(n_sess):
        for i in range(per):
            p = folder / f"s{s}_{i}.NEF"
            p.write_bytes(b"x" * (i + 1 + 100 * s))
            os.utime(p, (t0 + s * 86400 + i * 30,) * 2)
            iso = 6400 if i % 3 else 400
            lin = rng.choice(npx, 200 if iso == 6400 else 10, replace=False)
            w = warm[rng.random(30) < (warm_prob if iso == 6400 else warm_prob / 4)]
            lin = np.unique(np.r_[lin, w, [10 * W_ + 10]]).astype(np.int32)
            st.add(p, "raw_400x200", lin, np.full(len(lin), 80, np.int16), iso, 0.1)
    st.flush()
    return warm


@check("map training: recurring hot photosites are found, checked on unseen photos, applied and undone")
def _():
    import ir_maplearn as ML
    d = TMP / "maplearn"
    d.mkdir(exist_ok=True)
    perm = np.zeros((200, 400), bool)
    perm[10, 10] = True
    H.save_map(d / "map.npz", {"raw_400x200": perm, "raw_400x200" + H.INTERMITTENT: np.zeros((200, 400), bool)},
               {"made": "test"})
    warm = _ml_store(d)
    st = ML.Store(d / "store")                              # read back from disk
    assert len(st.frames) == 160 and "4 shooting sessions" in st.summary(), st.summary()
    pr = ML.propose(st, H.load_map(d / "map.npz")[0])
    assert pr["ok"], pr["text"]
    inter = pr["maps"]["raw_400x200" + H.INTERMITTENT].ravel()
    found, false = int(inter[warm].sum()), int(inter.sum() - inter[warm].sum())
    assert found >= 28 and false == 0, (found, false, pr["text"])
    bak = ML.apply(pr, d / "map.npz", d / "bak")
    m, meta = H.load_map(d / "map.npz")
    assert int(m["raw_400x200" + H.INTERMITTENT].sum()) == found and m["raw_400x200"][10, 10]
    assert any(k.startswith("learned_") for k in meta) and meta["made"] == "test" and bak.is_file()
    assert ML.undo(d / "map.npz", d / "bak") is not None
    assert int(H.load_map(d / "map.npz")[0]["raw_400x200" + H.INTERMITTENT].sum()) == 0
    # photos with only random specks: nothing is offered
    d2 = TMP / "maplearn_noise"
    d2.mkdir(exist_ok=True)
    _ml_store(d2, warm_prob=0.0, seed=2)
    pr2 = ML.propose(ML.Store(d2 / "store"), H.load_map(d / "map.npz")[0])
    assert not pr2["ok"] and pr2["maps"] is None, pr2["text"]
    # too few sessions: nothing is offered
    d3 = TMP / "maplearn_few"
    d3.mkdir(exist_ok=True)
    _ml_store(d3, n_sess=2, seed=3)
    pr3 = ML.propose(ML.Store(d3 / "store"), H.load_map(d / "map.npz")[0])
    assert not pr3["ok"] and "Not enough" in pr3["text"], pr3["text"]
    return f"{found}/30 recurring photosites found, 0 false; random-only and 2-session stores offer nothing"


@check("map training: camera JPEGs get their own sometimes-hot list")
def _():
    import os
    import ir_maplearn as ML
    from PIL import Image
    d = TMP / "jpeglearn"
    d.mkdir(exist_ok=True)
    rng = np.random.default_rng(3)
    W_, H_ = 400, 300
    spots = [(int(rng.integers(20, W_ - 20)), int(rng.integers(20, H_ - 20))) for _ in range(6)]
    t0 = 1.79e9
    for s_ in range(4):
        for i in range(20):
            img = np.clip(rng.normal(60, 4, (H_, W_, 3)), 0, 255)
            img = cv2.GaussianBlur(img, (0, 0), 1.0)
            for k, (x, y) in enumerate(spots):
                if (i + k) % 4 != 0:                          # each spot shows in 3 photos of 4
                    img[y - 1:y + 1, x - 1:x + 1] = (250, 200, 210)
            p = d / f"S{s_}" / f"DSC_{i:04d}.JPG"
            p.parent.mkdir(exist_ok=True)
            Image.fromarray(img.astype(np.uint8)).save(p, quality=95)
            os.utime(p, (t0 + s_ * 86400 + i * 20,) * 2)
    (d / "Processed").mkdir(exist_ok=True)                    # Unveil's own outputs are skipped
    Image.fromarray(np.zeros((H_, W_, 3), np.uint8)).save(d / "Processed" / "DSC_0001_clean.JPG")
    st = ML.Store(d / "store")
    new, failed = ML.scan(st, [d], workers=1)
    assert new == 80 and failed == 0, (new, failed)
    key = f"rgb_{W_}x{H_}"
    maps = {key: np.zeros((H_, W_), bool)}
    pr = ML.propose(ML.Store(d / "store"), maps)
    assert pr["ok"], pr["text"]
    inter = pr["maps"][key + H.INTERMITTENT]
    found = sum(bool(inter[y - 2:y + 2, x - 2:x + 2].any()) for x, y in spots)
    ys, xs = np.nonzero(inter)
    false = sum(1 for y, x in zip(ys, xs) if min(abs(x - sx) + abs(y - sy) for sx, sy in spots) > 3)
    assert found == 6 and false == 0 and not pr["added"][key][0], (found, false, pr["text"])
    return f"{found}/6 recurring JPEG spots found ({int(inter.sum())} centres), 0 false, cleaned copies skipped"


@check("map training: a new camera's map is started from dark frames, in the same map file")
def _():
    import ir_maplearn as ML
    d = TMP / "darks"
    d.mkdir(exist_ok=True)
    rng = np.random.default_rng(5)
    W_, H_ = 300, 200
    npx = W_ * H_
    hot = rng.choice(npx, 40, replace=False)               # hot in every frame
    warm = rng.choice(npx, 25, replace=False)              # hot only in the 2 s frames
    frames = {}
    for iso, e in ((800, 1 / 60), (3200, 1 / 60), (3200, 2.0)):
        for i in range(5):
            p = d / f"IMG_{iso}_{e:g}_{i}.CR3"
            p.write_bytes(b"x")
            lin = np.r_[hot, rng.choice(npx, 30, replace=False)]          # plus random noise specks
            if e > 1:
                lin = np.r_[lin, warm]
            frames[str(p)] = (np.unique(lin).astype(np.int32), iso, e, 0.002)
    (d / "IMG_light.CR3").write_bytes(b"x")                 # a frame with light in it
    frames[str(d / "IMG_light.CR3")] = (np.zeros(0, np.int32), 800, 1 / 60, 0.4)
    real = ML.dark_one
    ML.dark_one = lambda p: (str(p), "raw_300x200", *frames[str(p)], None,
                             "Canon EOS R6m2")
    try:
        d90 = np.zeros((2868, 4352), bool)
        d90[5, 5] = True
        maps = {"raw_4352x2868": d90}
        pr = ML.darks_proposal([d], maps, workers=1)
    finally:
        ML.dark_one = real
    assert pr["ok"] and "1 left out because they aren't dark" in pr["text"], pr["text"]
    perm = pr["maps"]["raw_300x200"].ravel()
    inter = pr["maps"]["raw_300x200" + H.INTERMITTENT].ravel()
    assert perm[hot].all() and int(perm.sum()) == 40, (int(perm[hot].sum()), int(perm.sum()))
    assert inter[warm].all() and int(inter.sum()) == 25 and not perm[warm].any()
    assert pr["maps"]["raw_4352x2868"][5, 5] and pr["maps"]["raw_4352x2868"].sum() == 1   # D90 kept as is
    mp = d / "map.npz"
    H.save_map(mp, maps, {"made": "test"})
    ML.apply(pr, mp, d / "bak")
    m, meta = H.load_map(mp)
    assert set(m) >= {"raw_4352x2868", "raw_300x200", "raw_300x200" + H.INTERMITTENT}
    assert meta.get("camera_raw_300x200") == "Canon EOS R6m2" and meta["made"] == "test"
    # map training now accepts that camera's photos
    st = ML.Store(d / "store")
    assert "doesn't have yet" not in ML.propose(st, m)["text"]
    return "40 always-hot + 25 long-exposure photosites found for the new camera; D90 lists untouched"


@check("map training: Settings section checks, updates and undoes the map (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import maplearn_panel as MP
    from unveil.app import MainWindow
    d = TMP / "maplearn_ui"
    d.mkdir(exist_ok=True)
    H.save_map(d / "map.npz", {"raw_400x200": np.zeros((200, 400), bool)}, {})
    _ml_store(d / "data")
    real = (MP.store_dir, MP.map_path, QtWidgets.QMessageBox.question)
    MP.store_dir = lambda: d / "data" / "store"
    MP.map_path = lambda: d / "map.npz"
    QtWidgets.QMessageBox.question = staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Yes)
    w = MainWindow()
    try:
        sec = w.settings_tab.maplearn
        sec._refresh_info()
        assert "160 RAW photos" in sec.info.text(), sec.info.text()

        def wait(cond, secs=30):
            t = time.time()
            while not cond() and time.time() - t < secs:
                app.processEvents()
                time.sleep(0.02)
        sec.start_check()
        wait(lambda: sec.running is None)
        assert sec.apply_btn.isEnabled(), sec.report.toPlainText()
        sec.apply()
        m, _ = H.load_map(d / "map.npz")
        n = int(m["raw_400x200" + H.INTERMITTENT].sum())
        assert n >= 28 and "Map updated" in sec.report.toPlainText() and sec.undo_btn.isEnabled()
        sec.undo()
        assert "raw_400x200" + H.INTERMITTENT not in H.load_map(d / "map.npz")[0]
        # a scan of a folder without RAW photos finishes and reports
        sec.folders.clear()
        sec.folders.addItem(str(d / "empty"))
        (d / "empty").mkdir(exist_ok=True)
        sec.start_scan()
        assert w.busy_tasks() or sec.running is None
        wait(lambda: sec.running is None)
        assert "Read 0 new photos" in sec.report.toPlainText(), sec.report.toPlainText()
        sec.start_darks(folder=str(d / "empty"))              # dark frames: an empty folder just reports
        wait(lambda: sec.running is None)
        assert "No dark frames found" in sec.report.toPlainText(), sec.report.toPlainText()
    finally:
        MP.store_dir, MP.map_path, QtWidgets.QMessageBox.question = real
        w.server.close()
        w.deleteLater()
        app.processEvents()
    return f"{n} photosites added through the Settings section, then undone"


@check("Library: Send to adds photos from several folders to the hotspot, lens and hot-pixel lists (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    import ir_maplearn as ML
    from unveil import core, maplearn_panel as MP
    from unveil.app import MainWindow
    a, b = TMP / "sendA", TMP / "sendB"
    for d in (a, b):
        d.mkdir()
        for n in ("x.NEF", "x.JPG", "y.JPG", "z.dng", "film.mp4"):
            (d / n).write_bytes(b"x")
    pair = lambda d, *n: [dict(path=d / n[0], twin=d / n[1] if len(n) > 1 else None, tag="590")]
    w = MainWindow()
    lib, clean, maps = w.library, w.clean, w.settings_tab.maplearn
    chosen, said = [], []
    lib._selected = lambda: chosen
    lib._in_view_order = lambda sel: sel
    lib.status.connect(said.append)
    real = ML.scan, ML.darks_proposal, MP.MapLearnSection._check
    try:
        lib.send_menu()
        assert "Select the photos" in said[-1]

        def send(name):
            menu = lib._fill_send_menu(QtWidgets.QMenu())
            next(x for x in menu.actions() if x.text().startswith(name)).trigger()
            menu = lib._fill_send_menu(QtWidgets.QMenu())
            return [x.text() for x in menu.actions()]
        chosen[:] = pair(a, "x.NEF", "x.JPG") + pair(a, "y.JPG") + pair(a, "film.mp4")
        send("Check for")
        chosen[:] = pair(b, "x.NEF", "x.JPG")
        texts = send("Check for")                              # added to the first, not in their place
        assert clean.hotspot.files == [str(a / "x.NEF"), str(a / "y.JPG"), str(b / "x.NEF")], clean.hotspot.files
        assert "(3 in the list)" in texts[0] and "Sent 1 file to Clean > Check for a hotspot, 3 in" in said[-1], said
        assert clean.tabs.currentWidget().widget() is clean.hotspot and not clean.learn.files
        send("Check for")
        assert len(clean.hotspot.files) == 3 and "Nothing new" in said[-1]
        clean.learn.busy = True                                # a list being measured stays as it is
        send("Learn")
        assert not clean.learn.files and "busy" in said[-1]
        clean.learn.busy = False
        send("Learn")
        assert clean.learn.files == [str(b / "x.NEF")] and "Clean > Learn a lens" in said[-1]
        chosen[:] = pair(a, "x.NEF", "x.JPG") + pair(a, "z.dng") + pair(a, "film.mp4") + pair(b, "y.JPG")
        chosen[:] = pair(a, "z.dng")
        send("Hot-pixel")
        assert "can't use this file" in said[-1] and not maps.photos
        chosen[:] = pair(a, "x.NEF", "x.JPG") + pair(a, "z.dng") + pair(a, "film.mp4") + pair(b, "y.JPG")
        send("Hot-pixel")
        want = [str(a / "x.NEF"), str(a / "x.JPG"), str(b / "y.JPG")]
        assert maps.photos == want and "2 left out" in said[-1], (maps.photos, said[-1])
        assert core.load_state()["maplearn_photos"] == want and maps.learn_btn.isEnabled()
        maps.photos_renamed({str(a / "x.NEF"): str(a / "new.NEF")})
        assert maps.photos[0] == str(a / "new.NEF")
        maps.photos_renamed({str(a / "new.NEF"): str(a / "x.NEF")})
        # only the chosen photos are read, not the folders
        assert [str(p) for p in ML.list_raws(want, jpegs=True)] == sorted(want)
        assert [str(p) for p in ML.list_raws([a / "x.NEF", a])] == [str(a / "x.NEF")]
        got = []
        ML.scan = lambda st, src, **k: got.append(src) or (len(src), 0)
        ML.darks_proposal = lambda src, m, **k: got.append(src) or {"text": "ok", "ok": False, "note": "from dark frames"}
        MP.MapLearnSection._check = lambda self, st: self.bridge.message.emit("proposal", {"text": "ok", "ok": False})
        for go in (maps.learn_photos, maps.dark_photos):
            go()
            assert not maps.learn_btn.isEnabled()
            t = time.time()
            while maps.running and time.time() - t < 20:
                app.processEvents()
                time.sleep(0.02)
            assert maps.running is None and maps.learn_btn.isEnabled()
        assert got == [want, want], got
        maps.photo_list.item(0).setSelected(True)
        maps._remove_photos()
        assert maps.photos == want[1:]
        maps.put_photos([])
        assert not maps.capped_btn.isEnabled() and core.load_state()["maplearn_photos"] == []
    finally:
        ML.scan, ML.darks_proposal, MP.MapLearnSection._check = real
        w.server.close()
        w.deleteLater()
        app.processEvents()
    return "3 lists, 2 folders"


def _leak(level, x=0.6, y=0.4, size=0.25, rgb=(1.2, 1.0, 1.15), seed=0):
    """A small picture of a light leak, as ir_leak measures them: level in % of full brightness."""
    yy, xx = np.mgrid[:96, :144]
    spot = np.exp(-((xx / 144 - x) ** 2 + ((yy / 96 - y) * 2 / 3) ** 2) / (2 * size ** 2))
    noise = np.random.default_rng(seed).normal(0, 2e-5, (96, 144, 3))
    return level / 100 * spot[..., None] * np.array(rgb) / np.mean(rgb) + noise


@check("light leaks: measured above black without hot pixels; through the lens, into the body, or none")
def _():
    import types
    import ir_leak as LK
    # a sensor with a leak of 10% on the right, black at 2048, hot pixels, and red, green and blue of their own
    h, w = 1000, 1500
    spot = np.exp(-((np.mgrid[:h, :w][1] / w - 0.8) ** 2) / 0.02)
    mos = 2048 + 0.1 * (16383 - 2048) * spot
    cols = np.tile([[0, 1], [3, 2]], (h // 2, w // 2))
    mos[cols == 2] = 2048 + (mos[cols == 2] - 2048) * 0.5
    mos[np.random.default_rng(1).random((h, w)) < 0.002] = 16383
    raw = types.SimpleNamespace(raw_image_visible=mos.astype(np.uint16), raw_colors_visible=cols, color_desc=b"RGBG",
                                black_level_per_channel=[2048] * 4)
    real = H.RawFrame
    H.RawFrame = lambda p: types.SimpleNamespace(bayer=True, raw=raw, white=16383.0, close=lambda: None)
    try:
        pic, m, why = LK.look("x.CR3")
    finally:
        H.RawFrame = real
    assert not why and pic.shape[1] == LK.SMALL and abs(m["at"][0] - 0.8) < 0.03, (why, pic.shape, m)
    assert abs(pic[..., 1].max() - 0.1) < 0.004 and abs(m["blue"] - 0.5) < 0.03 and abs(m["red"] - 1) < 0.02, m
    assert LK.look("x.jpg")[2] == "not a RAW photo"
    # the same place at every zoom position: the body. Another place: through the lens
    shot = lambda lens, focal, **k: ((p := _leak(**k)), LK.measure(p)["level"], lens, focal)
    body = [shot("Zoom", f, level=v, seed=i) for i, (f, v) in enumerate(((24, 8), (24, 4), (240, 6)))]
    front = [shot("Zoom", f, level=8, x=x, size=s, seed=i) for i, (f, x, s) in enumerate(((24, .8, .1), (50, .5, .2), (240, .1, .3)))]
    assert LK.comes_in(body) == "body" and LK.comes_in(front) == "lens"
    assert LK.comes_in(body[:2]) == "one" and LK.comes_in([shot("Zoom", 24, level=5), shot("Zoom", 28, level=5)]) == "one"
    assert LK.comes_in([shot("", 0, level=5)]) == "body"                   # a body cap
    assert LK.comes_in([shot("Zoom", f, level=0) for f in (24, 240)]) == ""
    assert LK.comes_in([shot("A", 50, level=5), shot("B", 50, level=5)]) == "body"
    assert LK.measure(_leak(0) + 0.01)["level"] < LK.FAINT                  # the sensor's own even glow
    assert LK.infrared(LK.measure(_leak(5))) and not LK.infrared(LK.measure(_leak(5, rgb=(0.5, 1, 0.6))))
    return f"10% leak measured as {100 * pic[..., 1].max():.1f}%"


def _small_raw(path, light, black=512, white=16383):
    """A RAW file (DNG) of 640 x 420 that shows light, height x width x 3, 0..1."""
    import types
    h, w = 420, 640
    big = cv2.resize(light.astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC)
    cols = np.tile(np.array([[0, 1], [3, 2]], np.uint8), (h // 2, w // 2))
    m = np.take_along_axis(big, np.array([0, 1, 2, 1])[cols][..., None], 2)[..., 0]
    m = np.clip(black + m * (white - black) + np.random.default_rng(1).normal(0, 4, (h, w)), 0, white).astype(np.uint16)
    raw = types.SimpleNamespace(
        raw_image_visible=m, raw_colors_visible=cols, color_desc=b"RGBG", black_level_per_channel=[black] * 4, white_level=white,
        camera_whitebalance=[1.0] * 4, daylight_whitebalance=[1.0] * 4, sizes=types.SimpleNamespace(flip=0),
        rgb_xyz_matrix=np.array([[0.8, -0.3, -0.1], [-0.4, 1.2, 0.2], [-0.1, 0.2, 0.7], [0, 0, 0]]))
    H.write_dng(path, types.SimpleNamespace(raw=raw), path)


def _scene(seed, level=0.2):
    """A small linear picture with a subject: a sky that gets lighter, and dark and bright things."""
    rng = np.random.default_rng(seed)
    s = cv2.GaussianBlur(rng.normal(0, 1, (96, 144, 3)).astype(np.float32), (0, 0), 5)
    s = s / s.std() * 0.1 + cv2.GaussianBlur(rng.normal(0, 1, (96, 144, 1)).astype(np.float32), (0, 0), 2)[..., None] * 0.4
    return level * np.exp(s + np.linspace(0.3, -0.3, 96)[:, None, None])


@check("light leaks: taken out of a photo as strong as they are in it, and never where there is none")
def _():
    import ir_leak as LK
    leak = LK.pattern([_leak(v, x=.8, size=.12, seed=i) for i, v in enumerate((30, 12, 20))])
    assert leak.max() < 1.25 and leak.min() >= 0
    off = []
    for seed in range(6):
        photo = _scene(seed, 0.07)
        assert not LK.amount(photo, leak)[1] or LK.amount(photo, leak)[0] < 0.004, LK.amount(photo, leak)
        a, sure = LK.amount(photo + 0.1 * leak, leak)
        assert sure, seed
        off.append(abs(a - 0.1))
    assert max(off) < 0.015, off
    assert not LK.amount(_leak(20, x=.1, size=.3), leak)[1]                  # another leak
    # out of the RAW data itself, up to the noise
    f = TMP / "leaky.dng"
    _small_raw(f, _scene(3, 0.05))
    without = LK.look(f)[0]
    _small_raw(f, _scene(3, 0.05) + 0.1 * leak)
    fr = H.RawFrame(f)
    try:
        a, sure = LK.amount(LK.small(fr), leak)
        LK.take_out(fr, leak, a)
        left = LK.small(fr) - without
        vis = fr.raw.raw_image_visible
        assert sure and abs(a - 0.1) < 0.01 and np.abs(left[5:-5, 5:-5]).max() < 0.02, (a, np.abs(left).max())
        assert vis.min() > 400                                              # nothing below black
    finally:
        fr.close()
    return f"10% found within {100 * max(off):.1f}%"


@check("clean: hot pixels, hotspot and light leak in one go, only for the photos that need it, and Develop doesn't repeat it")
def _():
    import json
    import ir_hotspot as HS
    import ir_leak as LK
    import ir_lens as IL
    import types
    from unveil import cleaner_logic as CL, fixes, leakmaps as LM, lenses as LN, library as LB
    d = TMP / "onego"
    (d / "in").mkdir(parents=True)
    r = (np.arange(HS.RINGS) + 0.5) / HS.RINGS
    glow, dark = HS._shape(r, 0.3), -0.35 * r ** 2
    prof = np.stack([dark + k * glow for k in (0.08, 0.10, 0.20)], 1)        # a bluer middle, and dark corners
    flat = np.exp(HS.spread(prof, 96, 144))
    leak = LK.pattern([_leak(20, x=.8, size=.12)])
    sky = np.full((96, 144, 3), 0.15) * flat
    shots = {"spot": (sky, 1 / 60, 22.0, "Lens A"), "wide": (sky, 1 / 60, 1.4, "Lens A"), "other": (sky, 1 / 60, 22.0, "Lens B"),
             "long": (_scene(2, 0.05) + 0.1 * leak, 30.0, 22.0, "Lens B"), "clear": (_scene(2, 0.05), 30.0, 22.0, "Lens B")}
    for n, (light, *_more) in shots.items():
        _small_raw(d / "in" / f"{n}.dng", light)
    meta = lambda p: dict(zip(("exposure", "fnumber", "lens"), shots[Path(p).stem.replace("_clean", "")][1:]),  # noqa: E731
                          camera="Test cam", focal=35.0, iso=800)
    real, before, cores = LN.meta_for, {i["file"] for i in LM.maps()}, H.plan_cores
    LN.meta_for, H.plan_cores = meta, lambda *_: (1, 2)
    made = []
    try:
        for f, fmap in ((22.0, flat), (1.4, flat)):
            made.append(LN.keep_flat(f"one go {f:g}", IL.flat_of(np.log(1) + (prof if f > 2 else np.repeat(prof.mean(1, keepdims=True), 3, 1)),
                                                               (420, 640)), dict(meta("spot"), fnumber=f), "", [], (420, 640)))
        cap = {"path": "cap.CR3", "meta": dict(meta("long"), exposure=30.0), "picture": _leak(20, x=.8, size=.12), "problem": "",
               "found": {"level": 20.0}}
        assert len(LM.make([{"camera": "Test cam", "where": "one", "shots": [cap]}])) == 1
        s = dict(CL.DEFAULTS, input=str(d / "in"), output=str(d / "out"), map="", noise="Off", raw_format="TIFF + DNG (both)",
                 find_training=False)

        def clean(s):
            run, said = CL.Runner(), []
            run._run(s, "fix")
            while not run.q.empty():
                kind, what = run.q.get()
                if kind == "log":
                    said.append(what)
            return said
        said = clean(s)
        assert any("Finished 5" in x for x in said), said
        line = {n: next(x for x in said if x.startswith(f"{n}.dng: repaired")) for n in shots}
        assert "hotspot taken off" in line["spot"] and not any("hotspot" in line[n] for n in line if n != "spot"), said
        assert 9 < float(line["long"].split("light leak of ")[1].split("%")[0]) < 11 and not any("leak" in line[n] for n in line if n != "long"), said
        assert any(x.startswith("Hotspot: 1 photo needs it") for x in said) and any("3 photos are checked" in x for x in said), said
        clean(dict(s, output=str(d / "plain"), fix_hotspot=False, fix_leaks=False))
        copy = lambda where, name: next((d / where).rglob(name))  # noqa: E731
        read = lambda where, n: cv2.imread(str(copy(where, f"{n}_clean.tif")), -1)[..., ::-1]  # noqa: E731

        def middle(img):
            p = HS.profile(HS.light_in(img)[0])[0]
            return (p - np.median(p[24:30], axis=0))[:4].mean(0)
        was, now = middle(read("plain", "spot")), middle(read("out", "spot"))
        assert np.ptp(was) > 0.08 and np.ptp(now) < 0.01 and now.mean() < was.mean() - 0.08 and now.mean() > 0.02, (was, now)
        assert np.array_equal(read("plain", "wide"), read("out", "wide")) and np.array_equal(read("plain", "clear"), read("out", "clear"))
        # Develop: the flat field of the cleaned copy has only the dark corners left, and the result is the same
        done, raw = copy("out", "spot_clean.tif"), d / "in" / "spot.dng"
        assert H.hotspot_is_off(done) and not H.hotspot_is_off(copy("out", "spot_clean.dng")) and not H.hotspot_is_off(copy("out", "wide_clean.tif"))
        ex = LN.prepare_extras({"flat_auto": True}, meta("spot"), done)
        full = LN.prepare_extras({"flat_auto": True}, meta("spot"), raw)
        a = middle(IL.apply_flat(read("out", "spot"), ex["flat"]))
        b = middle(IL.apply_flat(read("plain", "spot"), full["flat"]))
        assert "only the dark corners" in ex["flat_note"] and np.abs(a - b).max() < 0.01 and np.abs(a).max() < 0.02, (a, b)
        auto = {"flat_auto": True}
        assert LN.flat_now(auto, meta("spot"), done) != LN.flat_now(auto, meta("spot"), raw)
        assert LN.flat_now({}, {}, done) == LN.flat_now({"flat": "x"}, {}, raw) == ""
        # cleaned again without it: the copy is as it was
        clean(dict(s, fix_hotspot=False, skip_existing=False))
        assert not H.hotspot_is_off(done)
        # a watched folder decides when a photo arrives
        args = types.SimpleNamespace()
        assert fixes.put_in(args, s, None) == [] and args.fixes.get(str(raw))["hotspot"] in args.fix_maps
        assert args.fixes.get("x.jpg") is None and fixes.put_in(args, dict(s, fix_hotspot=False, fix_leaks=False)) == []
        # sets queued before 1.39 stay as they were set up
        CL.queue_path().write_text(json.dumps([{"id": "a", "settings": {"input": "x"}}, {"id": "b", "settings": {"fix_leaks": True}}]))
        jobs = CL.load_queue()
        assert [(j["settings"]["fix_hotspot"], j["settings"]["fix_leaks"]) for j in jobs] == [(False, False), (False, True)]
        assert "light leaks" in CL.job_summary(jobs[1])[2] and "light leaks" not in CL.job_summary(jobs[0])[2]
    finally:
        LN.meta_for, H.plan_cores = real, cores
        CL.queue_path().unlink(missing_ok=True)
        for i in made:
            LN.delete_flat(i["name"])
        LM.delete([i for i in LM.maps() if i["file"] not in before])
    return "5 RAW photos"


@check("clean: which photos can train the maps is kept until there are enough, and training adds to what is known (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    import ir_hotspot as HS
    import ir_leak as LK
    from unveil import hotspots as HT, lenses as LN, library as LB, training as TR
    from unveil.app import MainWindow
    d = TMP / "train"
    d.mkdir()
    names = [f"p{i:02d}.NEF" for i in range(20)] + ["cap.NEF", "untagged.NEF"]
    for i, n in enumerate(names):
        (d / n).write_bytes(b"x" * (i + 1))
    files = [str(d / n) for n in names]
    real = LN.meta_for, HT.look_ordinary, LK.look, HS.learn
    number = lambda p: names.index(Path(p).name)  # noqa: E731
    LN.meta_for = lambda p: dict(camera="Test cam", lens="Prime", focal=35.0, fnumber=8.0 if number(p) % 2 else 16.0, iso=100,
                                 taken=str(number(p)), exposure=30.0 if "cap" in str(p) else 0.01)
    HT.look_ordinary = lambda p, t="": {"path": str(p), "meta": LN.meta_for(p), "tag": "720", "shape": (420, 640),
                                        "slopes": number(p), "problem": "" if number(p) != 3 else "too dark"}
    LK.look = lambda p: (None, {"level": 20.0, "detail": 0.005, "red": 1.1, "blue": 1.1}, "")
    r = (np.arange(HS.RINGS) + 0.5) / HS.RINGS
    curve = lambda k: np.repeat((k * HS._shape(r, 0.3))[:, None], 3, 1)  # noqa: E731
    learned = []

    def learn(found, _f35=None):
        learned.append(sorted(found))
        return {"profile": curve(0.1 if len(learned) == 1 else 0.4)}
    HS.learn = learn
    LB.tags().set(files[:-1], "720")
    TR.file().unlink(missing_ok=True)
    w = MainWindow()
    try:
        TR.look(files[:9])
        assert TR.words() == "", TR.words()                               # 5 and 3 of an aperture, 9 for the hot pixels
        TR.look(files[9:16] + files[-2:])
        ready = TR.ready()
        assert [(g[-1], len(ps)) for g, ps in ready["lens"]] == [(16.0, 8)] and len(ready["cap"]) == 1, ready
        assert len(ready["hot"]) == 18 and "f/16 (8)" in TR.words() and "18 new photos" in TR.words(), TR.words()
        bar = w.clean.train
        bar.offer(TR.words())
        assert not bar.isHidden() and "f/16 (8)" in bar.text.text()
        # the click: a flat field, the lens-cap photos to Light leaks, the rest to the hot-pixel map
        maps, sent = w.settings_tab.maplearn, []
        maps.learn_photos = lambda *_: sent.append(list(maps.photos))
        w.clean.leak.go = lambda: sent.append(list(w.clean.leak.files))
        bar.go()
        t = time.time()
        while bar.busy and time.time() - t < 20:
            app.processEvents()
            time.sleep(0.02)
        flats = [(n, i) for n, i in LN.flats() if i.get("camera") == "Test cam" and i.get("lens") == "Prime"]
        assert len(flats) == 1 and flats[0][1]["photos"] == 8 and flats[0][1]["learned"] and flats[0][1]["fnumber"] == 16.0, flats
        assert sent[0] == [files[-2]] and len(sent[1]) == 18 and "1 flat field made" in bar.text.text(), (sent, bar.text.text())
        # the same photos aren't suggested again; 8 new ones are put together with the 8 from before
        TR.look(files[:16] + [files[-2]])
        assert not TR.ready()["lens"] and not TR.ready()["cap"]
        more = []
        for i in range(0, 16, 2):
            p = d / f"q{i}.NEF"
            p.write_bytes(b"y" * (100 + i))
            more.append(str(p))
        names += [Path(p).name for p in more]
        LN.meta_for = lambda p, was=LN.meta_for: dict(was(p), fnumber=16.0)
        LB.tags().set(more, "720")
        TR.look(more)
        made, failed = TR.train_lenses([x for x in TR.ready()["lens"]])
        assert not failed and made[0]["photos"] == 16 and made[0]["trained"] == 8 and made[0]["name"] != flats[0][0], (made, failed)
        mid = HS.profile_of(LN.load_flat(made[0]["name"]))[1].mean()
        assert abs(mid - 0.25 * HS._shape(r, 0.3)[1]) < 0.02, mid
        TR.renamed(lambda p: p + "x" if p.endswith("p01.NEF") else None)
        TR.forget()
        assert TR.words() == ""
        # a flat field measured on a plain target isn't replaced by a learned one
        LN.keep_flat("measured", LN.load_flat(made[0]["name"]), LN.meta_for(more[0]), "720", [], (420, 640))
        p = d / "z.NEF"
        p.write_bytes(b"z" * 999)
        names.append("z.NEF")
        LB.tags().set([str(p)], "720")
        TR.look([p])
        assert str(p) not in TR._read()["lens"] and str(p) in TR._read()["hot"]
    finally:
        LN.meta_for, HT.look_ordinary, LK.look, HS.learn = real
        for n, i in LN.flats():
            if i.get("lens") == "Prime":
                LN.delete_flat(n)
        TR.file().unlink(missing_ok=True)
        w.server.close()
        w.deleteLater()
        app.processEvents()
    return "8 photos, then 8 more"


@check("Clean tab: Light leaks page says how strong and from where, what is left out, and is in the report (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    import ir_leak as LK
    from unveil import hotspot_log as HL, leakmaps as LM, leaks as LS, open_work as OW
    from unveil.app import MainWindow
    d = TMP / "capped"
    d.mkdir()
    rng = np.random.default_rng(3)
    shots = {"a24.CR3": (_leak(20, x=.8, size=.1), 24.0), "b240.CR3": (_leak(8, x=.1, size=.3), 240.0),
             "c24.CR3": (_leak(0.01), 24.0), "scene.CR3": (rng.random((96, 144, 3)) * 0.4, 24.0),
             "short.CR3": (_leak(30), 24.0)}                  # smooth, but at 1/20 s: a photo of the sky
    for n in (*shots, "photo.jpg"):
        (d / n).write_bytes(b"x")
    real = LK._sensor, LS.LN.meta_for
    LK._sensor = lambda p: shots[Path(p).name][0]
    LS.LN.meta_for = lambda p: dict(camera="Test cam", lens="Zoom", fnumber=5.6, iso=1600, exposure=0.05 if "short" in str(p) else 30.0,
                                    focal=shots.get(Path(p).name, (0, 24.0))[1])
    w = MainWindow()
    try:
        p = w.clean.leak

        def check(files):
            p.put_files(files)
            p.go()
            t = time.time()
            while p.busy and time.time() - t < 20:
                app.processEvents()
                time.sleep(0.02)
            assert not p.busy
        assert w.clean.send_to(p, [d]) == 6 and w.clean.tabs.currentWidget().widget() is p
        check(p.files)
        said = p.verdict.text()
        assert said.startswith("Strong light leak: up to 19%") and "a24.CR3" in said and "through the lens cap" in said, said
        assert "infrared" in p.note.text() and "1 photo shows no leak" in p.note.text(), p.note.text()
        rows = [p.file_list.item(i).text() for i in range(p.file_list.count())]
        assert sum("left out" in r for r in rows) == 3 and any("1/20 s is too short" in r for r in rows) and any("ordinary photo" in r for r in rows), rows
        assert p.list.topLevelItem(0).childCount() == 3 and p.make_btn.isEnabled() and p.report_btn.isEnabled()
        # the leak maps: one for each zoom position, and they can be deleted again
        p.make_btn.click()
        t = time.time()
        while p.busy and time.time() - t < 20:
            app.processEvents()
            time.sleep(0.02)
        made = LM.maps("Test cam")
        assert [(i["focal"], i["photos"]) for i in made] == [(240.0, 1), (24.0, 1)][::1 if made[0]["focal"] > 100 else -1], made
        assert p.note.text().startswith("2 leak maps made") and "24, 240 mm" in p.maps_lbl.text() and p.drop_btn.isEnabled()
        ask, QtWidgets.QMessageBox.question = QtWidgets.QMessageBox.question, lambda *a, **k: QtWidgets.QMessageBox.Yes
        try:
            p.delete_maps()
        finally:
            QtWidgets.QMessageBox.question = ask
        assert not LM.maps() and p.maps_lbl.text() == "No leak maps yet." and not p.drop_btn.isEnabled()
        assert "Check for light leaks" in HL.report() and "Strong light leak" in HL.report()
        got = OW.look({"tabs": {"Clean": w.clean.open_work()}})["tabs"]["Clean"]
        assert len(got["leak"]) == 6 and "light leaks" in OW._clean(got)[0]
        check([str(d / "c24.CR3")])
        assert "No light leak found" in p.verdict.text() and not p.note.text()
        check([str(d / "photo.jpg")])
        assert "None of these photos" in p.note.text() and not p.verdict.text()
    finally:
        LK._sensor, LS.LN.meta_for = real
        w.server.close()
        w.deleteLater()
        app.processEvents()
    return "1 camera, 2 zoom positions"


@check("notifications: long cleaning, blur checks and map training notify; short or switched-off work doesn't (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import notify as N
    from unveil.app import MainWindow
    real = QtWidgets.QSystemTrayIcon.isSystemTrayAvailable
    QtWidgets.QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: False)   # no real pop-ups in the test
    real_which = N.shutil.which
    N.shutil.which = lambda *a, **k: None
    keep = N.settings()
    w = MainWindow()
    try:
        n = w.notifier
        N.save_settings(enabled=True, min_secs=30, background_only=False)
        # cleaning: one set, long enough, with a blur check
        w.clean._run = {"mode": "fix", "t0": time.time() - 95, "summary": "Finished 40 files in 1 min 35 s.",
                        "flagged": 3}
        w.clean._notify_done("fix")
        assert n.sent and n.sent[-1][0] == "Cleaning finished" and "3 photos flagged" in n.sent[-1][1], n.sent
        assert n.sent[-1][1].count("1 min 35 s") == 1, n.sent[-1][1]       # the time isn't repeated
        # too quick, or an estimate: nothing
        k = len(n.sent)
        w.clean._run = {"mode": "fix", "t0": time.time() - 5, "summary": "Finished 2 files.", "flagged": None}
        w.clean._notify_done("fix")
        w.clean._run = {"mode": "estimate", "t0": time.time() - 500, "summary": "x", "flagged": None}
        w.clean._notify_done("estimate")
        assert len(n.sent) == k, n.sent[k:]
        # a stopped queue warns
        w.clean._run = {"mode": "queue", "t0": time.time() - 300, "summary": "Queue stopped: 1 set finished.",
                        "flagged": None}
        w.clean._notify_done("queue")
        assert n.sent[-1][0] == "Cleaning stopped" and "took 5 min" in n.sent[-1][1], n.sent[-1]
        # blur check (Review) and map training send through the same notifier
        w.review.notice.emit("Blur check finished", "Checked 200 photos: 4 flagged.", 120.0, False)
        w.settings_tab.maplearn.notice.emit("Hot-pixel map training finished", "No changes needed.", 200.0, False)
        assert [t for t, _, _ in n.sent[-2:]] == ["Blur check finished", "Hot-pixel map training finished"]
        w.library.notice.emit("Develop selected finished", "Developed 12 of 12 photos.", 90.0, False)
        w.develop.notice.emit("Video export finished", "Saved clip.mp4", 75.0, False)
        assert [t for t, _, _ in n.sent[-2:]] == ["Develop selected finished", "Video export finished"]
        w.library._refresh_now()                                   # Refresh button / Ctrl+R
        # switched off, or "only in the background" with Unveil in front: nothing
        k = len(n.sent)
        N.save_settings(enabled=False)
        w.review.notice.emit("Blur check finished", "x", 500.0, False)
        N.save_settings(enabled=True, background_only=True)
        w.isActiveWindow = lambda: True
        w.review.notice.emit("Blur check finished", "x", 500.0, False)
        assert len(n.sent) == k, n.sent[k:]
        assert w.settings_tab.notify_box.on.isChecked() is not None
    finally:
        QtWidgets.QSystemTrayIcon.isSystemTrayAvailable = real
        N.shutil.which = real_which
        N.save_settings(**keep)
        w.server.close()
        w.deleteLater()
        app.processEvents()
    return f"{len(n.sent)} notifications sent as expected; quick, estimate and switched-off work stayed quiet"


@check("develop: a RAW photo selected in the Library is decoded ahead, so double-click opens it quickly (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil.app import MainWindow
    from unveil.core import C as CC

    def wait(cond, secs=20):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False
    d = TMP / "prefetch"
    d.mkdir(exist_ok=True)
    a, b = d / "IMG_A.CR3", d / "IMG_B.CR3"
    for p in (a, b):
        p.write_bytes(b"not really a raw file")
    calls = []
    real = CC.load_photo

    def fake(path, mp=None, raw_wb="as-shot", headroom=1.0, **k):
        calls.append((Path(path).name, raw_wb))
        time.sleep(0.4)
        img = (np.full((200, 300, 3), 20000, np.uint16) + np.arange(300, dtype=np.uint16)[None, :, None] * 50)
        return img, {"path": str(path), "name": Path(path).name, "kind": "raw", "headroom": float(headroom)}
    CC.load_photo = fake
    w = MainWindow()
    try:
        dv = w.develop
        w.library.prefetchPhoto.emit(str(a))             # selected in the Library
        assert wait(lambda: dv._pf is not None and dv._pf["event"].is_set()), "not decoded ahead"
        assert calls == [("IMG_A.CR3", calls[0][1])], calls
        w.open_in_develop(str(a))                         # double-click
        assert wait(lambda: not dv.loading and dv.base is not None), "didn't open"
        assert len(calls) == 1, calls                     # used the decoded copy
        assert dv._pf is None                             # handed over once, memory freed
        # still decoding when the double-click comes: it waits for it instead of starting again
        dv.prefetch(b)
        w.open_in_develop(str(b))
        assert wait(lambda: not dv.loading and Path(dv.src_info.get("path", "")).name == "IMG_B.CR3"), "B didn't open"
        assert len(calls) == 2, calls
        # the open photo isn't decoded again
        dv.prefetch(b)
        assert dv._pf is None and len(calls) == 2
    finally:
        CC.load_photo = real
        w.server.close()
        w.deleteLater()
        app.processEvents()
    return f"{len(calls)} decodes for 2 photos opened (both decoded ahead)"


@check("every built-in look copes with black, white, flat, dark and tiny photos")
def _():
    import warnings
    imgs = {"black": np.zeros((40, 60, 3), np.float32), "white": np.ones((40, 60, 3), np.float32),
            "tiny": np.random.default_rng(0).random((3, 2, 3)).astype(np.float32),
            "1 px": np.full((1, 1, 3), 0.4, np.float32), "grey": np.full((50, 50, 3), 0.5, np.float32),
            "dark": np.random.default_rng(2).random((64, 96, 3)).astype(np.float32) * 0.01}
    bad = []
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        for pr in C.BUILTIN_PRESETS:
            p = C.merge_params(pr.get("params") or {})
            steps = C.build_steps(p, pr.get("steps") or [], 1.0)
            for k, im in imgs.items():
                try:
                    ctx = C.measure(steps, im, im.shape[1], C.mask_context(p, im.shape[1], im.shape[0], None))
                    out = C.render_full((im * 65535).astype(np.uint16), steps, ctx)
                    assert np.isfinite(out).all() and out.min() >= -1e-4 and out.max() <= 1 + 1e-4
                except Exception as e:
                    bad.append(f"{pr['name'][:40]} / {k}: {type(e).__name__} {str(e)[:60]}")
    assert not bad, "; ".join(bad[:6])
    return f"{len(C.BUILTIN_PRESETS)} looks x {len(imgs)} photos"


@check("saving: 16-bit TIFF is exact, smaller and quicker than OpenCV's; readable everywhere")
def _():
    import ir_tiff
    from PIL import Image
    rng = np.random.default_rng(5)
    img = cv2.GaussianBlur(rng.integers(0, 65535, (1200, 1800, 3)).astype(np.float32), (0, 0), 3)
    img = np.clip(img + rng.normal(0, 300, img.shape), 0, 65535).astype(np.uint16)
    a, b = TMP / "fast16.tif", TMP / "cv16.tif"
    t = time.time()
    ir_tiff.write_rgb16(a, img)
    t_fast = time.time() - t
    t = time.time()
    cv2.imwrite(str(b), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
    t_cv = time.time() - t
    back = cv2.cvtColor(cv2.imread(str(a), cv2.IMREAD_UNCHANGED), cv2.COLOR_BGR2RGB)
    assert back.dtype == np.uint16 and np.array_equal(back, img), "not exact"
    with Image.open(a) as im:
        assert im.size == (1800, 1200) and "deflate" in str(im.info.get("compression"))
        im.load()
    for shape in ((1, 1, 3), (5, 7, 3), (33, 9, 3), (40, 30)):
        x = rng.integers(0, 65535, shape).astype(np.uint16)
        ir_tiff.write_rgb16(TMP / "s.tif", x)
        y = cv2.imread(str(TMP / "s.tif"), cv2.IMREAD_UNCHANGED)
        y = y if x.ndim == 2 else cv2.cvtColor(y, cv2.COLOR_BGR2RGB)
        assert np.array_equal(x, y), shape
    # with and without the quicker library
    had = ir_tiff.isal_zlib
    try:
        ir_tiff.isal_zlib = None
        ir_tiff.write_rgb16(TMP / "slow16.tif", img)
        assert np.array_equal(cv2.imread(str(TMP / "slow16.tif"), cv2.IMREAD_UNCHANGED), cv2.imread(str(a), cv2.IMREAD_UNCHANGED))
    finally:
        ir_tiff.isal_zlib = had
    # and through the colour engine's save
    f = C.save_result(TMP / "dev16.tif", img.astype(np.float32) / 65535)
    assert np.array_equal(cv2.cvtColor(cv2.imread(str(f), cv2.IMREAD_UNCHANGED), cv2.COLOR_BGR2RGB), img)
    sa, sb = a.stat().st_size, b.stat().st_size
    assert sa < sb, (sa, sb)
    return f"{sa / 1e6:.1f} MB in {t_fast:.2f}s vs OpenCV {sb / 1e6:.1f} MB in {t_cv:.2f}s"


@check("cleaning: faster impulse clamp, render and noise reduction give the same photo")
def _():
    rng = np.random.default_rng(9)
    mosaic = np.clip(cv2.GaussianBlur(rng.normal(3000, 800, (600, 900)), (0, 0), 2) +
                     rng.normal(0, 40, (600, 900)), 0, 4095).astype(np.uint16)
    ys, xs = rng.integers(2, 598, 300), rng.integers(2, 898, 300)
    mosaic[ys, xs] = 4095                               # isolated spikes
    mosaic[300:303, 400:403] = 4095                     # a real bright point (several photosites)
    m = mosaic.copy()
    H.clamp_impulses(m)
    assert (m[ys, xs] < 4095).mean() > 0.9, "spikes kept"
    assert (m[300:303, 400:403] == 4095).all(), "real light removed"
    # reference: the plain one-plane-at-a-time version
    src = mosaic.astype(np.float32)
    ref = mosaic.copy()
    k = np.ones((3, 3), np.uint8)
    k[1, 1] = 0
    score = np.zeros(src.shape, np.float32)
    parts = {}
    for i in (0, 1):
        for j in (0, 1):
            p = np.ascontiguousarray(src[i::2, j::2])
            pad = cv2.copyMakeBorder(p, 1, 1, 1, 1, cv2.BORDER_REFLECT_101)
            ph, pw = p.shape
            nb = np.sort(np.stack([pad[1 + dy:1 + dy + ph, 1 + dx:1 + dx + pw]
                                   for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx]), 0)
            med = 0.5 * (nb[3] + nb[4])
            noise = 1.25 * cv2.blur(np.abs(p - med), (15, 15)) + 1.0
            score[i::2, j::2] = (p - med) / noise
            parts[(i, j)] = (p, nb[1], nb[6], noise)
    up = cv2.dilate(score, k, borderType=cv2.BORDER_REFLECT_101)
    dn = -cv2.dilate(-score, k, borderType=cv2.BORDER_REFLECT_101)
    for (i, j), (p, lo_l, hi_l, noise) in parts.items():
        q = p.copy()
        hi = (p - hi_l > 2.5 * noise) & (up[i::2, j::2] < 3.0)
        lo = (lo_l - p > 2.5 * noise) & (dn[i::2, j::2] > -3.0)
        q[hi] = hi_l[hi]
        q[lo] = lo_l[lo]
        ref[i::2, j::2] = np.round(q).astype(np.uint16)
    assert np.array_equal(m, ref), int((m != ref).sum())
    rgb = cv2.cvtColor(m, cv2.COLOR_BayerGR2RGB) * 16
    a = H.denoise(rgb, 1.0, 1.0)
    b = H.denoise(rgb, 1.0, 1.0)
    assert np.array_equal(a, b) and a.dtype == np.uint16
    assert float(np.std(a.astype(np.float32) - cv2.GaussianBlur(a, (0, 0), 3))) < \
        float(np.std(rgb.astype(np.float32) - cv2.GaussianBlur(rgb, (0, 0), 3)))
    return "same result as the one-plane-at-a-time version"


def _phone_app():
    """What the Android app asks of the engine (unveil_phone.py)."""
    import importlib.util
    where = PROG / "android/app/src/main/python/unveil_phone.py"
    spec = importlib.util.spec_from_file_location("unveil_phone", where)
    P = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(P)
    return P


def _phone_raw(src, seed=3):
    """A made-up RAW photo of 640 x 420."""
    import types
    rng = np.random.default_rng(seed)
    h, w = 420, 640
    m = np.clip(cv2.GaussianBlur(rng.normal(3000, 9000, (h, w)), (0, 0), 9) + rng.normal(0, 60, (h, w)), 0, 4000).astype(np.uint16)
    m[rng.integers(0, h, 90), rng.integers(0, w, 90)] = 4095
    raw = types.SimpleNamespace(
        raw_image_visible=m, raw_colors_visible=np.tile(np.array([[0, 1], [3, 2]], np.uint8), (h // 2, w // 2)),
        color_desc=b"RGBG", black_level_per_channel=[100] * 4, white_level=4095, camera_whitebalance=[1.9, 1.0, 1.5, 1.0],
        daylight_whitebalance=[1.9, 1.0, 1.5, 1.0], sizes=types.SimpleNamespace(flip=0),
        rgb_xyz_matrix=np.array([[0.8, -0.3, -0.1], [-0.4, 1.2, 0.2], [-0.1, 0.2, 0.7], [0, 0, 0]]))
    H.write_dng(src, types.SimpleNamespace(raw=raw), src)
    return src


@check("Android app: the same photo as the PC for the same settings; undo, and edits kept for each photo")
def _():
    import math
    import types
    from unveil import batch as B
    where = PROG / "android/app/src/main/python/unveil_phone.py"
    P = _phone_app()
    src = _phone_raw(TMP / "phone.dng")
    names = [k["name"] for k in json.loads(P.choices())["looks"]]
    assert names[0].startswith("Original") and len(names) > 50
    phone = P.Phone(TMP / "phone")
    said = []
    phone.report_to(types.SimpleNamespace(at=said.append))

    def goes_up():
        """What a job said of how far it was: from 0 up, close to the end, and not before it is there."""
        assert len(said) > 1 and said[0] == 0 and said == sorted(said) and 0.75 < said[-1] <= 1, said
        said.clear()

    def same_as_pc(screen=True):
        """The saved JPEG is what the PC makes of the same settings, and the screen shows the same."""
        e = phone.edit
        said.clear()
        phone.report_to(types.SimpleNamespace(at=said.append))
        phone.save(str(TMP / "phone.jpg"))
        goes_up()
        params = dict(e["params"], nr_method="hq" if e["cleaning"] == "High quality" else "standard")
        B.develop_one(src, {"params": params, "steps": e["steps"], "raw_wb": e["raw_wb"]}, TMP / "pc.jpg")
        saved, pc = cv2.imread(str(TMP / "phone.jpg")), cv2.imread(str(TMP / "pc.jpg"))
        assert np.array_equal(saved, pc)
        if not screen:
            return
        screen = cv2.imdecode(np.frombuffer(phone.preview(), np.uint8), 1)
        assert screen.shape == saved.shape and cv2.absdiff(screen, saved).mean() < 2
        where, part = phone.area(0.3, 0.2, 0.6, 0.7, 2000)
        x0, y0, x1, y1 = (round(v * n) for v, n in zip(json.loads(where), (saved.shape[1], saved.shape[0]) * 2))
        part = cv2.imdecode(np.frombuffer(part, np.uint8), 1)
        assert part.shape == (y1 - y0, x1 - x0, 3) and cv2.absdiff(part, saved[y0:y1, x0:x1]).mean() < 2

    st = json.loads(phone.open(src, "one.dng"))
    goes_up()
    assert st["raw"] and not st["edited"] and not st["changed"] and not st["undo"] and st["name"] == "one.dng"
    same_as_pc()
    clean = phone.base.astype(float).std()
    # as the photo comes out of the camera: no hot-pixel repair, spike clamp or noise reduction
    st = json.loads(phone.clean("Off"))
    assert st["reloaded"] and st["undo"] and st["changed"]
    assert np.array_equal(phone.base, H.render_bayer(H.RawFrame(src).raw, 16, headroom=C.RAW_HEADROOM, soft_gamut=True)[10:-10, 10:-10])
    assert phone.base.astype(float).std() > clean
    said.clear()
    phone.clean("High quality")
    goes_up()
    same_as_pc()
    # a filter brings its white balance; a look keeps what belongs to the photo
    st = json.loads(phone.use_filter("590"))
    assert st["white_balance"] == "LifePixel Super Color 590nm" and st["reloaded"]
    phone.slide("exposure", 0.4)
    phone.pick_neutral(0.5, 0.5)
    st = json.loads(phone.use_look(next(n for n in names if n.startswith("Aerochrome by white balance"))))
    assert st["values"]["exposure"] == 0.4 and phone.edit["params"]["wb"] != [1.0, 1.0, 1.0]
    phone.slide("foliage_hue", 20)
    phone.slide("ranges.Reds.sat", -30)
    same_as_pc()
    st = json.loads(phone.swap("Green <> Blue"))
    assert st["swap"] == "Green <> Blue"
    n = len(phone.history)
    phone.slide("contrast", 5, False)
    phone.slide("contrast", 12, False)
    assert len(phone.history) == n
    phone.slide("contrast", 20)
    assert len(phone.history) == n + 1                                  # one step to undo for one move of a slider
    st = json.loads(phone.step(-1))
    assert st["values"]["contrast"] == 0 and st["redo"]
    st = json.loads(phone.step(1))
    assert st["values"]["contrast"] == 20 and not st["redo"]
    same_as_pc()
    assert cv2.imdecode(np.frombuffer(phone.look_picture(names[5]), np.uint8), 1).shape[1] == P.THUMB
    assert phone.original() and phone.thumbnail()
    # effects, detail, curves and grading
    for k, v in dict(glow=40, halation=30, vignette=-60, clarity=25, dehaze=20, sharpen=60, nr_lum=30, nr_color=40).items():
        phone.slide(k, v)
    phone.slide("grade.high.0", 40)
    phone.slide("grade.high.1", 50)
    st = json.loads(phone.curve("rgb", "[[0, 10], [120, 150], [255, 250]]", False))
    assert st["curves"]["rgb"] == [[0, 10], [120, 150], [255, 250]] and st["curves"]["r"] == [[0, 0], [255, 255]]
    phone.curve("b", "[[0, 0], [90, 70], [255, 255]]")
    assert st["values"]["grade.high.1"] == 50
    same_as_pc()
    phone.slide("grain", 50)                                           # finer than the screen, so only the file is compared
    same_as_pc(screen=False)
    phone.step(-1)
    # the frame: while it is chosen the whole photo is on the screen; a crop never shows empty corners
    size = lambda pic: cv2.imdecode(np.frombuffer(pic, np.uint8), 1).shape[1::-1]
    whole = tuple(st["whole"])
    n = len(phone.history)
    st = json.loads(phone.frame(True))
    assert st["crop"] == [0, 0, 1, 1] and len(phone.history) == n
    phone.crop(0.1, 0.2, 0.9, 0.8)
    st = json.loads(phone.slide("angle", 30, False))
    small = st["crop"]
    assert small[0] > 0.1 and size(phone.preview(True)) == whole
    st = json.loads(phone.slide("angle", 0.5, False))                  # the crop comes back with the slider
    assert st["crop"][0] < small[0]
    st = json.loads(phone.slide("angle", 7))
    assert P.R.crop_inside(*whole, 7, st["crop"]) and size(phone.preview()) == whole == size(phone.original())
    assert abs(np.divide(*size(phone.thumbnail())) - st["width"] / st["height"]) < 0.02
    framed = st["view"]
    st = json.loads(phone.frame(False))
    assert st["view"] != framed and size(phone.preview()) == (st["width"], st["height"]) == size(phone.original())
    same_as_pc()
    st = json.loads(phone.aspect("1:1"))
    assert abs(st["width"] - st["height"]) <= 1 and st["ratio"] == 1
    phone.slide("persp_v", 6)
    phone.pick_neutral(0.5, 0.5)
    same_as_pc()
    assert json.loads(phone.aspect("Free"))["ratio"] == 0
    st = json.loads(phone.level("none"))
    assert (st["width"], st["height"]) == whole and phone.edit["params"]["crop"] is None
    assert json.loads(phone.level("level"))["said"] and json.loads(phone.level("upright"))["said"]
    phone.level("none")
    phone.crop(0.3, 0.1, 0.8, 0.9)
    same_as_pc()
    # spots: found again where the finger was, also on a turned and cropped photo; one step to undo each
    phone.slide("angle", 5)
    near = lambda a, b: math.hypot(a[0] - b[0], a[1] - b[1]) < 0.1
    n, plain = len(phone.history), phone.preview()
    st = json.loads(phone.add_spot("heal", 100, 120, 1.5))
    sp = st["spots"][st["at"]]
    assert near((sp["x"], sp["y"]), (100, 120)) and abs(sp["r"] - 0.015 * whole[0]) < 0.02 and "sx" in sp
    st = json.loads(phone.move_spot(0, True, 150, 60))
    assert near((st["spots"][0]["sx"], st["spots"][0]["sy"]), (150, 60)) and near((st["spots"][0]["x"], st["spots"][0]["y"]), (100, 120))
    for kind in ("clone", "dust", "eye"):
        st = json.loads(phone.add_spot(kind, 60, 200, 2))
    assert [k["kind"] for k in st["spots"]] == ["heal", "clone", "dust", "eye"] and st["said"]
    st = json.loads(phone.size_spot(2, 3))
    assert abs(st["spots"][2]["r"] - 0.03 * whole[0]) < 0.02
    st = json.loads(phone.fill("[[200, 80], [215, 90], [230, 85]]", 2))
    assert st["spots"][st["at"]]["kind"] == "fill" and len(st["spots"]) == 5
    assert len(json.loads(phone.fill("[[230, 85], [240, 100]]", 2))["spots"]) == 5          # it goes on where the last one ended
    phone.fill_again(4)
    assert phone.preview() != plain and len(phone.history) == n + 9
    same_as_pc()
    assert len(json.loads(phone.remove_spot(1))["spots"]) == 4 and json.loads(phone.remove_spot(-1))["spots"] == []
    assert phone.preview() == plain
    assert json.loads(phone.find_blemishes())["said"] == "No face found"
    # masks: shown in red until they are hidden, and never in what is saved
    st = json.loads(phone.add_mask("gradient"))
    g = st["masks"][st["at"]]["shapes"][0]
    w1, h1 = st["width"], st["height"]
    assert near((g["x1"], g["y1"]), (w1 / 2, h1 / 4)) and near((g["x2"], g["y2"]), (w1 / 2, h1 * 0.6))
    red = lambda pic: cv2.imdecode(np.frombuffer(pic, np.uint8), 1).astype(int)
    d = red(phone.preview()) - red(plain)
    assert d[:20, :, 2].mean() > 30 and abs(d[-20:]).mean() < 2
    json.loads(phone.show_mask(-1))
    assert abs(red(phone.preview()) - red(plain)).mean() < 0.5
    n = len(phone.history)
    phone.set_shape(0, 0, json.dumps(dict(g, x1=30, y1=40)), False)
    assert len(phone.history) == n
    st = json.loads(phone.set_shape(0, 0, json.dumps(dict(g, x1=20, y1=50))))
    assert near((st["masks"][0]["shapes"][0]["x1"], st["masks"][0]["shapes"][0]["y1"]), (20, 50)) and len(phone.history) == n + 1
    phone.set_mask(0, "exposure", -1.5)
    phone.add_mask("brush")
    phone.show_mask(-1)
    dark = phone.preview()
    phone.set_mask(1, "saturation", 60)
    assert phone.preview() == dark                                       # nothing painted yet: it works nowhere
    st = json.loads(phone.paint(1, "[[50, 60], [120, 90], [160, 200]]", False, 6, 50, 80))
    assert st["masks"][1]["strokes"] == 1 and phone.preview() != dark
    phone.paint(1, "[[120, 90]]", True, 2, 0, 100)
    phone.set_mask(1, "clarity", 40)
    st = json.loads(phone.add_mask("ellipse"))
    st = json.loads(phone.set_shape(2, 0, json.dumps(dict(st["masks"][2]["shapes"][0], rx=60, ry=30, angle=25, feather=0.5))))
    e = st["masks"][2]["shapes"][0]
    assert abs(e["rx"] - 60) < 0.1 and abs(e["ry"] - 30) < 0.1 and abs(e["angle"] - 25) < 0.1 and e["feather"] == 0.5
    phone.set_mask(2, "temp", 80)
    phone.set_mask(2, "mask_blur", 4)
    phone.switch_mask(2, "invert", True)
    phone.add_mask("range")
    st = json.loads(phone.mask_channel(3, "hue"))
    assert st["masks"][3]["channel"] == "hue" and st["masks"][3]["values"]["range.lo"] == 50
    st = json.loads(phone.set_mask(3, "range.hi", 90))
    assert abs(st["masks"][3]["values"]["range.hi"] - 90) < 1e-6 and phone.edit["params"]["local"][3]["range"]["hi"] == 324
    phone.set_mask(3, "opacity", 60)
    phone.set_mask(3, "hue", 40)
    phone.set_mask(3, "dehaze", 30)
    # smart masks, with stand-ins for the models: found on the whole photo, kept with the edit, downloaded only when asked
    sys.path.append(str(where.parents[4] / "tests"))
    import fake_models
    import ir_smart as S_
    from unveil import models as MD, smart_masks as SM_
    before = MD.SHIPPED, MD.RUNNER, SM_.PACK
    try:
        fake_models.use(TMP / "fake-models")
        assert phone.smart_bytes("sky") == "0" and int(phone.smart_bytes("subject")) > 0
        cancelled = types.SimpleNamespace(at=lambda x: None, stop=lambda: True)
        phone.report_to(cancelled)
        assert phone.smart_download("subject") == "" and int(phone.smart_bytes("subject")) > 0 and phone.smart_size() == "0"
        said.clear()
        phone.report_to(types.SimpleNamespace(at=said.append, stop=lambda: False))
        assert phone.smart_download("subject") == "ready" and phone.smart_bytes("background") == "0" and said[-1] == 1
        assert int(phone.smart_bytes("object")) > 0 and phone.smart_download("object") == "ready"
        st = json.loads(phone.add_smart(-1, "background"))
        assert st["at"] == 4 and st["masks"][4]["smart"][0]["kind"] == "background" and phone.mask_shown == 4
        phone.show_mask(-1)
        phone.set_mask(4, "exposure", 0.7)
        json.loads(phone.add_smart(2, "sky"))
        assert "Pick the object" in json.loads(phone.pick_object(-1, "leave", 50, 50))["said"]
        W_, H_v = st["width"], st["height"]
        st = json.loads(phone.pick_object(-1, "box", W_ * 0.2, H_v * 0.2, W_ * 0.4, H_v * 0.5))
        st = json.loads(phone.pick_object(st["at"], "add", W_ * 0.6, H_v * 0.5))
        got = st["masks"][5]["smart"][0]["points"]
        assert len(st["masks"]) == 6 and near(got[0][:2], (W_ * 0.6, H_v * 0.5)) and got[0][2] == 1
        phone.show_mask(-1)
        phone.set_mask(5, "saturation", -80)
        assert phone.edit["params"]["local"][5]["shapes"][0]["size"] == [phone.base.shape[1], phone.base.shape[0]]
        same_as_pc(screen=False)
        phone.smart_remove()
        assert phone.smart_size() == "0"
        same_as_pc(screen=False)                       # the masks that were found need no model any more
        phone.remove_mask(5)
        phone.remove_mask(4)
        phone.remove_shape(2, 1)
    finally:
        (MD.SHIPPED, MD.RUNNER, SM_.PACK) = before
        MD.PACKS["masks"] = SM_.PACK
        MD.unload()
    st = json.loads(phone.show_mask(-1))
    same_as_pc()
    assert phone.look_picture(names[5])
    # the mask stays where it is on the photo while its crop is chosen
    phone.show_mask(0)
    phone.frame(True)
    assert size(phone.preview()) == whole
    phone.frame(False)
    phone.show_mask(-1)
    off = phone.preview()
    assert not json.loads(phone.switch_mask(0, "on", False))["masks"][0]["on"] and phone.preview() != off
    st = json.loads(phone.add_shape(0, "ellipse"))
    assert [k["at"] for k in st["masks"][0]["shapes"]] == [0, 1]
    assert [k["type"] for k in json.loads(phone.remove_shape(0, 0))["masks"][0]["shapes"]] == ["ellipse"]
    assert len(json.loads(phone.remove_mask(0))["masks"]) == 3
    # NDVI needs the plain colours: the photo is read again, and once more after it
    assert json.loads(phone.use_look(next(n for n in names if n.startswith("NDVI"))))["reloaded"]
    assert json.loads(phone.step(-1))["reloaded"]
    # the edit comes back for the same photo under another name, but not for another photo or a damaged file
    before = copy.deepcopy(phone.edit)
    shutil.copy(src, TMP / "renamed.dng")
    phone = P.Phone(TMP / "phone")
    st = json.loads(phone.open(TMP / "renamed.dng"))
    assert st["edited"] and st["changed"] and phone.edit == before
    st = json.loads(phone.reset())
    assert not st["changed"] and st["undo"]
    phone.step(-1)
    assert phone.edit == before
    file = next((TMP / "phone" / "edits").glob("*.json"))
    file.write_text('{"params": {"mixer": 3}}')
    assert not json.loads(P.Phone(TMP / "phone").open(src))["edited"]
    file.write_text('{"params": {"spots": [{"x": "here"}], "spots_ref": [620, 400]}}')
    assert not json.loads(P.Phone(TMP / "phone").open(src))["edited"]
    # a JPEG: nothing to clean, no white balance to develop with
    cv2.imwrite(str(TMP / "phone_in.jpg"), cv2.GaussianBlur(cv2.imread(str(TMP / "pc.jpg")), (0, 0), 2))
    phone = P.Phone(TMP / "phone")
    assert not json.loads(phone.open(TMP / "phone_in.jpg"))["raw"]
    assert not json.loads(phone.use_filter("590"))["reloaded"]
    src = TMP / "phone_in.jpg"
    phone.use_look(names[1])
    same_as_pc()
    done = json.loads(phone.save(str(TMP / "small.jpg"), 300, 80, False))
    assert max(done["width"], done["height"]) == 300
    return "the saved JPEGs are the PC's, pixel for pixel"


@check("less memory: working in strips gives the same photo as all at once, with a fraction of the memory")
def _():
    import tracemalloc
    import types
    import ir_export as X
    rng = np.random.default_rng(12)
    h, w = 1502, 1000
    mosaic = np.clip(cv2.GaussianBlur(rng.normal(3000, 900, (h, w)), (0, 0), 2) + rng.normal(0, 60, (h, w)), 0,
                     4095).astype(np.uint16)
    mosaic[rng.integers(0, h, 400), rng.integers(0, w, 400)] = 4095
    cols = np.tile(np.array([[0, 1], [3, 2]], np.uint8), (h // 2, w // 2))
    raw = types.SimpleNamespace(
        raw_image_visible=mosaic, raw_colors_visible=cols, black_level_per_channel=[100, 101, 99, 100], white_level=4095,
        color_desc=b"RGBG", camera_whitebalance=[2.1, 1.0, 1.4, 1.0], sizes=types.SimpleNamespace(flip=6),
        rgb_xyz_matrix=np.array([[0.8, -0.3, -0.1], [-0.4, 1.2, 0.2], [-0.1, 0.2, 0.7], [0, 0, 0]]))

    def everything():
        m = mosaic.copy()
        H.clamp_impulses(m)
        photo = H.render_bayer(raw, 16, headroom=2.0, soft_gamut=True)
        out = {"spikes": m, "colour": photo, "8 bit": H.render_bayer(raw, 8, auto_bright=True, bright=1.2),
               "grey": H.render_mono(raw, 16), "noise": H.denoise(photo), "noise, 8 bit": H.denoise(C.to_u8(photo)),
               "high quality": H.denoise_hq(photo[:600, :800])}
        assert out["colour"].shape == (w, h, 3), "turned upright"
        return out
    strips = everything()
    keep = H.in_strips
    try:
        H.in_strips = lambda fn, n, *a, **k: fn(0, n)           # the whole photo at once
        whole = everything()
    finally:
        H.in_strips = keep
    for k, v in whole.items():
        assert np.array_equal(v, strips[k]), k
    # odd sizes: the pyramid's levels don't halve evenly
    odd = strips["colour"][:701, :555].copy()
    got = H.denoise(odd)
    try:
        H.in_strips = lambda fn, n, *a, **k: fn(0, n)
        assert np.array_equal(got, H.denoise(odd))
    finally:
        H.in_strips = keep
    f = strips["colour"].astype(np.float32) / 65535
    assert np.array_equal(X.sharpen(f, "matte"), X._sharpen(f, *X.SHARPEN["matte"]))
    assert np.array_equal(C.to_u8(f), (f * 255 + 0.5).astype(np.uint8))
    # the lookup, with and without OpenCV 5's quicker one
    table = np.arange(65536, dtype=np.float32) / 7
    had = H._LUT.get("cv")
    try:
        quick = H.look_up(strips["colour"], table)
        H._LUT["cv"] = False
        assert np.array_equal(quick, H.look_up(strips["colour"], table))
    finally:
        H._LUT["cv"] = had
    big = np.repeat(np.repeat(strips["colour"], 2, 0), 2, 1)
    tracemalloc.start()
    try:
        H.denoise(big, threads=4)
        used = tracemalloc.get_traced_memory()[1] / (4 * h * w)
    finally:
        tracemalloc.stop()
    assert used < 45, used                               # (all at once: 74)
    return f"noise reduction: {used:.0f} bytes a pixel"


@check("cleaning: the quicker search for hot pixels finds the same ones, on one core or several")
def _():
    import types
    rng = np.random.default_rng(12)
    h, w = 401, 602
    m = np.clip(cv2.GaussianBlur(rng.normal(2000, 900, (h, w)), (0, 0), 3) + rng.normal(0, 25, (h, w)), 0, 16383)
    ys, xs = rng.integers(0, h, 250), rng.integers(0, w, 250)
    m[ys, xs] += rng.uniform(100, 9000, 250)                     # hot pixels, strong and weak, some at the edge
    for y, x in rng.integers(5, 390, (30, 2)):                   # and lamps, which reach their neighbours
        m[y:y + 3, x:x + 3] += 5000
    m = np.clip(m, 0, 16383).astype(np.uint16)
    frame = types.SimpleNamespace(mosaic=m, black=512.0, white=16383.0,
                                  planes=lambda: ((i, j, m[i::2, j::2]) for i in (0, 1) for j in (0, 1)))
    score, hit = np.zeros((h, w), np.float32), np.zeros((h, w), bool)         # the same, written out plainly
    for i, j, p in frame.planes():
        p = np.ascontiguousarray(p)
        diff = p.astype(np.float32) - cv2.medianBlur(p, 5).astype(np.float32)
        noise = 1.25 * cv2.blur(np.abs(diff), (15, 15)) + 1.0
        score[i::2, j::2] = diff / noise
        ph = (diff > 8 * noise) & (diff > 0.01 * (16383 - 512))
        n, labels, stats, _c = cv2.connectedComponentsWithStats(ph.astype(np.uint8), connectivity=8)
        hit[i::2, j::2] = np.array([False] + [s <= 2 for s in stats[1:, cv2.CC_STAT_AREA]])[labels]
    for y, x in zip(*np.nonzero(hit)):
        around = max(score[min(h - 1, max(0, y + a)), min(w - 1, max(0, x + b))] for a in (-1, 0, 1) for b in (-1, 0, 1) if a or b)
        hit[y, x] = not around > max(3.0, 0.25 * score[y, x])
    keep = H.THREADS[0]
    try:
        for n in (1, 4):
            H.THREADS[0] = n
            got = H.detect_raw(frame)
            assert np.array_equal(got, hit), (n, int((got != hit).sum()))
    finally:
        H.THREADS[0] = keep
    assert hit.sum() > 100, hit.sum()
    return f"{hit.sum()} found"


@check("cleaning: fine detail stays where there is little noise, specks go where there is much; Develop's noise reduction is as it was")
def _():
    rng = np.random.default_rng(8)
    h, w = 512, 768
    plain = np.full((h, w), 0.5, np.float32)
    for x0 in range(300, w - 20, 5):                             # twigs one pixel wide on the right, sky on the left
        x = (x0 + 6 * np.sin(np.arange(h) / 20 + x0)).astype(int)
        plain[np.arange(h), x] = 0.3

    def photo(noise):
        n = rng.normal(0, noise, (h, w, 1)).astype(np.float32)
        return C.to_u16(np.clip(plain[..., None] + n, 0, 1) * np.ones(3, np.float32))
    grey = lambda a: a.astype(np.float32).mean(-1) / 65535  # noqa: E731
    twigs = (slice(20, -20), slice(310, -30))
    depth = lambda a: float((0.5 - grey(a)[twigs])[plain[twigs] < 0.4].mean() / 0.2)  # noqa: E731
    sky = lambda a: float(grey(a)[20:-20, 20:280].std())  # noqa: E731
    calm, noisy = photo(0.0015), photo(0.03)
    before, now = H.denoise(calm), H.denoise(calm, keep_detail=True)
    assert depth(now) > 0.9 and depth(now) > depth(before) + 0.1, (depth(before), depth(now))
    assert sky(now) < 0.0016
    before_n, now_n = H.denoise(noisy), H.denoise(noisy, keep_detail=True)
    assert sky(now_n) < 1.25 * sky(before_n) < 0.5 * sky(noisy), (sky(noisy), sky(before_n), sky(now_n))
    a, b = H.quiet_noise(grey(calm)), H.quiet_noise(grey(noisy))
    assert abs(a / 0.0015 - 1) < 0.2 and abs(b / 0.03 - 1) < 0.2, (a, b)       # the twigs don't count as noise
    assert H.quiet_noise(np.ones((100, 100), np.float32)) is None and H.quiet_noise(np.ones((9, 9), np.float32)) is None
    for x in (calm[:40, :50], np.full((64, 64, 3), 65535, np.uint16)):
        assert H.denoise(x, keep_detail=True).shape == x.shape
    for th in (1, 4):
        assert np.array_equal(now, H.denoise(calm, threads=th, keep_detail=True)), th
    # cleaning asks for it in both ways of reducing noise, and nothing else does
    import inspect
    assert inspect.getsource(H.fix_one).count("keep_detail=True") == 2
    users = [p.name for p in (*HERE.parent.glob("unveil/*.py"), *HERE.parent.glob("engine/*.py")) if "keep_detail=True" in p.read_text(encoding="utf-8")]
    assert users == ["ir_hotpixel_fix.py"], users
    return f"twigs {100 * depth(before):.0f}% before, {100 * depth(now):.0f}% now"


@check("CPU cores: shared between photos and threads; noise reduction the same on any number of cores")
def _():
    import os as _os
    real_cpu, real_mem = _os.cpu_count, H.available_memory_gb
    try:
        _os.cpu_count = lambda: 16
        H.available_memory_gb = lambda: 64.0
        raws = [Path(f"DSC_{i:04d}.NEF") for i in range(40)]
        assert H.plan_cores(raws) == (15, 1)                     # big batch: one photo per core
        assert H.plan_cores(raws[:3]) == (3, 5)                  # few photos: more cores each
        assert H.plan_cores(raws[:1]) == (1, 15)
        assert H.plan_cores(raws, cpu_cores=4) == (4, 1)         # the user's limit
        assert H.plan_cores(raws[:1], cpu_cores=4) == (1, 4)
        assert H.plan_cores(raws, workers=2, cpu_cores=8) == (2, 4)
        assert H.plan_cores(raws, cpu_cores=99) == (16, 1)
        H.available_memory_gb = lambda: 5.0                      # memory for 3 RAWs at once
        assert H.plan_cores(raws) == (3, 5), H.plan_cores(raws)
    finally:
        _os.cpu_count, H.available_memory_gb = real_cpu, real_mem
    rng = np.random.default_rng(4)
    img = np.clip(cv2.GaussianBlur(rng.random((1500, 1100, 3)).astype(np.float32), (0, 0), 4) * 50000 +
                  rng.normal(0, 900, (1500, 1100, 3)), 0, 65535).astype(np.uint16)
    one = H.denoise(img, 1.0, 1.0, threads=1)
    t = time.time()
    for th in (2, 3, 8):
        assert np.array_equal(one, H.denoise(img, 1.0, 1.0, threads=th)), th
    small = img[:70, :90].copy()
    assert np.array_equal(H.denoise(small, 1, 1, threads=1), H.denoise(small, 1, 1, threads=8))
    return f"same result on 1, 2, 3 and 8 cores ({(time.time() - t) / 3:.2f}s each)"


@check("graphics card: the guided filter matches the processor; the card is used only when asked")
def _():
    import ir_gpu
    import ir_retouch as R
    keep = dict(ir_gpu._STATE)
    rng = np.random.default_rng(6)
    g = cv2.GaussianBlur(rng.random((2000, 1500)).astype(np.float32), (0, 0), 2)
    p = rng.random((2000, 1500)).astype(np.float32)
    x = rng.random((1300, 1000, 3)).astype(np.float32)
    try:
        ir_gpu.set_enabled(False)
        t = time.time()
        cpu = R.guided_filter(g, [g, p], 8, 1e-3)
        t_cpu = time.time() - t
        box_cpu = R.box_mean(x, 15)
        ok, what = ir_gpu.available()
        if not ok:                                   # check the logic anyway, OpenCV's own fallback
            ir_gpu._STATE.update(ok=True, name="(no card: OpenCV fallback)")
            what = ir_gpu._STATE["name"]
        ir_gpu.set_enabled(True)
        R.guided_filter(g, [g, p], 8, 1e-3)          # first use compiles the card's programs
        t = time.time()
        gpu = R.guided_filter(g, [g, p], 8, 1e-3)
        t_gpu = time.time() - t
        assert ir_gpu.enabled(), "the card gave up: " + ir_gpu._STATE["error"]
        d = max(float(np.abs(a - b).max()) for a, b in zip(cpu, gpu))
        assert d < 1e-3, d
        assert np.abs(R.box_mean(x, 15) - box_cpu).max() < 1e-4
        nr = np.clip(rng.normal(30000, 900, (600, 800, 3)), 0, 65535).astype(np.uint16)
        a1 = H.denoise(nr, 1, 1)
        ir_gpu.set_enabled(False)
        assert np.array_equal(a1, H.denoise(nr, 1, 1)), "noise reduction should stay on the processor"
        return f"{what}: guided filter {t_cpu:.2f}s CPU, {t_gpu:.2f}s with the card, max difference {d:.1e}"
    finally:
        ir_gpu._STATE.clear()
        ir_gpu._STATE.update(keep)


@check("settings tab: graphics card choice is saved and applied (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    import ir_gpu
    from unveil import core
    from unveil.app import MainWindow
    keep = dict(ir_gpu._STATE)
    before = core.load_state().get("use_gpu", False)
    w = MainWindow()
    try:
        st = w.settings_tab
        assert not hasattr(w.clean, "cores") and not hasattr(w.clean, "workers"), "core settings still shown"
        if not st.gpu_chk.isEnabled():
            return "no graphics card here: the option is greyed out"
        st.gpu_chk.setChecked(True)
        assert core.load_state().get("use_gpu") is True and ir_gpu._STATE["on"]
        st.gpu_chk.setChecked(False)
        assert core.load_state().get("use_gpu") is False and not ir_gpu.enabled()
        return "saved and applied both ways"
    finally:
        core.save_state({"use_gpu": before})
        ir_gpu._STATE.clear()
        ir_gpu._STATE.update(keep)
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("crash recorder: harmless Windows notices switch it off, real crashes are kept")
def _():
    import faulthandler
    from unveil import cleaner_logic as CL
    keep = dict(CL.APP_LOG)
    was_on = faulthandler.is_enabled()
    try:
        spam = "Windows fatal exception: code 0x8001010e\n\nThread 0x1 (most recent call first):\n  File x\n" * 6000
        f = TMP / "spam.crash.txt"
        f.write_text(spam)
        fh = open(f, "a")
        CL.APP_LOG.update(fault_fh=fh, fault_off=False)
        CL._check_crash_file()
        assert CL.APP_LOG.get("fault_off") and f.stat().st_size < 1000, f.stat().st_size
        g = TMP / "real.crash.txt"
        g.write_text(spam + "Windows fatal exception: access violation\n")
        CL.APP_LOG.update(fault_fh=open(g, "a"), fault_off=False)
        CL._check_crash_file()
        assert not CL.APP_LOG.get("fault_off") and g.stat().st_size > 100000
        CL.APP_LOG["fault_fh"].close()
    finally:
        CL.APP_LOG.clear()
        CL.APP_LOG.update(keep)
        if was_on and not faulthandler.is_enabled():
            faulthandler.enable()
    return "spam stopped, a real crash record left alone"


@check("blur check: old results get the upright-face mark; portrait raws are measured again")
def _():
    import ir_focus as F
    d = TMP / "upright"
    d.mkdir(exist_ok=True)
    land = d / "DSC_2001.JPG"
    cv2.imwrite(str(land), cv2.cvtColor(scene(600, 400, 21), cv2.COLOR_RGB2BGR))
    ok, jpg = cv2.imencode(".jpg", cv2.cvtColor(scene(600, 400, 22), cv2.COLOR_RGB2BGR))
    port = d / "DSC_2002.NEF"                       # a raw file whose rotation tag says "turned"
    port.write_bytes(_tiff_blob([(0x010F, "ascii", "NIKON CORPORATION"), (0x0110, "ascii", "NIKON D90"),
                                 (0x0112, "short", 6)]) + jpg.tobytes())
    flat = d / "DSC_2003.NEF"
    flat.write_bytes(_tiff_blob([(0x010F, "ascii", "NIKON CORPORATION"), (0x0110, "ascii", "NIKON D90"),
                                 (0x0112, "short", 1)]) + jpg.tobytes())
    assert F.display_orientation(port) == 6 and F.display_orientation(flat) == 1
    svc = F.FocusService(d / "data")
    gone = d / "DSC_2004.JPG"
    for f in (land, port, flat, gone):
        svc.store.data[svc.store.key(f)] = {"src": str(f), "score": 50.0, "faces": [], "extras_version": 1,
                                            "face_model": "yunet", "camera": "NIKON D90", "name": f.name}
    calls = []
    real = F.extras
    F.extras = lambda f, g: (calls.append(Path(f).name), real(f, g))[1]
    try:
        m, r, missing = svc.upgrade_orientation()
    finally:
        F.extras = real
    has_faces = bool(F.face_detector()[1])
    assert missing == 1 and m + r == 3, (m, r, missing)
    if has_faces:
        assert calls == ["DSC_2002.NEF"] and r == 1, calls
    for f in (land, port, flat):
        assert svc.store.get(f).get("faces_upright"), f.name
    assert not svc.store.get(gone).get("faces_upright")
    again = svc.upgrade_orientation()                # nothing left to do the second time
    assert again[:2] == (0, 0), again
    saved = json.loads((d / "data" / "focus" / "results.json").read_text())
    assert sum(1 for v in saved.values() if v.get("faces_upright")) == 3
    return f"{m} marked, {r} portrait raw measured again, {missing} missing left alone"


@check("blur check: high-ISO grain isn't mistaken for detail; old grainy results re-checked")
def _():
    import ir_focus as F
    g = cv2.cvtColor(scene(1000, 664, 31), cv2.COLOR_RGB2GRAY).astype(np.float32) / 255
    rng = np.random.default_rng(3)
    sharp = F.analyse(g)
    soft = F.analyse(cv2.GaussianBlur(g, (0, 0), 4))
    grainy_soft = F.analyse(np.clip(cv2.GaussianBlur(g, (0, 0), 4) + rng.normal(0, 0.012, g.shape)
                                    .astype(np.float32), 0, 1))
    grainy_sharp = F.analyse(np.clip(g + rng.normal(0, 0.012, g.shape).astype(np.float32), 0, 1))
    assert sharp["noise_aware"] and grainy_soft["noise"] > 2 * soft["noise"]
    assert grainy_soft["score"] <= soft["score"] + 15, (grainy_soft["score"], soft["score"])
    assert grainy_sharp["score"] >= sharp["score"] - 15, (grainy_sharp["score"], sharp["score"])
    d = TMP / "grain"
    d.mkdir(exist_ok=True)
    hi, lo, gone = d / "DSC_3001.JPG", d / "DSC_3002.JPG", d / "DSC_3003.JPG"
    for f in (hi, lo):
        cv2.imwrite(str(f), (g * 255).astype(np.uint8))
    svc = F.FocusService(d / "data")
    for f, iso in ((hi, 6400), (lo, 200), (gone, 3200)):
        svc.store.data[svc.store.key(f)] = {"src": str(f), "score": 99.0, "iso": iso, "decision": "keep",
                                            "camera": "NIKON D90", "name": f.name}
    m, r, missing = svc.upgrade_noise()
    assert (m, r, missing) == (1, 1, 1), (m, r, missing)
    assert svc.store.get(hi)["noise_aware"] and svc.store.get(hi)["decision"] == "keep"
    assert svc.store.get(lo)["score"] == 99.0 and svc.store.get(lo)["noise_aware"]
    assert svc.upgrade_noise()[:2] == (0, 0)
    return (f"blurred: {soft['score']:.0f} clean, {grainy_soft['score']:.0f} with grain; "
            f"sharp: {sharp['score']:.0f} clean, {grainy_sharp['score']:.0f} with grain")


@check("develop: every built-in look gives the same picture worked in bands (preview on several cores)")
def _():
    import ir_color as C
    w, h = 1200, 1100                    # tall enough for 4 bands of 256+ rows
    src = C.to_float(scene(w, h, 41))
    small = cv2.resize(src, (600, 550), interpolation=cv2.INTER_AREA)
    worst, name = 0.0, ""
    for pr in C.BUILTIN_PRESETS:
        p = C.merge_params(pr.get("params") or {})
        steps = C.build_steps(p, pr.get("steps") or [], 1.0)
        ctx = C.measure(steps, small, w, C.mask_context(p, w, h, None))
        c = dict(ctx, scale=1.0, full_width=w, origin=(0, 0))
        a = C.run_steps(src.copy(), steps, dict(c))
        b = C.run_steps_banded(src.copy(), steps, dict(c), workers=4)
        d = float(np.abs(a - b).max())
        if d > worst:
            worst, name = d, pr["name"]
    assert worst < 2e-3, (name, worst)
    return f"{len(C.BUILTIN_PRESETS)} looks, largest difference {worst:.1e} ({name[:40]})"


def _burst_scene(W, H, seed=0):
    """Fine-detail test scene at high resolution: bars, a frequency sweep, text, lights."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    base = np.full((H, W, 3), 0.15, np.float32)
    cx, cy = W * 0.25, H * 0.5
    r2 = (x - cx) ** 2 + (y - cy) ** 2
    zp = 0.5 + 0.5 * np.cos(r2 * np.pi / (W * 0.9))
    base = np.where((r2 < (W * 0.22) ** 2)[..., None], (0.1 + 0.6 * zp)[..., None], base)
    for i, p in enumerate((24, 16, 12, 9, 7)):
        x0 = int(W * 0.55) + i * int(W * 0.08)
        sl = (slice(int(H * 0.1), int(H * 0.45)), slice(x0, x0 + int(W * 0.06)))
        base[sl] = (0.1 + 0.7 * ((x[sl] // (p / 2)) % 2))[..., None] * np.array([1, 0.9, 0.7], np.float32)
    t8 = np.zeros((H, W), np.uint8)
    for i in range(5):
        cv2.putText(t8, "UNVEIL night 1234", (int(W * 0.5), int(H * (0.58 + 0.08 * i))), cv2.FONT_HERSHEY_SIMPLEX,
                    W / 2400 * (1 + 0.25 * i), 255, max(1, W // 800), cv2.LINE_AA)
    a = (t8.astype(np.float32) / 255)[..., None]
    base = base * (1 - a) + a * np.array([0.9, 0.85, 0.6], np.float32)
    for _ in range(30):
        cv2.circle(base, (int(rng.random() * W * 0.45 + W * 0.03), int(rng.random() * H * 0.25 + H * 0.72)),
                   int(rng.random() * W / 80 + 2), (rng.random(3) * 0.9).tolist(), -1, cv2.LINE_AA)
    return base


def _burst_render(truth, Hm, sw, sh, scale=1.0, OS=4, blur=0.5):
    """What a sensor of sw x sh (scaled) sees of `truth` (OS x finer) through Hm (ref -> frame)."""
    S_out = np.array([[1 / scale, 0, 0.5 / scale - 0.5], [0, 1 / scale, 0.5 / scale - 0.5], [0, 0, 1]])
    S_tr = np.array([[OS, 0, 0.5 * OS - 0.5], [0, OS, 0.5 * OS - 0.5], [0, 0, 1]])
    ss = max(1, int(round(OS / scale)))
    W_, H_ = int(round(sw * scale)) * ss, int(round(sh * scale)) * ss
    S_ss = np.array([[1 / ss, 0, 0.5 / ss - 0.5], [0, 1 / ss, 0.5 / ss - 0.5], [0, 0, 1]])
    M = S_tr @ np.linalg.inv(Hm) @ S_out @ S_ss
    img = cv2.warpPerspective(truth, M, (W_, H_), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                              borderMode=cv2.BORDER_REFLECT)
    img = cv2.resize(img, (W_ // ss, H_ // ss), interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(img, (0, 0), blur * scale)


def _burst(n, sw=480, sh=320, level=0.08, seed=1, mover=False, levels=None):
    import ir_burst as IB
    rng = np.random.default_rng(seed)
    truth = _burst_scene(sw * 4, sh * 4, seed)
    frames, Hs = [], []
    for k in range(n):
        a = np.radians(rng.uniform(-0.3, 0.3)) if k else 0.0
        dx, dy = rng.uniform(-2.5, 2.5, 2) if k else (0.0, 0.0)
        c, s_ = np.cos(a), np.sin(a)
        cx, cy = sw / 2, sh / 2
        Hm = np.array([[c, -s_, cx - c * cx + s_ * cy + dx], [s_, c, cy - s_ * cx - c * cy + dy], [0, 0, 1]])
        img = _burst_render(truth, Hm, sw, sh)
        if mover and k:
            x0 = int(sw * 0.1 + k * 9)
            cv2.rectangle(img, (x0, int(sh * 0.1)), (x0 + 24, int(sh * 0.1) + 24), (0.9, 0.9, 0.9), -1)
        m = np.empty((sh, sw), np.float32)
        m[0::2, 0::2], m[0::2, 1::2], m[1::2, 0::2], m[1::2, 1::2] = (img[0::2, 0::2, 0], img[0::2, 1::2, 1],
                                                                      img[1::2, 0::2, 1], img[1::2, 1::2, 2])
        m *= levels[k] if levels else level
        g = 7.5 / 4095
        e = rng.poisson(np.maximum(m, 0) / g) * g + rng.normal(0, 3.5 / 4095, m.shape)
        u16 = (np.clip(np.round(np.clip(e, 0, 1) * 4095) * 16, 0, 65535)).astype(np.uint16)
        frames.append(IB.Frame.from_mosaic(u16, "RGGB", f"f{k}"))
        Hs.append(Hm)
    return truth, frames, Hs


@check("night burst: frames lined up to a tenth of a pixel, noise falls with more shots, 2x adds real detail")
def _():
    import ir_burst as IB
    sw, sh, level = 480, 320, 0.08
    truth, frames, Hs = _burst(8, sw, sh, level)
    ref_t = IB._tone(frames[0].grey, frames[0].level)
    pts = np.array([[40, 40, 1], [sw - 40, 40, 1], [sw / 2, sh / 2, 1], [40, sh - 40, 1], [sw - 40, sh - 40, 1]]).T
    worst = 0.0
    for k in range(1, 8):
        Hh, cc = IB.align(ref_t, IB._tone(frames[k].grey, frames[k].level))
        assert Hh is not None, cc
        a = IB._to_full(Hh) @ pts
        b = Hs[k] @ pts
        worst = max(worst, float(np.abs(a[:2] / a[2] - b[:2] / b[2]).max()))
    assert worst < 0.2, worst

    def psnr(a, t, b):
        a, t = a[b:-b, b:-b], t[b:-b, b:-b]
        return 10 * np.log10(t.max() ** 2 / np.mean((a - t) ** 2))

    def run(fr, size):
        cam, notes = IB.merge_frames(fr, size, finish=False)
        ri = int(notes[0].split(": ")[1][1:])
        return cam, _burst_render(truth, Hs[ri], sw, sh, size) * level
    single = psnr(frames[0].demosaic(), _burst_render(truth, Hs[0], sw, sh) * level, 16)
    m2 = psnr(*run(frames[:2], 1.0), 16)
    m8 = psnr(*run(frames, 1.0), 16)
    assert m2 > single + 1.0 and m8 > m2 + 2.0, (single, m2, m8)
    cam2, t2 = run(frames, 2.0)
    m1, _ = IB.merge_frames(frames, 1.0, finish=False)
    up = cv2.resize(m1, (t2.shape[1], t2.shape[0]), interpolation=cv2.INTER_CUBIC)
    dz, enl = psnr(cam2, t2, 32), psnr(up, t2, 32)
    assert cam2.shape[:2] == (2 * sh, 2 * sw) and dz > enl + 0.2, (dz, enl)
    return (f"line-up within {worst:.2f} px; vs a clean scene: 1 shot {single:.1f} dB, 2 shots {m2:.1f}, "
            f"8 shots {m8:.1f}; 2x drizzle {dz:.1f} dB against {enl:.1f} for the same-size merge enlarged")


@check("night burst: shots at other ISO / shutter count by their noise, clipped highlights are left out")
def _():
    import ir_burst as IB
    sw, sh = 480, 320

    def score(levels, weight=True):
        IB.NOISE_WEIGHT = weight
        try:
            truth, frames, Hs = _burst(len(levels), sw, sh, levels=levels)
            cam, notes = IB.merge_frames(frames, 1.0, finish=False)
        finally:
            IB.NOISE_WEIGHT = True
        ri = int(notes[0].split(": ")[1][1:].split()[0])
        t = _burst_render(truth, Hs[ri], sw, sh) * levels[ri]
        a, t = cam[16:-16, 16:-16], t[16:-16, 16:-16]
        return 10 * np.log10(t.max() ** 2 / np.mean((a - t) ** 2)), ri, a, t
    lv = [0.08, 0.08, 0.08, 0.02, 0.02]                  # two shots 2 stops darker (auto ISO)
    w, ri, _, _ = score(lv)
    p, _, _, _ = score(lv, False)
    assert ri <= 2, f"a dark, noisy shot became the reference ({ri})"
    assert w > p + 0.3, (w, p)
    _, ri2, a, t = score([0.08, 0.08, 0.08, 1.6])        # one shot 4 stops brighter, highlights clipped
    hi = t.max(2) > 0.6 * 0.08
    err = float(np.abs(a - t)[hi].mean()) / 0.08
    assert ri2 != 3 and err < 0.15, (ri2, err)
    return (f"two darker shots: {w:.1f} dB weighted by noise against {p:.1f} dB counted equally; "
            f"clipped brighter shot: highlights within {err * 100:.0f}% (it isn't the reference)")


@check("night burst: shots of two different scenes are merged separately")
def _():
    import ir_burst as IB
    _, a, _ = _burst(3, seed=1)
    _, b0, _ = _burst(2, seed=7)
    b = [IB.Frame.from_mosaic(np.ascontiguousarray(f.u16[::-1, ::-1]), "RGGB", f"other{k}")   # another view
         for k, f in enumerate(b0)]
    groups, left = IB.group_frames(a + b)
    sizes = sorted(len(g) for g in groups)
    assert sizes == [2, 3] and not left, (sizes, [f.name for f in left])
    assert all(len({f.name[0] for f in g}) == 1 for g in groups)
    return "3 + 2 shots split into their two scenes"


@check("night burst: moving things don't ghost, a shot of another scene is left out, a finished photo comes out")
def _():
    import ir_burst as IB
    sw, sh = 480, 320
    truth, frames, Hs = _burst(6, sw, sh, mover=True)
    band = (slice(int(sh * 0.08), int(sh * 0.1) + 30), slice(int(sw * 0.1), int(sw * 0.1) + 6 * 9 + 30))
    errs = {}
    for motion in (False, True):
        cam, notes = IB.merge_frames(frames, 1.0, motion=motion, finish=False)
        ri = int(notes[0].split(": ")[1][1:])
        errs[motion] = float(np.abs(cam[band] - frames[ri].demosaic()[band]).mean())
    assert errs[True] < 0.5 * errs[False], errs
    # a frame of something else entirely is left out, not merged
    other = IB.Frame.from_mosaic((np.random.default_rng(9).random((sh, sw)) * 3000).astype(np.uint16), "RGGB", "junk")

    class Info:                                    # colour fields of a typical camera (no matrix)
        camera_whitebalance = np.array([2.0, 1.0, 1.5, 1.0])
        daylight_whitebalance = np.array([2.0, 1.0, 1.5, 1.0])
        rgb_xyz_matrix = np.zeros((4, 3))

        class sizes:
            flip = 0
    for f in frames:
        f.info = Info()
    out, notes = IB.merge_frames(frames[:3] + [other], 1.5, noise="Light")
    assert any("junk: left out" in n for n in notes), notes
    assert out.dtype == np.uint16 and out.shape[2] == 3 and abs(out.shape[1] - 1.5 * sw + 30) <= 2, out.shape
    return f"ghosting {errs[False]:.4f} -> {errs[True]:.4f} away from the sharpest shot; finished {out.shape[1]}x{out.shape[0]}"


@check("noise: 'High quality' option (non-local means) is passed to cleaning and cleans better; big images in bands")
def _():
    import ir_hotpixel_fix as H
    from unveil import cleaner_logic as L
    s = dict(L.DEFAULTS, input="in", output="out", map="m.npz", noise="High quality (slower)")
    a = L.build_args(s)
    argv = a if isinstance(a, list) else None
    if argv is not None:
        assert "--nr-method" in argv and argv[argv.index("--nr-method") + 1] == "nlm", argv
    else:                                          # parsed options
        assert a.nr_method == "nlm", a
        assert L.build_args(dict(s, noise="Normal")).nr_method == "pyramid"
    clean = cv2.GaussianBlur(scene(400, 300, 5).astype(np.float32) / 255, (0, 0), 2.5)
    noisy = np.clip(clean + np.random.default_rng(1).normal(0, 0.05, clean.shape), 0, 1)
    u = (noisy * 65535).astype(np.uint16)

    def err(x):
        return float(np.sqrt(np.mean((x.astype(np.float32) / 65535 - clean) ** 2)))
    e0, e1, e2 = err(u), err(H.denoise(u, 1.0, 1.0)), err(H.denoise_hq(u, 1.0, 1.0))
    assert e2 < e0 * 0.85 and e2 < e1, (e0, e1, e2)
    tall = (np.random.default_rng(2).random((2000, 300, 3)) * 65535).astype(np.uint16)
    f = lambda z: cv2.GaussianBlur(z, (0, 0), 2)     # noqa: E731
    assert np.array_equal(H.in_bands(f, tall, rows=600), f(tall))
    return f"error {e0:.4f} -> {e1:.4f} (Normal) / {e2:.4f} (High quality)"


@check("strong colours: RAW development and mixes keep a sky's gradient; ordinary colours and old edits don't change")
def _():
    import ir_hotpixel_fix as H

    class Raw:                                     # a camera matrix that sends saturated colours outside sRGB
        camera_whitebalance = np.array([1.0, 1.0, 1.0, 1.0])
        daylight_whitebalance = np.array([1.0, 1.0, 1.0, 1.0])
        rgb_xyz_matrix = np.vstack([np.linalg.inv(np.array([[1.8, -0.6, -0.2], [-0.3, 1.6, -0.3], [0.0, -0.7, 1.7]]))
                                    @ np.linalg.inv(H._XYZ_SRGB), np.zeros(3)])

        class sizes:
            flip = 0
    t = np.linspace(0, 1, 400, dtype=np.float32)
    sky = np.stack([0.5 + 0 * t, 0.3 - 0.1 * t, 0.10 - 0.09 * t], -1)[None].repeat(4, 0)
    cam = (sky * 65535).astype(np.uint16)
    hard = H.finish_camera_rgb(cam, Raw, 16)
    soft = H.finish_camera_rgb(cam, Raw, 16, soft_gamut=True)
    flat = [int((x[0, :, 2] == 0).sum()) for x in (hard, soft)]
    assert flat[0] > 200 and flat[1] == 0, flat
    assert (np.diff(soft[0, :, 2].astype(int)) <= 0).all(), "still darkens steadily"
    assert np.array_equal(hard[..., 0], soft[..., 0]), "the strongest channel stays"
    plain = np.random.default_rng(0).uniform(0.3, 1.0, (50, 60, 3)).astype(np.float32)
    assert np.array_equal(H.compress_gamut(plain.copy()), plain), "ordinary colours untouched"
    black = np.zeros((3, 3, 3), np.float32) - 0.1
    assert np.isfinite(H.compress_gamut(black)).all()

    rows = [[-60, -40, 200], [0, 100, 0], [100, 0, 0]]
    img = np.stack([0.5 + 0.4 * t, 0.5 + 0 * t, 0.4 - 0.2 * t], -1)[None].astype(np.float32)
    a, b = C.op_mixer(img.copy(), rows), C.op_mixer(img.copy(), rows, soft=True)
    assert (a[0, :, 0] == 0).sum() > 100 and (b[0, :, 0] == 0).sum() == 0
    assert np.array_equal(C.op_mixer(img.copy(), C.SWAP_RB), C.op_mixer(img.copy(), C.SWAP_RB, soft=True))
    # an edit saved before 1.7.5 has no value for it: as before
    assert C.merge_params({"temp": 10})["gamut"] == "clip"
    st = C.build_steps({"mixer": rows, "gamut": "soft"})
    assert [s["soft"] for s in st if s["op"] == "mixer"] == [True]
    from unveil import library as LB
    assert LB.gamut_for("720") == LB.gamut_for(None) == "soft" and LB.gamut_for("blueir") == "clip"
    return f"cut-off sky pixels {flat[0]} -> {flat[1]} of 400"


@check("white balance: Temperature / Tint to 200; up to 100 as before")
def _():
    for v in range(-100, 101, 10):
        g = C.wb_gains({"temp": v, "tint": v})
        old = [2 ** (0.6 * v / 100), 2 ** (-0.6 * v / 100), 2 ** (-0.6 * v / 100)]
        assert np.allclose(g, old, rtol=1e-12), (v, g, old)
    s = [C.wb_stops(v) for v in range(-200, 201)]
    assert (np.diff(s) > 0).all() and abs(s[-1] - 3) < 1e-9 and abs(s[0] + 3) < 1e-9
    assert abs((C.wb_stops(100.1) - C.wb_stops(99.9)) / 0.2 - 0.006) < 1e-4, "no jump at 100"


@check("white balance: Temperature / Tint follow the colours after a swap; the photo doesn't change")
def _():
    rng = np.random.default_rng(3)
    swaps = {(2, 1, 0): C.SWAP_RB, (1, 0, 2): [[0, 100, 0], [100, 0, 0], [0, 0, 100]],
             (0, 2, 1): [[100, 0, 0], [0, 0, 100], [0, 100, 0]], (1, 2, 0): [[0, 100, 0], [0, 0, 100], [100, 0, 0]],
             (2, 0, 1): [[0, 0, 100], [100, 0, 0], [0, 100, 0]]}
    for v in (-200, -150, -100, -40, 0, 7, 100, 101, 200):
        assert abs(C.wb_slider(C.wb_stops(v)) - v) < 1e-6, v
    # an edit from before has no axes: exactly the same white balance
    old = {"wb": [0.7, 1, 1.4], "temp": 60, "tint": -30, "mixer": C.SWAP_RB}
    assert np.allclose(C.wb_gains(C.merge_params(old)), np.array(old["wb"]) * 2 ** (0.6 * np.array([.6, .3, -.6])))
    for want, m in swaps.items():
        p = C.merge_params({"mixer": m})
        assert C.seen_channels(p) == list(want) and C.seen_channels({}, [{"op": "mixer", "rows": m}]) == list(want)
        for _i in range(20):
            p = C.merge_params({"wb": rng.uniform(0.4, 2.5, 3).tolist(), "temp": float(rng.uniform(-200, 200)),
                                "tint": float(rng.uniform(-200, 200)), "mixer": m})
            g, first = C.wb_gains(p), (p["temp"], p["tint"])
            assert C.follow_swap(p) and np.allclose(C.wb_gains(p), g), "the swap changed the white balance"
            assert not C.follow_swap(p), "only once"
            assert max(abs(p["temp"]), abs(p["tint"])) <= 200
            if want == (2, 1, 0):
                assert np.allclose((p["temp"], p["tint"]), (-first[0], first[1]))
            p["mixer"] = C.default_params()["mixer"]
            assert C.follow_swap(p) and np.allclose(C.wb_gains(p), g), "nor did taking it off"
        # warmer is warmer and magenta is magenta in the photo you see
        grey = np.full((4, 4, 3), 0.4, np.float32)
        for key, up, down in (("temp", 0, 2), ("tint", 0, 1)):
            p = C.merge_params({"mixer": m})
            C.follow_swap(p)
            p[key] = 60
            out = C.run_steps(grey.copy(), C.build_steps(p), {})[0, 0]
            assert out[up] > out[down] + 0.02, (want, key, out)
    assert C.seen_channels({"mono": True}) is None
    assert C.seen_channels({"mixer": [[40, 40, 20]] * 3}) == [0, 1, 2]
    assert C.seen_channels({"mixer": C.SWAP_RB, "swap_amount": 40}) == [0, 1, 2]
    aero = next(p for p in C.BUILTIN_PRESETS if p["name"].startswith("Aerochrome by white balance"))
    p, steps, _n = C.lift_to_params(aero["steps"], None)
    assert C.seen_channels(p, steps) == [2, 1, 0], "a look that swaps in its own step"


@check("Develop: a swap turns the Temperature reading over, not the photo; undo brings it back")
def _():
    from PySide6 import QtWidgets
    from unveil import develop_store as DS
    from unveil import develop_tab as DV
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    class Main(QtWidgets.QWidget):
        def status_text(self):
            return ""
    f = TMP / "swap_axes.tif"
    cv2.imwrite(str(f), scene(300, 200)[..., ::-1])
    dv = DV.DevelopTab(Main())
    try:
        dv.load(f)
        t0 = time.time()
        while (dv.loading or dv.src is None) and time.time() - t0 < 20:
            app.processEvents()
            time.sleep(0.01)
        dv._slider_moved("temp", 50, False)
        dv._commit_edit()
        g = C.wb_gains(dv.params)
        dv.set_mixer(C.SWAP_RB, "Red <> Blue")
        dv._commit_edit()
        assert abs(dv.params["temp"] + 50) < 1e-6 and np.allclose(C.wb_gains(dv.params), g)
        assert abs(dv.sliders["temp"].value() + 50) < 1e-6, dv.sliders["temp"].value()
        dv.undo()
        assert dv.params["temp"] == 50 and dv.params["wb_axes"] == [0, 1, 2]
        # the same with a look that swaps in a step of its own
        dv.apply_preset(next(p["name"] for p in C.BUILTIN_PRESETS if p["name"].startswith("Aerochrome by white")))
        assert dv.params["wb_axes"] == [2, 1, 0] and np.allclose(C.wb_gains(dv.params), g)
    finally:
        DS.forget(f)
        dv.close()


@check("own filter white balance: measured from the sensor, upright or turned; bad areas refused")
def _():
    import ir_hotpixel_fix as H
    gains = np.array([0.31, 1.0, 2.07])

    class Raw:
        color_desc, white_level = b"RGBG", 16383
        black_level_per_channel = [512, 510, 514, 511]

        def __init__(self, flip):
            h, w = 400, 600
            cols = np.tile(np.array([[0, 1], [3, 2]], np.uint8), (h // 2, w // 2))
            up = np.full((h, w) if flip in (0, 3) else (w, h), 0.02, np.float32)
            H_, W = up.shape
            up[int(.2 * H_):int(.4 * H_), int(.6 * W):int(.9 * W)] = 0.3          # the card, on the upright photo
            up[int(.7 * H_):, :int(.3 * W)] = 9                                   # clipped
            up[int(.7 * H_):, int(.7 * W):] = 0                                   # black
            card = {0: up, 3: up[::-1, ::-1], 5: np.rot90(up, -1), 6: np.rot90(up, 1)}[flip]
            mul = np.array([1 / gains[0], 1, 1 / gains[2], 1])[cols]
            mul = np.where(card == np.float32(0.02), 1.0, mul)                    # around the card: another colour
            v = card * mul * 4000 + np.array(self.black_level_per_channel)[cols]
            self.raw_image_visible = np.clip(v + np.random.default_rng(0).normal(0, 3, v.shape), 0, 16383).astype(np.uint16)
            self.raw_colors_visible = cols
            self.sizes = type("S", (), {"flip": flip})
    real = H.RawFrame
    try:
        for flip in (0, 3, 5, 6):
            H.RawFrame = lambda p, flip=flip: type("F", (), {"raw": Raw(flip), "close": lambda self: None})()
            assert np.allclose(C.measure_raw_wb("x.CR3", 0.75, 0.3), gains, rtol=0.01), flip
            for u, v, why in ((0.1, 0.9, "too bright"), (0.9, 0.9, "too dark")):
                try:
                    C.measure_raw_wb("x.CR3", u, v)
                except ValueError as e:
                    assert why in str(e), (flip, e)
                else:
                    raise AssertionError((flip, why))
    finally:
        H.RawFrame = real


@check("own filter white balance: per camera and filter; measuring again leaves old edits alone")
def _():
    from unveil import batch as BT
    from unveil import core
    from unveil import library as LB
    store = LB.filter_wb()
    real = LB.camera_of
    LB.camera_of = lambda p: "Cam B" if "b_" in Path(p).name else "Cam A"
    a, b = TMP / "a_1.NEF", TMP / "b_1.NEF"
    try:
        builtin = LB.FILTERS["590"][1]
        assert LB.wb_for(a, "590") == builtin
        n1 = store.add("Cam A", "590", (0.31, 1, 2.07), a)
        assert LB.wb_for(a, "590") == n1 and LB.wb_for(b, "590") == builtin and LB.wb_for(a, "720") != n1
        assert LB.wb_for(a.with_suffix(".JPG"), "590") == builtin
        s = BT.settings_for(a, None, {"params": {}, "raw_wb": "As shot (camera)"}, BT.CURRENT_ALL, "590")
        assert s["raw_wb"] == n1
        args = core.L.build_args(dict(core.L.DEFAULTS, raw_wb=n1, input="i", output="o"), set_global=False)
        import ir_hotpixel_fix as H
        assert np.allclose(H.parse_raw_wb(args.raw_wb), (0.31, 1, 2.07))
        n2 = store.add("Cam A", "590", (0.47, 1, 1.58), a)
        assert n2 != n1 and LB.wb_for(a, "590") == n2
        assert n1 not in LB.wb_choices() and n1 in LB.wb_choices(n1) and n2 in LB.wb_choices()
        assert core.RAW_WB_CHOICES[n1].startswith("0.31"), "an edit made with the first one keeps it"
        for n in (n1, n2):                                     # after a restart
            core.RAW_WB_CHOICES.pop(n)
        again = LB.FilterWB(store.path)
        assert again.current("Cam A", "590") == n2 and core.RAW_WB_CHOICES[n1].startswith("0.31")
        store.forget("Cam A", "590")
        assert LB.wb_for(a, "590") == builtin and n2 in core.RAW_WB_CHOICES
        bad = TMP / "bad_wb.json"
        bad.write_text('{"saved": [{"name": "x"}, 3, {"name":"y","camera":"c","filter":"590","gains":[0,1,2]}]}')
        assert LB.FilterWB(bad).saved == []
    finally:
        LB.camera_of = real
        for e in store.saved:
            core.RAW_WB_CHOICES.pop(e["name"], None)
        store.saved = []
        store.path.unlink(missing_ok=True)


@check("lens correction: a point on the corrected photo goes back to where it was")
def _():
    import ir_lens as L
    ln = {"model": "t", "crop": 1.0, "aspect": 1.5, "tca": [], "vig": [],
          "dist": []}
    c = L.Correction(ln, 1.0, 24)
    c.dist = {"model": "ptlens", "a": 0.02, "b": -0.06, "c": 0.01}
    assert c.has_geometry()
    for x, y in ((10, 20), (3000, 2000), (5900, 100), (2999.5, 1999.5)):
        assert np.allclose(c.unmap_point(*c.map_point(x, y, 6000, 4000), 6000, 4000), (x, y), atol=0.01)


def _drag(w, x0, xs, y=None):
    """Press at x0, move over xs and let go, with real mouse events."""
    from PySide6 import QtCore, QtTest, QtWidgets
    y = w.height() // 2 if y is None else y
    left, P = QtCore.Qt.LeftButton, lambda x: QtCore.QPoint(int(round(x)), y)
    QtTest.QTest.mousePress(w, left, pos=P(x0))
    for x in xs:
        QtTest.QTest.mouseMove(w, P(x))
        QtWidgets.QApplication.processEvents()
    QtTest.QTest.mouseRelease(w, left, pos=P(xs[-1]))


@check("sliders and the before / after divider can be dragged with the mouse")
def _():
    from PySide6 import QtWidgets
    from unveil import widgets as UW
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    box = QtWidgets.QWidget()
    row = UW.SliderRow(QtWidgets.QGridLayout(box), "Exposure", -3, 3, 0.0, "{:+.2f} EV", 0.0)
    box.resize(300, 60)
    box.show()
    app.processEvents()
    moved, done = [], []
    row.moved.connect(moved.append)
    row.done.connect(done.append)
    s = row.slider
    _drag(s, s._x(0), (180, 210, 240))
    want = s._value_at(240) / 100
    assert abs(row.value() - want) < 0.02 and want > 1, (row.value(), want)
    assert len(moved) >= 3 and done == [row.value()] and not s.isSliderDown(), (moved, done)
    box.close()

    cv = UW.PhotoCanvas()
    cv.resize(600, 400)
    cv.show()
    cv.set_photo_size(600, 400)
    cv.img = cv.before = UW.np_to_qimage(scene(600, 400))
    cv.update()
    app.processEvents()
    x = cv.divider_x()
    _drag(cv, x, (x - 40, x - 100, x - 150), y=30)
    assert abs(cv.divider_x() - (x - 150)) < 3 and cv._divider_grab is None, (x, cv.divider_x())
    here = cv.divider
    _drag(cv, 100, (140,), y=300)
    assert cv.divider == here, "let go of it"
    cv.close()


@check("Develop: in a half-width window the settings can still be made wider and narrower")
def _():
    from PySide6 import QtWidgets
    from unveil import develop_tab as DV
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    class Main(QtWidgets.QWidget):
        def status_text(self):
            return ""
    dv = DV.DevelopTab(Main())
    try:
        dv.show()
        for w in (1500, 960, 768):
            dv.resize(w, 700)
            for _i in range(5):
                app.processEvents()
            got = []
            for right in (0, w):
                dv.splitter.setSizes([w - right, right])
                app.processEvents()
                got.append(dv.splitter.sizes()[1])
            assert dv.width() == w and got[1] - got[0] >= 100, (w, dv.width(), got)
            # nothing below the photo is cut off or on top of something else
            bar = dv.zoom_lbl.parentWidget()
            kids = [c for c in bar.findChildren(QtWidgets.QWidget) if c.parentWidget() is bar and c.isVisible()]
            assert len(kids) >= 7
            for i, a in enumerate(kids):
                assert bar.rect().contains(a.geometry()), (w, a.geometry(), bar.rect())
                assert not any(a.geometry().intersects(b.geometry()) for b in kids[i + 1:])
        for k, area in dv.page_areas.items():
            dv.show_tool(k)
            app.processEvents()
            assert area.viewport().width() >= area.widget().minimumSizeHint().width(), k
    finally:
        dv.close()


@check("Develop: a message on the photo says when its RAW white balance has changed")
def _():
    from PySide6 import QtWidgets
    from unveil import develop_store as DS
    from unveil import develop_tab as DV
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    class Main(QtWidgets.QWidget):
        def status_text(self):
            return ""
    f, f2 = TMP / "toast.NEF", TMP / "toast2.NEF"
    for x in (f, f2):
        x.write_bytes(b"x" * 100)
    fail = []

    def fake(path, mp=None, raw_wb="as-shot", headroom=1.0, soft_gamut=False, **k):
        if fail:
            raise ValueError("broken")
        return (scene(300, 200).astype(np.uint16) * 60), {"path": str(path), "name": Path(path).name, "kind": "raw",
                                                          "headroom": headroom, "soft_gamut": soft_gamut}
    real, C.load_photo = C.load_photo, fake
    dv = DV.DevelopTab(Main())

    def wait():
        t0 = time.time()
        while dv.loading and time.time() - t0 < 20:
            app.processEvents()
            time.sleep(0.01)
        assert not dv.loading

    def shown():
        return dv.toast.title.text() if not dv.toast.isHidden() else None
    try:
        dv.show()
        dv.load(f)
        wait()
        assert shown() is None, "opening a photo says nothing"
        dv.rawwb_box.setCurrentText("Auto (each photo)")
        dv._raw_wb_changed()
        assert shown().startswith("Changing") and not dv.toast.timer.isActive()
        wait()
        assert shown() == "White balance changed" and "Auto" in dv.toast.text.text() and dv.toast.timer.isActive()
        for w in (900, 700):
            dv.resize(w, 600)
            app.processEvents()
            assert dv.canvas.rect().contains(dv.toast.geometry()), (w, dv.toast.geometry(), dv.canvas.rect())
        _drag(dv.toast, 20, (20,))
        assert shown() is None, "a click closes it"
        dv._commit_edit()
        dv.undo()
        wait()
        assert shown() == "White balance changed" and "As shot" in dv.toast.text.text(), dv.toast.text.text()
        dv.load(f2)
        assert shown() is None
        wait()
        assert shown() is None, "nor does the next photo"
        dv.toggle_filter_pick()
        assert shown() == "Choose the filter first" and not dv.canvas.picking
        fail.append(1)
        dv._raw_wb_changed()
        wait()
        assert shown() is None, "it never says changed when developing failed"
    finally:
        C.load_photo = real
        DS.forget(f)
        DS.forget(f2)
        dv.close()


@check("Clean and Combine: strong colours keep gradients, except NDVI tags and sets queued before")
def _():
    from unveil import combine as CB
    from unveil import core
    from unveil import library as LB
    import ir_burst as IB
    L = core.L
    s = dict(L.DEFAULTS, input="i", output="o")
    assert L.build_args(s, set_global=False).soft_gamut
    assert L.make_job(s)["settings"]["soft_gamut"] is True
    assert not L.build_args(dict(s, soft_gamut=False), set_global=False).soft_gamut
    old = L.make_job(s)["settings"]
    old.pop("soft_gamut")
    assert not L.build_args(old, set_global=False).soft_gamut, "a set queued before is cleaned as it was set up"
    a, b = TMP / "cg_1.NEF", TMP / "cg_2.NEF"
    calls = []
    real, burst = C.load_photo, IB.merge
    try:
        def fake(path, mp=None, raw_wb="as-shot", denoise=True, soft_gamut=False, **k):
            calls.append(soft_gamut)
            return scene(300, 200), {}
        C.load_photo = fake
        IB.merge = lambda *x, **k: calls.append(k["soft_gamut"])
        CB.hdr_run([a, b], do_align=False)
        CB.run("IR + visible colour blend", {"ir": a, "vis": b}, do_align=False)
        CB.burst_run([a, b])
        assert calls == [True] * 5, calls
        LB.tags().set([b], "blueir")
        calls.clear()
        CB.hdr_run([a, b], do_align=False)
        CB.burst_run([a, b])
        assert calls == [False] * 3, calls
    finally:
        C.load_photo, IB.merge = real, burst
        LB.tags().set([b], "")


def _fake_raw(flip=0, w=1240, h=840):
    """A stand-in for ir_hotpixel_fix.RawFrame: a smooth coloured scene on a GRBG sensor."""
    class Raw:
        color_desc, white_level = b"RGBG", 16383
        black_level_per_channel = [512, 510, 514, 511]
        camera_whitebalance = np.array([2.0, 1.0, 1.5, 1.0])
        daylight_whitebalance = np.array([2.0, 1.0, 1.5, 1.0])
        rgb_xyz_matrix = np.array([[0.9, -0.3, -0.1], [-0.4, 1.2, 0.2], [-0.1, 0.2, 0.6], [0, 0, 0]])

        def __init__(self):
            y, x = np.mgrid[0:h, 0:w].astype(np.float32)
            x, y = x / w, y / h
            img = np.dstack([0.1 + 0.3 * x, 0.15 + 0.25 * y, 0.3 - 0.2 * x * y])
            # (a soft edge: auto levels would take its limits from the pixels along a hard one)
            soft = 1 / (1 + np.exp(-40 * (x - 0.6))) / (1 + np.exp(40 * (y - 0.4)))
            img += soft[..., None] * (np.array([0.08, 0.2, 0.3], np.float32) - img)
            cols = np.tile(np.array([[1, 0], [2, 3]]), (h // 2, w // 2))
            v = np.take_along_axis(img, np.array([0, 1, 2, 1])[cols][..., None], 2)[..., 0]
            self.raw_image_visible = (v * 12000 + np.array(self.black_level_per_channel)[cols]).astype(np.uint16)
            self.raw_colors_visible = cols
            self.sizes = type("S", (), {"flip": flip})
    raw = Raw()

    class Frame:
        bayer, key = True, "fake"
        mosaic, black, white = raw.raw_image_visible, 512.0, 16383.0

        def __init__(self, _path=None):
            self.raw = raw

        def close(self):
            pass
    return Frame


@check("infrared thumbnails: same colours as the full photo, with crop, tilt and looks")
def _():
    import ir_hotpixel_fix as H
    from unveil import batch as BT
    from unveil import ir_thumbs as IT
    assert all(n in IT._PRESETS for n in IT.QUICK_LOOKS.values())
    f = TMP / "small.NEF"
    f.write_bytes(b"x")
    swap = IT._PRESETS[IT.SWAP]["params"]
    real, clean = H.RawFrame, C.clean_raw_frame
    C.clean_raw_frame = lambda *a: 0
    worst = 0.0
    try:
        for flip in (0, 3, 5, 6):
            H.RawFrame = _fake_raw(flip)
            full, _i = C.load_photo(f, headroom=C.RAW_HEADROOM, denoise=False)
            small, w, h = IT.small_raw(f, "as-shot", 200)
            assert (w, h) == (full.shape[1], full.shape[0]), (flip, w, h, full.shape)
            assert 200 <= max(small.shape[:2]) < 420 and (small.shape[1] > small.shape[0]) == (w > h)
            for p in ({}, swap, dict(swap, crop=[0.1, 0.1, 0.6, 0.7], angle=4, exposure=0.5, persp_v=8),
                      {"spots_ref": [w, h], "saturation": 30, "gamut": "soft"}):
                s = {"params": p, "raw_wb": "As shot (camera)"}
                a = IT.draw(f, s, 200).astype(np.float32)
                b = BT.render(full if p.get("gamut") != "soft" else
                              C.load_photo(f, headroom=C.RAW_HEADROOM, denoise=False, soft_gamut=True)[0],
                              C.merge_params(p), [], f, C.RAW_HEADROOM)
                assert abs(a.shape[1] / a.shape[0] - b.shape[1] / b.shape[0]) < 0.02, (flip, p, a.shape, b.shape)
                b = cv2.resize(np.clip(b, 0, 1).astype(np.float32), a.shape[1::-1], interpolation=cv2.INTER_AREA) * 255
                worst = max(worst, float(np.abs(a - b).mean()))
                assert np.abs(a - b).mean() < 1.0, (flip, p, np.abs(a - b).mean())
        # an ordinary photo: the same, and never enlarged
        j = TMP / "small.jpg"
        cv2.imwrite(str(j), scene(640, 420))
        got = IT.draw(j, {"params": {"exposure": 1.0}}, 200)
        assert max(got.shape[:2]) == 200 and got.mean() > IT.draw(j, {"params": {}}, 200).mean() + 5
    finally:
        H.RawFrame, C.clean_raw_frame = real, clean
    return f"largest mean difference {worst:.2f} of 255"


@check("infrared thumbnails: an edit, else the filter's quick look, else the camera's picture")
def _():
    from unveil import core
    from unveil import develop_store as DS
    from unveil import ir_thumbs as IT
    from unveil import library as LB
    raw, jpg = TMP / "rec.NEF", TMP / "rec.JPG"
    for x in (raw, jpg):
        x.write_bytes(b"x")
    try:
        assert IT.recipe(raw) is None
        LB.tags().set([raw, jpg], "720")
        src, s = IT.recipe(raw)
        assert src == str(raw) and s["raw_wb"] == "Hoya R72 infrared" and s["params"]["mixer"] == C.SWAP_RB
        assert IT.recipe(jpg) is None, "a tagged JPEG may be a finished picture"
        for t in ("full", "vis", "none", "ha"):
            LB.tags().set([raw], t)
            assert IT.recipe(raw) is None, t
        LB.tags().set([raw], "720")
        one = IT._cache_file(IT.recipe(raw), TMP)
        DS.put(jpg, {"params": {"exposure": 1.0}})
        assert IT.recipe(raw)[1]["raw_wb"] and IT.recipe(raw, [jpg])[0] == str(jpg), "an edit on the twin counts"
        DS.put(raw, {"params": {"exposure": 0.5}, "raw_wb": "As shot (camera)"})
        two = IT._cache_file(IT.recipe(raw, [jpg]), TMP)
        assert IT.recipe(raw, [jpg])[0] == str(raw) and one != two
        DS.put(raw, {"params": {"exposure": 0.6}, "raw_wb": "As shot (camera)"})
        assert IT._cache_file(IT.recipe(raw), TMP) != two
        core.save_state({"infrared_thumbs": False})
        assert IT.recipe(raw) is None
    finally:
        core.save_state({"infrared_thumbs": True})
        LB.tags().set([raw, jpg], "")
        DS.forget(raw)
        DS.forget(jpg)


@check("thumbnail loader: camera's picture first, then infrared; edits and tags replace it")
def _():
    import threading
    from PySide6 import QtWidgets
    from unveil import ir_thumbs as IT
    from unveil import review_util as RU
    from unveil import widgets as UW
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    state = {"look": 1, "fail": False}
    hold = threading.Event()
    hold.set()
    started = threading.Event()
    flat = lambda v: np.full((20, 30, 3), v, np.uint8)
    made = {}

    def draw(got, _dir):
        started.set()
        hold.wait(10)
        if state["fail"]:
            raise ValueError("broken")
        made[got[1]] = flat(100 + got[1])
        return made[got[1]]
    old = IT.recipe, IT.cached, IT.thumbnail, RU.thumbnail
    IT.recipe = lambda p, others=(): (p, state["look"]) if state["look"] else None
    IT.cached = lambda got, _dir: made.get(got[1])
    IT.thumbnail, RU.thumbnail = draw, lambda p, _dir: flat(10)
    cache = UW.ThumbCache(3)
    ld = UW.ThumbLoader(cache, 2)
    seen = []

    def ready(p, img):
        seen.append(img.pixelColor(5, 5).red())
        cache.put(p, img)
    ld.ready.connect(ready)
    ld.again.connect(lambda: ld.want("a"))
    put = ld._put

    def slow_put(stage, path, v):                               # the other worker gets a head start
        put(stage, path, v)
        if stage == 1:
            time.sleep(0.15)
    ld._put = slow_put

    def settle():
        t0 = time.time()
        while time.time() - t0 < 10:
            app.processEvents()
            if not ld.pending and not cache.stale:
                return
            time.sleep(0.005)
        raise AssertionError((ld.pending, cache.stale, seen))
    try:
        ld.want("a")
        ld.want("a")
        settle()
        assert seen == [10, 101], seen
        ld.want("a")
        assert not ld.pending, "nothing to do"
        state["look"] = 2                                       # edited: straight to the new picture
        UW.photo_hub().looksChanged.emit(["a"])
        settle()
        assert seen[2:] == [102], seen
        UW.photo_hub().looksChanged.emit(["other"])
        assert not ld.pending and not cache.stale
        # edited again while the picture is being made: the last edit wins
        hold.clear()
        started.clear()
        state["look"] = 3
        UW.photo_hub().looksChanged.emit(["a"])
        assert started.wait(5)
        state["look"] = 4
        UW.photo_hub().looksChanged.emit(None)
        hold.set()
        settle()
        assert seen[-1] == 104 and 103 not in seen, seen
        state["look"] = 0                                       # no edit or tag any more
        UW.photo_hub().looksChanged.emit(["a"])
        settle()
        assert seen[-1] == 10
        state.update(look=5, fail=True)
        UW.photo_hub().looksChanged.emit(["a"])
        settle()
        assert seen[-1] == 10, "the camera's picture if the infrared one can't be made"
    finally:
        hold.set()
        IT.recipe, IT.cached, IT.thumbnail, RU.thumbnail = old
        ld.close()


@check("compare: linked zoom across photo sizes, full size only when needed, ratings, stepping")
def _():
    from PySide6 import QtCore, QtTest, QtWidgets
    from unveil import compare as CP
    from unveil import ir_thumbs as IT
    from unveil import widgets as UW
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    sizes = {"a": (3000, 2000), "b": (1500, 1000), "c": (2000, 3000), "bad": None}
    full, rated = [], []

    def sized(p, others=(), long_side=0):
        w, h = sizes[p]
        k = 600 / max(w, h)
        return np.full((round(h * k), round(w * k), 3), 90, np.uint8), (w, h)

    def full_picture(p, others=()):
        full.append(p)
        w, h = sizes[p]
        return np.full((h - 4, w - 4, 3), 200, np.uint8)      # a few pixels off the estimate
    old = IT.sized, IT.full_picture
    IT.sized, IT.full_picture = sized, full_picture
    es = [{"path": k, "rating": 0} for k in sizes]
    K = QtCore.Qt
    v = None

    def until(what):
        t0 = time.time()
        while not what() and time.time() - t0 < 15:
            app.processEvents()
            time.sleep(0.005)
        assert what()

    def rate(entries, n):
        rated.append((entries[0]["path"], n))
        entries[0]["rating"] = n
    try:
        v = CP.Viewer(es[:3], es, rate)
        v.resize(1200, 700)
        v.show()
        a, b, c = (x.pane for x in v.cards)
        until(lambda: a.size_img and b.size_img and c.size_img)
        assert a.fit_mode and b.fit_mode and not full, "fitted photos need no full size"
        a.set_zoom(1.0)
        a.ox, a.oy = 1700.0, 900.0
        a.viewChanged.emit(False)
        near = lambda p, q: all(abs(x - y) < 0.01 for x, y in zip(p.centre(), q.centre()))
        assert near(a, b) and abs(a.zoom * 3000 - b.zoom * 1500) < 1, (a.centre(), b.centre(), b.zoom)
        until(lambda: a.full is not None and b.full is not None)
        assert a.size_img == (2996, 1996) and near(a, b) and abs(b.zoom - 2.0) < 0.02 and a.badge == ""
        # unlinked: line one up, link again: it keeps its place
        v.link_chk.setChecked(False)
        at = a.centre()
        b.ox -= 60
        b.viewChanged.emit(False)
        assert a.centre() == at
        gap = b.centre()[0] - at[0]
        assert gap < -0.03
        v.link_chk.setChecked(True)
        a.ox -= 200
        a.viewChanged.emit(False)
        assert abs(b.centre()[0] - a.centre()[0] - gap) < 0.005
        # keys: the active photo is rated, taken out; F fits all
        QtTest.QTest.keyClick(v, K.Key_Right)
        QtTest.QTest.keyClick(v, K.Key_3)
        QtTest.QTest.keyClick(v, K.Key_R)
        assert rated == [("b", 3), ("b", -1)] and es[1]["rating"] == -1
        QtTest.QTest.keyClick(v, K.Key_F)
        assert a.fit_mode and b.fit_mode and c.fit_mode
        QtTest.QTest.keyClick(v, K.Key_Delete)
        assert [x.entry["path"] for x in v.cards] == ["a", "c"]
        n = len(v.cards)
        UW.photo_hub().looksChanged.emit(["a"])                # edited meanwhile: loaded again
        until(lambda: a.full is None and len(v.cards) == n)
        QtTest.QTest.keyClick(v, K.Key_Delete)
        assert len(v.cards) == 1
        QtTest.QTest.keyClick(v, K.Key_Delete)
        assert len(v.cards) == 1, "the last one stays"
        # one photo: Left / Right go through the folder, and stop at its ends
        v.close()
        v = CP.Viewer(es[:1], es, None)
        v.show()
        QtTest.QTest.keyClick(v, K.Key_Left)
        assert v.cards[0].entry["path"] == "a"
        for want in ("b", "c"):
            QtTest.QTest.keyClick(v, K.Key_Right)
            assert v.cards[0].entry["path"] == want
            until(lambda: v.cards[0].pane.size_img == sizes[want])
        QtTest.QTest.keyClick(v, K.Key_Right)
        until(lambda: v.cards[0].pane.message.startswith("Couldn't open"))
        QtTest.QTest.keyClick(v, K.Key_Right)
        assert v.cards[0].entry["path"] == "bad"
        QtTest.QTest.keyClick(v, K.Key_Escape)
        assert v.closed
        v = None
    finally:
        IT.sized, IT.full_picture = old
        if v is not None:
            v.close()


@check("Develop: strong colours - new photos keep gradients, old edits and NDVI don't; ticking it develops again")
def _():
    from PySide6 import QtWidgets
    from unveil import develop_store as DS
    from unveil import develop_tab as DV
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    class Main(QtWidgets.QWidget):
        def status_text(self):
            return ""
    f, f2 = TMP / "gamut_new.NEF", TMP / "gamut_old.NEF"
    for x in (f, f2):
        x.write_bytes(b"x" * 100)
    calls = []

    def fake(path, mp=None, raw_wb="as-shot", headroom=1.0, soft_gamut=False, **k):
        calls.append((Path(path).name, soft_gamut))
        return (scene(300, 200).astype(np.uint16) * 60), {"path": str(path), "name": Path(path).name, "kind": "raw",
                                                          "headroom": headroom, "soft_gamut": soft_gamut}
    real, C.load_photo = C.load_photo, fake
    dv = DV.DevelopTab(Main())

    def wait():
        t0 = time.time()
        while dv.loading and time.time() - t0 < 20:
            app.processEvents()
            time.sleep(0.01)
        assert not dv.loading
    try:
        dv.load(f)
        wait()
        assert calls[-1] == (f.name, True) and dv.gamut_chk.isChecked(), calls
        dv.gamut_chk.click()
        wait()
        assert calls[-1] == (f.name, False), calls
        dv.gamut_chk.click()
        wait()
        assert calls[-1] == (f.name, True), calls
        dv.apply_preset(next(p["name"] for p in C.BUILTIN_PRESETS if p["name"].startswith("Red/blue swap")))
        assert dv._soft_gamut(), "a look leaves the choice alone"
        dv.apply_preset(next(p["name"] for p in C.BUILTIN_PRESETS if p["name"].startswith("NDVI")))
        wait()
        assert calls[-1] == (f.name, False), calls
        old = dv._snapshot()
        old["params"].pop("gamut")
        DS.put(f2, old)
        assert not dv._predict_gamut(f2)
        dv.load(f2)
        wait()
        assert calls[-1] == (f2.name, False) and not dv.gamut_chk.isChecked(), calls
        dv.load(f)
        wait()
        assert calls[-1] == (f.name, False), "its own edit came back"
        # a look applied while the file is still being decoded
        DS.forget(f2)
        dv.reset_all()
        dv.load(f2)
        dv.params["gamut"] = "clip"
        wait()
        t0 = time.time()
        while calls[-1] != (f2.name, False) and time.time() - t0 < 20:
            app.processEvents()
            time.sleep(0.01)
        wait()
        assert calls[-2:] == [(f2.name, True), (f2.name, False)], calls
    finally:
        C.load_photo = real
        DS.forget(f)
        DS.forget(f2)
        dv.close()
    return f"{len(calls)} developments"


@check("hot-pixel engine: fingerprint and cleaning history")
def _():
    f = TMP / "fp.NEF"
    f.write_bytes(os.urandom(100000))
    assert H.fingerprint(f) == H.fingerprint(f)
    h = H.History(TMP / "hist")
    (TMP / "hist").mkdir(exist_ok=True)
    (TMP / "hist" / "fp_clean.dng").write_bytes(b"y")
    h.record(f, TMP / "hist" / "fp_clean.dng")
    assert h.is_done(f, ".dng") and [p.name for p in H.History(TMP / "hist").outputs_of(f)] == ["fp_clean.dng"]


def _hot_scene(size=0.9, blue=0.3, green=0.15, h=400, w=600, seed=3):
    """A plain sky-like photo (with some darker trees) and the same with a hotspot, uint16."""
    import ir_lens as L
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    lin = (0.30 + 0.10 * yy / h + 0.05 * xx / w)[..., None] * np.array([1.0, 0.8, 0.7], np.float32)
    lin[300:, 60:200] *= 0.3
    lin = lin * (1 + 0.01 * rng.standard_normal(lin.shape).astype(np.float32))
    m = L.hotspot_map(w, h, {"hot_size": 100 * size, "hot_blue": 100 * blue, "hot_green": 100 * green})
    hot = lin if m is None else lin * cv2.resize(m, (w, h), interpolation=cv2.INTER_CUBIC)
    return tuple((C.to_gamma(np.clip(a, 0, 1)) * 65535 + 0.5).astype(np.uint16) for a in (lin, hot))


@check("infrared hotspot: found in the photo, removed, and left alone where there is none")
def _():
    import ir_lens as L
    for size, blue, green in ((0.9, 0.30, 0.15), (1.2, 0.40, 0.18), (0.6, 0.18, 0.08)):
        clean, hot = _hot_scene(size, blue, green)
        for turn in (0, 1):
            a, b = (np.ascontiguousarray(np.rot90(x, turn)) for x in (clean, hot))
            got = L.find_hotspot(b)
            assert got and got["even"], (size, got)
            assert abs(got["blue"] - 100 * blue) <= 4 and abs(got["green"] - 100 * green) <= 4 \
                and abs(got["size"] - 100 * size) <= 20, (size, blue, green, got)
            out = C.prepare(b, {"hot_size": got["size"], "hot_blue": got["blue"], "hot_green": got["green"]})
            assert out.dtype == b.dtype and out.shape == b.shape
            err = np.abs(out.astype(float) - a).mean() / 65535
            assert err < 0.25 * np.abs(b.astype(float) - a).mean() / 65535, (size, err)
        assert L.find_hotspot(clean) is None
    assert L.find_hotspot(np.zeros((300, 400, 3), np.uint16)) is None
    assert L.find_hotspot(np.full((300, 400, 3), 65535, np.uint16)) is None
    assert L.find_hotspot(np.random.default_rng(1).integers(0, 65535, (300, 400, 3)).astype(np.uint16)) is None
    # off = the same photo; brightness darkens the middle and not the corners
    assert L.hotspot_map(600, 400, {"hot_size": 50}) is None and C.prepare(hot, {"hot_size": 50}) is hot
    out = C.prepare(hot, {"hot_bright": 50, "hot_size": 80})
    assert out[200, 300].mean() < 0.9 * hot[200, 300].mean() and abs(int(out[2, 2, 0]) - int(hot[2, 2, 0])) < 40


@check("Develop: Find hotspot sets the sliders, Clear and undo work, a late answer is dropped")
def _():
    from PySide6 import QtWidgets
    from unveil import develop_store as DS
    from unveil import develop_tab as DV
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    class Main(QtWidgets.QWidget):
        def status_text(self):
            return ""
    clean, hot = _hot_scene()
    f, f2 = TMP / "hot.png", TMP / "plain.png"
    for x, im in ((f, hot), (f2, clean)):
        cv2.imwrite(str(x), im[..., ::-1])
    dv = DV.DevelopTab(Main())
    said = []
    dv.status.connect(said.append)

    def wait(done):
        t0 = time.time()
        while not done() and time.time() - t0 < 20:
            app.processEvents()
            time.sleep(0.01)
        assert done(), said[-3:]

    def blueness():
        a = C.to_float(dv.src)
        h, w = a.shape[:2]
        mid, edge = a[h // 2 - 10:h // 2 + 10, w // 2 - 10:w // 2 + 10], a[5:25, 5:25]
        return (mid[..., 2] / mid[..., 0]).mean() / (edge[..., 2] / edge[..., 0]).mean()
    try:
        dv.show()
        dv.find_hotspot()
        assert dv.hot_btn.isEnabled()
        dv.load(f)
        wait(lambda: not dv.loading and dv.base is not None)
        was = blueness()
        dv.find_hotspot()
        wait(dv.hot_btn.isEnabled)
        assert abs(dv.params["hot_blue"] - 30) <= 4 and dv.sliders["hot_blue"].value() == dv.params["hot_blue"]
        wait(lambda: blueness() < 1.02)
        assert was > 1.08, was
        dv.clear_hotspot()
        assert dv.params["hot_blue"] == 0 and dv.params["hot_size"] == 100
        wait(lambda: abs(blueness() - was) < 0.005)
        # another photo is opened before the answer comes
        old = dv.base
        dv.find_hotspot()
        token = dv._hot_token
        dv.load(f2)
        wait(lambda: not dv.loading and dv.base is not old and dv.hot_btn.isEnabled())
        dv._hotspot_done(token, old, {"size": 90, "blue": 30, "green": 15, "even": True})
        assert not dv.params["hot_blue"]
        dv.find_hotspot()
        wait(dv.hot_btn.isEnabled)
        assert not dv.params["hot_blue"] and "No clear hotspot" in said[-1]
    finally:
        dv.close()
        DS.forget(f)
        DS.forget(f2)


def _wall(f, hot=0.0, blue=0.0, size=0.5, dark=0.5, tilt=0.15, seed=1, w=600, h=400):
    """A plain target as a lens sees it, saved as f: darker corners, uneven light from one side, and
    perhaps a hotspot (hot: more light in the middle, blue: more blue on top of that)."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.hypot(xx - (w - 1) / 2, yy - (h - 1) / 2) / (np.hypot(w, h) / 2)
    lin = 0.3 * (1 - dark * r ** 2.5) * (1 + tilt * (xx / w - 0.5)) * (1 + 0.01 * np.random.default_rng(seed).standard_normal((h, w)))
    glow = np.exp(-(r / (0.45 * size)) ** 2)
    img = np.dstack([lin * (1 + hot * glow)] * 2 + [lin * (1 + (hot + blue) * glow)]).astype(np.float32)
    img = (C.to_gamma(np.clip(img, 0, 1)) * 65535 + 0.5).astype(np.uint16)
    if f is not None:
        cv2.imwrite(str(f), img[..., ::-1])
    return img


def _shot_with(LN, f, fnumber, lens="EF35mm f/1.4L USM", focal=35.0, camera="Canon EOS R6m2"):
    """What the photo says about itself (PNG files say nothing)."""
    LN._META[(str(f), Path(f).stat().st_mtime)] = {"make": "Canon", "model": camera, "camera": camera, "lens": lens,
                                                   "focal": focal, "focal35": focal, "fnumber": fnumber, "iso": 100.0,
                                                   "lens_range": None, "focus_distance": None}


@check("hotspot check: strength, colour and first aperture; dark corners and a lamp aren't taken for one")
def _():
    import ir_hotspot as HS
    from unveil import hotspots as HT, lenses as LN, library as LB
    d = TMP / "wall"
    d.mkdir()

    def shots(name, by_f, tag="590", **more):
        out = []
        for f, how in by_f.items():
            for k in range(3):
                p = d / f"{name}_{f}_{k}.png"
                _wall(p, seed=k, **{**more, **how})
                _shot_with(LN, p, f)
                out.append(p)
        LB.tags().set(out, tag)
        return out
    fine = shots("fine", {1.4: {"dark": 0.7}, 8: {"dark": 0.3}, 16: {"dark": 0.25}})
    g, = HT.groups([HT.look(p) for p in fine])
    assert all(r["result"]["strength"] < HS.FAINT for r in g["rows"]) and HT.verdict(g) == "No hotspot found at f/1.4 to f/16.", \
        (HT.verdict(g), [r["result"]["rgb"] for r in g["rows"]])
    hot = shots("hot", {2.8: {}, 8: {"hot": 0.08}, 16: {"hot": 0.2, "blue": 0.15}}, "720", dark=0.3)
    gs = HT.groups([HT.look(p) for p in hot + fine])
    assert [x["tag"] for x in gs] == ["590", "720"] and "720nm" in gs[1]["title"]
    res = [r["result"] for r in gs[1]["rows"]]
    assert res[0]["strength"] < HS.FAINT and abs(res[1]["bright"] - 8) < 2.5 and abs(res[2]["colour"] - 15) < 3, res
    said = HT.verdict(gs[1])
    assert said.startswith("Hotspot from f/8 (clear), strongest at f/16: the middle is ") and "more blue than" in said \
        and said.endswith("None at f/2.8."), said
    assert abs(res[2]["picture"][80, 120, 2] - 1.35) < 0.08 and abs(res[2]["picture"][80, 8, 2] - 1) < 0.06, \
        (res[2]["picture"][80, 120], res[2]["picture"][80, 8])
    only = HT.verdict(dict(gs[1], rows=gs[1]["rows"][1:]))
    assert only.startswith("Strong hotspot at every aperture measured, f/8 to f/16, strongest at f/16: the middle"), only
    # as strong wide open as stopped down: the lamp, not the lens
    lamp = shots("lamp", {2: {}, 8: {}, 16: {}}, hot=0.15)
    g, = HT.groups([HT.look(p) for p in lamp])
    assert "more likely the light" in HT.verdict(g), (HT.verdict(g), [r["result"]["rgb"] for r in g["rows"]])
    # what only shows wide open is the lens's darkening: a hotspot doesn't fade when the lens is stopped down
    part = lambda v: {"rgb": [v, v, v], "strength": v, "bright": v}
    assert [m["strength"] for _f, m in HS.across([(1.4, part(10.0)), (2.0, part(0.0)), (16.0, part(4.0))])] == [0, 0, 4]
    # photos that can't be measured are left out and say why
    img = _wall(None)
    for name, im, why in (("white", np.full_like(img, 65535), "overexposed"), ("black", img // 200, "too dark"),
                          ("busy", scene(600, 400, 5) // 2, "not a plain target")):
        p = d / f"{name}.png"
        cv2.imwrite(str(p), im)
        _shot_with(LN, p, 8)
        s = HT.look(p)
        assert s["problem"] == why, (name, s["problem"])
    (d / "broken.png").write_bytes(b"no picture")
    s = HT.look(d / "broken.png")
    g = HT.groups([s, HT.look(d / "busy.png")])
    assert s["problem"] and all("None of these" in HT.verdict(x) for x in g) and not HT.can_make(g)


@check("hotspot check: real lenses' darker corners, as measured for lensfun, aren't taken for a hotspot")
def _():
    import ir_hotspot as HS
    r = (np.arange(HS.RINGS) + 0.5) / HS.RINGS
    # (focal length, aperture, k1, k2, k3): the usual kinds of darkening, 1 + k1 r^2 + k2 r^4 + k3 r^6
    for focal, k in ((35, (-0.35, 0.05, 0)), (85, (-0.1, -0.2, -0.3)), (24, (-0.8, 0.35, -0.1)), (50, (0, 0, -0.5)), (200, (0, 0, 0))):
        v = 1 + k[0] * r ** 2 + k[1] * r ** 4 + k[2] * r ** 6
        for hot in (0, 0.1):
            y = np.log(v * (1 + hot * np.exp(-(r / 0.2) ** 2)))
            got = HS.measure(np.stack([y] * 3, 1), focal)
            assert abs(got["bright"] - 100 * hot) < 2.6 and got["colour"] < 0.1, (focal, k, hot, got["rgb"])


@check("flat field, automatic: by camera, lens, filter, focal length and aperture; mixed in between; old edits stay")
def _():
    from unveil import batch as BT, hotspots as HT, lenses as LN, library as LB, ir_thumbs as IT
    d = TMP / "autoflat"
    d.mkdir()
    before = {n for n, _i in LN.flats()}
    shots = []
    for f, hot in ((2.8, 0.0), (8, 0.1), (16, 0.3)):
        for k in range(2):
            p = d / f"t{f}_{k}.png"
            _wall(p, hot, seed=k, dark=0.2, tilt=0)
            _shot_with(LN, p, f)
            shots.append(p)
    LB.tags().set(shots, "590")
    photo = d / "photo.png"
    _wall(photo, 0.3, dark=0.2, tilt=0, seed=9)

    def fits(f, tag="590", **more):
        _shot_with(LN, photo, f, **more)
        LB.tags().set([photo], tag)
        return LN.flat_for(LN.meta_for(photo), photo)
    try:
        if not before:
            assert fits(8) == (None, "no flat fields have been made yet")
        gs = HT.groups([HT.look(p) for p in shots])
        made, failed = HT.make_flats(gs)
        assert not failed and [i["name"] for i in made] == [f"EF35mm f/1.4L USM 35mm 590nm f{f}" for f in ("2.8", "8", "16")] \
            and made[0]["filter"] == "590", (made, failed)
        flat, words = fits(16)
        assert words == made[2]["name"] and np.array_equal(flat, LN.load_flat(words))
        assert fits(7.1)[1] == made[1]["name"] and fits(18)[1] == made[2]["name"]
        mix, words = fits(11)
        a, b = LN.load_flat(made[1]["name"]), LN.load_flat(made[2]["name"])
        assert words == "a mix of f/8 and f/16" and (mix >= np.minimum(a, b) - 1e-5).all() and (mix <= np.maximum(a, b) + 1e-5).all()
        for got, why in ((fits(4.5), "f/4.5"), (fits(32), "f/32"), (fits(8, "720"), "720nm"), (fits(8, ""), "filter tag"),
                         (fits(8, lens="RF50mm F1.8 STM"), "camera and lens"), (fits(8, camera="NIKON D90"), "camera and lens"),
                         (fits(8, lens=""), "doesn't say"), (fits(None), "doesn't say"), (fits(8, focal=50.0), "50 mm")):
            assert got[0] is None and why in got[1], (why, got[1])
        # one made before the filter was kept: only for photos without a tag
        old = dict(made[1], name="old one")
        old.pop("filter")
        np.savez_compressed(LN.flat_dir() / "old one.npz", map=a, info=json.dumps(old))
        assert fits(8, "")[1] == "old one" and fits(8)[1] == made[1]["name"]
        # the hotspot goes, also when saving many; a named one and none do what they did
        fits(16)
        img = C.load_photo(photo)[0]

        def middle(rgb):
            v = C.to_linear(C.to_float(rgb))[..., 1]
            return v[190:210, 290:310].mean() / v[190:210, 90:110].mean()
        meta = LN.meta_for(photo)
        auto = C.merge_params({"flat_auto": True})
        out = BT.render(img, auto, [], photo, meta=meta)
        assert middle(img) > 1.25 and abs(middle(out) - 1) < 0.03, (middle(img), middle(out))
        named = BT.render(img, C.merge_params({"flat": made[2]["name"]}), [], photo, meta=meta)
        assert np.array_equal(out, named)
        assert C.default_params()["flat_auto"] is False and LN.prepare_extras(C.default_params(), meta, photo)["flat"] is None
        grey = LN.prepare_extras(dict(auto, mono_raw=True), meta, photo)["flat"]
        assert np.allclose(grey[..., 0], grey[..., 2])
        # thumbnails: another one once another flat field fits
        got = (photo, {"params": auto, "steps": []})
        assert abs(middle(IT.draw(*got, 300)) - 1) < 2 and IT._cache_file(got, d)
        one = IT._cache_file(got, d)
        LB.tags().set([photo], "720")
        assert IT._cache_file(got, d) != one
        # made again: a new name, and Automatic takes the newer one
        again, _f = HT.make_flats(gs)
        assert again[2]["name"] == made[2]["name"] + " (2)" and fits(16)[1] == again[2]["name"]
        # test shots held upright are turned, not squashed
        import ir_lens as L
        up = np.ascontiguousarray(np.rot90(img))
        assert np.abs(L.flat_from([img, up, img]) - L.flat_from([img])).max() < 0.03
    finally:
        for n, _i in LN.flats():
            if n not in before:
                LN.delete_flat(n)


def _ordinary(seed, hot=0.25, blue=0.12, w=360, h=240):
    """An ordinary scene, different for every seed, through a lens with a hotspot and darker corners. Linear."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    line = h * rng.uniform(0.25, 0.75) + 15 * np.sin(xx / rng.uniform(20, 60) + seed)
    sky = 0.35 * np.exp(rng.uniform(-0.6, 0.6) * xx / w + rng.uniform(-0.6, 0.6) * yy / h)
    ground = cv2.GaussianBlur(rng.random((h, w)).astype(np.float32), (0, 0), 6)
    ground = 0.12 + 2.0 * (ground - ground.mean())
    im = np.where(yy < line, sky, np.clip(ground, 0.02, 1))[..., None] * np.float32([1, *rng.uniform(0.7, 1.1, 2)])
    for _ in range(6):
        x, y = rng.integers(0, w), rng.integers(0, h)
        im[y:y + rng.integers(10, 60), x:x + rng.integers(10, 60)] = rng.uniform(0.05, 0.5, 3)
    return (im * np.exp(_glow(np.hypot(xx - (w - 1) / 2, yy - (h - 1) / 2) / (np.hypot(w, h) / 2), hot, blue))).astype(np.float32)


def _glow(r, hot, blue):
    core = np.exp(-(r / 0.22) ** 2)
    v = np.log1p(hot * core) - 0.35 * r ** 2.5
    return np.stack([v, v, v + np.log1p(blue * core)], -1)


@check("learning a lens from ordinary photos: finds the hotspot they share, and only that")
def _():
    import ir_hotspot as HS
    import ir_lens as L
    at = (np.arange(HS.RINGS) + 0.5) / HS.RINGS
    for hot, blue in ((0.25, 0.12), (0.0, 0.0)):
        got = HS.learn([HS.slopes(HS.light_in(C.to_gamma(_ordinary(k, hot, blue)))[0], k) for k in range(12)], 35)
        want = _glow(at, hot, blue)
        want -= np.median(want[24:30], axis=0)
        off = np.abs(got["profile"] - want)[2:36]
        assert off.mean() < 0.02 and off.max() < 0.07, (hot, off.max(0), off.mean())
        assert (got["colour"] > 6 and got["bright"] > 15) if hot else got["strength"] < HS.CLEAR, got
        assert got["apart"] < HS.CLEAR, got["apart"]
    # something dark in the middle of some of the photos doesn't become a dip in the lens's light
    some = [_ordinary(k) for k in range(12)]
    for k, im in enumerate(some[:6]):
        im[100:140, 160 + k:200 + k] *= 0.5
    dip = HS.learn([HS.slopes(HS.light_in(C.to_gamma(im))[0], k) for k, im in enumerate(some)], 35)["profile"]
    assert (np.diff(dip.mean(1)) < 1e-6).all() and dip[1].mean() > 0.2, dip.mean(1)
    assert HS.slopes(np.zeros((160, 240, 3), np.float32)) is None and HS.slopes(np.ones((160, 240, 3), np.float32)) is None
    # its flat field takes it off again, and tells a photo that has it from one that hasn't
    got = HS.learn([HS.slopes(HS.light_in(C.to_gamma(_ordinary(k)))[0], k) for k in range(12)], 35)
    flat = L.flat_of(got["profile"], (240, 360))
    assert flat.shape == (64, 96, 3) and abs(flat[32, 48].mean() - 1) < 0.1
    shown, plain = (C.to_gamma(_ordinary(50, *x)) for x in ((0.25, 0.12), (0.0, 0.0)))
    assert L.fit_flat(shown, flat) > 60 and abs(L.fit_flat(plain, flat)) < 40, (L.fit_flat(shown, flat), L.fit_flat(plain, flat))


@check("flat field: light from one side of the target doesn't end up in it, the lens's own shape does")
def _():
    import ir_hotspot as HS
    import ir_lens as L
    from unveil import hotspots as HT, lenses as LN
    even, lamp = (L.flat_from([_wall(None, 0.2, blue=0.1, tilt=t)]) for t in (0, 0.8))
    same, much = L.evened(even)
    assert same is even and much < 1
    out, much = L.evened(lamp)
    assert much > HS.ONE_SIDED and np.abs(np.log(lamp[:, 2] / lamp[:, -3])).mean() > 0.5
    assert np.abs(np.log(out / out[::-1, ::-1])).max() < 1e-5 and np.abs(np.log(out / even))[4:-4, 4:-4].max() < 0.12
    f = TMP / "one_side.png"
    _wall(f, 0.2, tilt=0.8)
    _shot_with(LN, f, 8)
    g, = HT.groups([HT.look(f)])
    assert "came from one side" in HT.remarks(g), HT.remarks(g)


@check("learning a lens: brighter in the middle wide open, with one colour, isn't called a hotspot")
def _():
    from unveil import hotspots as HT
    row = lambda f, colour: {"f": f, "few": "", "result": {"strength": 10.0, "bright": 10.0, "colour": colour, "apart": 0}}
    assert "darker corners" in HT.learn_verdict({"rows": [row(1.4, 2.0)]})
    assert "Clear hotspot at f/1.4" in HT.learn_verdict({"rows": [row(1.4, 8.0)]})
    assert "Clear hotspot" in HT.learn_verdict({"rows": [row(1.4, 0.0), row(8.0, 2.0)]})


@check("Learn a lens: photos of a zoom lens without a zoom position are flagged, left out, and can get their real lens (needs Qt)")
def _():
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import hotspot_window as HW, hotspots as HT, lens_window as LW, lenses as LN, library as LB, my_lenses as ML
    assert LN.is_zoom({"lens": "RF24-240mm F4-6.3 IS USM"}) and LN.is_zoom({"lens_range": (18.0, 200.0, 3.5, 5.6)})
    assert not any(LN.is_zoom(m) for m in ({}, None, {"lens": "Soligor 35mm f/2.8"}, {"lens_range": (0, 0, 0, 0)},
                                           {"lens_range": (35.0, 35.0, 2.0, 2.0)}, {"lens": "Old one"}))
    d, s, files = TMP / "oddzoom", ML.store(), []
    d.mkdir()
    for k in range(20):
        f = d / f"s{k}.png"
        cv2.imwrite(str(f), (C.to_gamma(np.clip(_ordinary(k), 0, 1)) * 65535).astype(np.uint16)[..., ::-1])
        _shot_with(LN, f, *((8.0, "", 50.0) if k < 10 else (None, "", None)))
        files.append(str(f))
    LB.tags().set(files, "720")
    before = {n for n, _i in LN.flats()}

    def wait(ok, secs=40):
        t = time.time()
        while not ok() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        assert ok(), "took too long"
    real, dlg = LW.LensDialog.exec, None
    try:
        zoom, prime = s.put("AF-S Nikkor 18-200mm", (18, 200), (3.5, 5.6)), s.put("Soligor 35mm f/2.8", (35, 35), (2.8, 2.8))
        s.set(files, zoom["id"])                                 # ten of them wrongly
        dlg = HW.LearnDialog(None, files)
        wait(lambda: not dlg.busy)
        assert not dlg.odd_box.isHidden() and dlg.odd == files[10:], dlg.odd
        said = dlg.odd_lbl.text()
        assert "10 photos set to AF-S Nikkor 18-200mm (720nm) have no zoom position or aperture recorded" in said, said
        assert "no zoom position" in dlg.file_list.item(12).text() and "no zoom" not in dlg.file_list.item(2).text()
        assert len(HT.can_make(dlg.groups)) == 1, "a flat field nothing could use"

        def answer(q):
            assert [str(f) for f in q.files] == files[10:]
            q.box.setCurrentIndex(q.box.findData(prime["id"]))
            q._lens_chosen()
            q.accept()
            return QtWidgets.QDialog.Accepted
        LW.LensDialog.exec = answer
        dlg.set_odd_lens()
        wait(lambda: not dlg.busy and not dlg.odd)
        assert dlg.odd_box.isHidden() and {g["lens"] for _g in [0] for g in dlg.groups} == {zoom["name"], prime["name"]}
        assert len(HT.can_make(dlg.groups)) == 2, [g["title"] for g in dlg.groups]
        s.set(files[10:], zoom["id"])                            # and off the list instead
        dlg.check(files)
        wait(lambda: not dlg.busy and dlg.odd)
        dlg.drop_odd()
        assert dlg.files == files[:10] and dlg.odd_box.isHidden() and len(dlg.groups) == 1 and dlg.make_btn.isEnabled()
        s.set(files[10:], zoom["id"], 70)                        # the zoom position is enough
        g = HT.groups([HT.look_ordinary(f) for f in files[10:]], learn=True)
        assert not HT.odd_ones(g) and HT.can_make(g)
    finally:
        LW.LensDialog.exec = real
        if dlg is not None:
            dlg.close()
        for n in {n for n, _i in LN.flats()} - before:
            LN.delete_flat(n)
        for x in list(s.lenses):
            s.delete(x["id"])


@check("Learn from my photos window: learns, makes the flat fields, and Find hotspot uses them (needs Qt)")
def _():
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import hotspot_log as HL, lenses as LN, library as LB
    from unveil.app import MainWindow
    from unveil.hotspot_window import LearnDialog
    d = TMP / "learnwindow"
    d.mkdir()
    before, files = {n for n, _i in LN.flats()}, []
    for k in range(13):
        f = d / f"s{k}.png"
        cv2.imwrite(str(f), (C.to_gamma(np.clip(_ordinary(k), 0, 1)) * 65535).astype(np.uint16)[..., ::-1])
        _shot_with(LN, f, (15.0, 16.0, 18.0)[k % 3] if k < 10 else 4.0)       # ten about f/16, three at f/4
        files.append(f)
    LB.tags().set(files, "720")

    def wait(ok, secs=30):
        t = time.time()
        while not ok() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        assert ok(), "took too long"
    w = MainWindow()
    dv, said = w.develop, []
    dv.status.connect(said.append)
    try:
        dlg = LearnDialog(w, files)
        wait(lambda: not dlg.busy)
        top = dlg.list.topLevelItem(0)
        assert top, dlg.note.text()
        assert top.childCount() == 2 and top.child(0).text(2) == "5 more needed" and top.child(1).text(0) == "f/16" \
            and top.child(1).text(2) == "Strong" and top.child(1).text(1) == "10", [top.child(i).text(2) for i in range(2)]
        assert "Learned f/16. Strong hotspot" in dlg.verdict.text() and "Too few photos at f/4" in dlg.note.text(), \
            (dlg.verdict.text(), dlg.note.text())
        dlg.make_flats()
        wait(lambda: not dlg.busy)
        name = "EF35mm f/1.4L USM 35mm 720nm f16 learned"
        assert dlg.made == 1 and dict(LN.flats())[name]["learned"], dlg.note.text()
        assert "Learned from ordinary photos" in HL.report() and "see the measurements" not in HL.report()
        dlg.close()
        dv.load(str(files[0]))
        wait(lambda: not dv.loading and dv.src is not None)
        dv.find_hotspot()
        wait(lambda: dv.params["flat_auto"])
        wait(lambda: name in dv.flat_lbl.text())
        assert dv.params["flat_strength"] == 100 and not dv.params["hot_blue"] and "own flat field" in " ".join(said), said
        real, seen = LearnDialog.exec, []
        LearnDialog.exec = lambda s: seen.append(type(s).__name__)
        try:
            dv.learn_lens()
        finally:
            LearnDialog.exec = real
        assert seen == ["LearnDialog"]
    finally:
        w.close()
        for n, _i in LN.flats():
            if n not in before:
                LN.delete_flat(n)


@check("hotspots: RAW photos made small directly give the light the whole photo gives")
def _():
    import ir_hotspot as HS
    import ir_hotpixel_fix as H_
    f = TMP / "small.dng"
    f.write_bytes(b"raw")
    real = H_.RawFrame, C.clean_raw_frame
    try:
        for flip in (0, 6):
            H_.RawFrame, C.clean_raw_frame = _fake_raw(flip, 2480, 1680), lambda *a: 0
            a, size = HS.small_photo(f, "as-shot", True)
            b = C.load_photo(f, raw_wb="as-shot", headroom=C.RAW_HEADROOM, soft_gamut=True, denoise=False)[0]
            x, y = (HS.light_in(v)[0] for v in (a, b))
            y = cv2.resize(y, x.shape[1::-1])
            p, q = HS.profile(x)[0], HS.profile(y)[0]
            off = np.abs((p - p[24:30].mean(0)) - (q - q[24:30].mean(0)))[1:36]
            assert max(a.shape) < max(b.shape) / 2 and (size[0] > size[1]) == bool(flip) and off.max() < 0.03, \
                (flip, a.shape, size, b.shape, off.max(0))
    finally:
        H_.RawFrame, C.clean_raw_frame = real


@check("flat fields: apertures correct each other, and those there are become better without their photos")
def _():
    import ir_hotspot as HS
    import ir_lens as L
    from unveil import hotspots as HT, lenses as LN
    at = (np.arange(HS.RINGS) + 0.5) / HS.RINGS
    stops = [1.4, 2, 2.8, 4, 5.6, 8, 11, 16, 22]
    true = np.stack([_glow(at, 0.02 * i, 0.012 * i) for i in range(len(stops))])
    true -= np.median(true[:, 24:30], axis=1, keepdims=True)
    rng = np.random.default_rng(3)
    seen = true + np.exp(-(at / 0.3) ** 2)[None, :, None] * rng.normal(0, 0.012, (len(stops), 1, 3))
    got = HS._joined(stops, seen, [10] * len(stops))
    hue = lambda p: p[..., 2] - p[..., 0]
    assert np.abs(got.mean(-1) - seen.mean(-1)).max() < 1e-9                       # brightness stays
    assert np.sqrt(((hue(got) - hue(true)) ** 2).mean()) < 0.8 * np.sqrt(((hue(seen) - hue(true)) ** 2).mean())
    # a dip in the middle and light from the side go, the lens's shape stays
    dent = true[5] - 0.06 * np.exp(-(at / 0.08) ** 2)[:, None]
    fixed = HS.lens_shaped(dent)
    assert (np.diff(fixed.mean(1)) < 1e-4).all() and np.abs(HS.lens_shaped(true[5]) - true[5]).max() < 0.015
    before = {n for n, _i in LN.flats()}
    try:
        meta = {"camera": "Cam", "lens": "Improve 35", "focal": 35.0}
        side = np.exp(0.3 * (np.linspace(-1, 1, 96)[None, :, None])).astype(np.float32)
        for f, p in zip(stops[4:8], true[4:8]):
            LN.keep_flat(f"imp f{f}", L.flat_of(p, (400, 600)) * side, dict(meta, fnumber=f), "720", ["a.png"] * 3, (400, 600))
        mine = [s for s in HT.to_improve() if s[0][1]["lens"] == "Improve 35"]
        assert [n for n, _i in mine[0]] == [f"imp f{f}" for f in stops[4:8]]
        made, failed = HT.improve_flats()
        new = {i["improved"]: i for i in made}
        assert not failed and new["imp f8"]["photos"] == 3 and new["imp f8"]["filter"] == "720", (made, failed)
        better, want = LN.load_flat("imp f8 improved"), L.flat_of(true[5], (400, 600))
        assert np.abs(np.log(better / want))[4:-4, 4:-4].max() < 0.03, np.abs(np.log(better / want)).max()
        assert LN.choose_flat(dict(meta, fnumber=8.0), "720")[0][0][0] == "imp f8 improved" and LN.load_flat("imp f8") is not None
        assert not [s for s in HT.to_improve() if s[0][1]["lens"] == "Improve 35"]            # not twice
    finally:
        for n, _i in LN.flats():
            if n not in before:
                LN.delete_flat(n)


@check("Clean tab: hotspot pages with a list from several folders, stop, only new photos measured again (needs Qt)")
def _():
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import hotspots as HT, lenses as LN, library as LB, open_work as OW
    from unveil.app import MainWindow
    a, b = TMP / "wallsA", TMP / "wallsB" / "deeper"
    before, files = {n for n, _i in LN.flats()}, []
    for d, f, hot in ((a, 4, 0.0), (b, 16, 0.3)):
        d.mkdir(parents=True)
        for k in range(2):
            files.append(d / f"w{k}.png")                       # the same names in both folders
            _wall(files[-1], hot, seed=k, dark=0.2, tilt=0)
            _shot_with(LN, files[-1], f)
    (a / "film.mp4").write_bytes(b"x")
    LB.tags().set(files, "590")
    w = MainWindow()
    clean, p = w.clean, w.clean.hotspot
    real, looked, told = HT.look, [], []

    def wait(ok, secs=20):
        t = time.time()
        while not ok() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        assert ok(), "took too long"
    HT.look = lambda f: (looked.append(Path(f)), real(f))[1]
    w.develop.flats_changed = lambda: told.append(1)
    try:
        assert [clean.tabs.tabText(i) for i in range(clean.tabs.count())] == [
            "Log", "Queue", "Check for a hotspot", "Learn a lens", "Light leaks"]
        assert not p.go_btn.isEnabled() and not p.make_btn.isEnabled()
        p.file_list.dropped.emit([str(a)])
        assert p.files == [str(f) for f in files[:2]] and not looked and "Added 2 photos" in p.note.text()
        p.go()
        wait(lambda: not p.busy)
        assert sorted(looked) == sorted(files[:2]) and "No hotspot found" in p.verdict.text()
        p.add_paths([str(TMP / "wallsB"), str(files[0])])        # a folder in it too, and one that is there already
        assert p.count.text() == "4 photos from 2 folders" and "in deeper" in p.file_list.item(3).text()
        p.go()
        wait(lambda: not p.busy)
        assert sorted(looked) == sorted(files) and "Strong hotspot from f/16" in p.verdict.text(), (looked, p.verdict.text())
        p.make_flats()
        wait(lambda: not p.busy)
        assert p.made == 2 and told == [1]
        # stopped halfway, then on
        p._known.clear()
        looked.clear()
        p.WORKERS = 1
        HT.look = lambda f: (looked.append(Path(f)), p.stop(), real(f))[2]
        p.go()
        assert p.go_btn.text() == "Stop" and any("Check for a hotspot" in t for t, _x in clean.busy_tasks())
        wait(lambda: not p.busy)
        assert len(looked) == 1 and "Stopped after 1 photo." in p.note.text() and p.go_btn.text() == "Check"
        HT.look = lambda f: (looked.append(Path(f)), real(f))[1]
        p.go()
        wait(lambda: not p.busy)
        assert looked == files
        # kept for after a crash, and it follows new names
        clean.learn.add_paths([str(b)])
        work = OW.look({"tabs": {"Clean": dict(clean.open_work(), learn=[str(files[2]), str(a / "gone.png")])}, "running": []})
        d = work["tabs"]["Clean"]
        said, ticked = OW._clean(d)
        assert "4 photos to check for a hotspot, 1 photo to learn" in said and "1 file can't" in said and ticked, said
        p.clear_files()
        assert not p.files and not p.go_btn.isEnabled()
        clean.restore_work(d)
        assert p.files == [str(f) for f in files] and clean.learn.files == [str(files[2])]
        clean.photos_renamed({str(files[0]): str(a / "new.png")})
        assert p.files[0] == str(a / "new.png")
        p.file_list.item(1).setSelected(True)
        p.remove_selected()
        assert len(p.files) == 3
    finally:
        HT.look = real
        w.close()
        for n, _i in LN.flats():
            if n not in before:
                LN.delete_flat(n)


@check("Check for a hotspot window: measures, makes flat fields, and Automatic uses them in Develop (needs Qt)")
def _():
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import develop_lens as DL, develop_store as DS, lenses as LN, library as LB
    from unveil.app import MainWindow
    from unveil.hotspot_window import HotspotDialog
    d = TMP / "hotwindow"
    d.mkdir()
    before = {n for n, _i in LN.flats()}
    files = []
    for f, hot in ((4, 0.0), (16, 0.3)):
        for k in range(3):
            files.append(d / f"w{f}_{k}.png")
            _wall(files[-1], hot, seed=k, dark=0.2, tilt=0)
            _shot_with(LN, files[-1], f)
    photo = d / "photo.png"
    _wall(photo, 0.3, seed=8, dark=0.2, tilt=0)
    _shot_with(LN, photo, 16)
    LB.tags().set([photo], "720")

    def wait(ok, secs=20):
        t = time.time()
        while not ok() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        assert ok(), "took too long"
    w = MainWindow()
    dv = w.develop

    def middle():
        v = C.to_linear(C.to_float(dv.src))[..., 1]
        return v[190:210, 290:310].mean() / v[190:210, 90:110].mean()
    try:
        dlg = HotspotDialog(w, files, "590")
        wait(lambda: not dlg.busy)
        top = dlg.list.topLevelItem(0)
        assert top.childCount() == 2 and "590nm" in top.text(0) and top.child(0).text(2) == "None" \
            and top.child(1).text(2) == "Strong" and dlg.list.currentItem() is top.child(1)
        assert "Strong hotspot from f/16" in dlg.verdict.text() and dlg.picture._pm is not None
        dlg.filter_box.setCurrentIndex(dlg.filter_box.findData("720"))
        dlg._regroup()
        wait(lambda: not dlg.busy)
        assert "720nm" in dlg.list.topLevelItem(0).text(0)
        dv.load(str(photo))
        wait(lambda: not dv.loading and dv.src is not None)
        was = middle()
        dv.flat_box.setCurrentIndex(dv.flat_box.findData(DL.AUTO))
        dv._flat_changed()
        wait(lambda: "No flat field used" in dv.flat_lbl.text())
        assert dv.params["flat_auto"] and abs(middle() - was) < 1e-6
        dlg.make_flats()
        wait(lambda: not dlg.busy)
        assert dlg.made == 2 and "2 flat fields made" in dlg.note.text() and "being cleaned" in dlg.note.text(), dlg.note.text()
        dv.flats_changed()
        wait(lambda: "In use:" in dv.flat_lbl.text())
        assert was > 1.25 and abs(middle() - 1) < 0.03, (was, middle())
        assert dv.flat_box.currentData() == DL.AUTO and dv.flat_box.count() >= 4
        # another filter tag, set in the Library: none fits any more
        LB.tags().set([photo], "590")
        from unveil.widgets import photo_hub
        photo_hub().looksChanged.emit([str(photo)])
        wait(lambda: "No flat field used" in dv.flat_lbl.text())
        assert abs(middle() - was) < 1e-6
        # by hand, then none
        name = next(n for n, i in LN.flats() if n not in before and i["fnumber"] == 16)
        dv.flat_box.setCurrentIndex(dv.flat_box.findData(name))
        dv._flat_changed()
        assert dv.params["flat"] == name and not dv.params["flat_auto"]
        wait(lambda: abs(middle() - 1) < 0.03)
        assert not dv.flat_lbl.text()
        dlg.close()
        # from Develop's button and the Library's menu
        real, seen = HotspotDialog.exec, []
        HotspotDialog.exec = lambda s: (wait(lambda: not s.busy), seen.append(len(s.shots)), setattr(s, "made", 1))
        try:
            dv.check_hotspot()
            w.library._selected = lambda: [{"path": f} for f in files] + [{"path": d / "film.mp4"}]
            w.library.check_hotspot()
        finally:
            HotspotDialog.exec = real
            del w.library._selected
        assert seen == [0, 6], seen
        # the report: what was measured, which flat fields, and what saving a photo with one did
        from unveil import batch as BT, hotspot_log as HL
        BT.render(dv.base, C.merge_params({"flat": name}), [], photo, meta=dv.meta)
        BT.render(dv.base, C.merge_params({}), [], photo, meta=dv.meta)
        last = HL.entries()[-1]
        assert last["what"] == "corrected" and last["settings"]["flat"] == name and last["photo"] == "photo.png"
        assert last["before"]["green"][0] > 120 and abs(last["after"]["green"][0] - 100) < 4, last
        ask, QtWidgets.QFileDialog.getSaveFileName = QtWidgets.QFileDialog.getSaveFileName, \
            staticmethod(lambda *_a, **_k: (str(d / "report.txt"), ""))
        try:
            dlg.save_report()
            dv.save_hotspot_report()
        finally:
            QtWidgets.QFileDialog.getSaveFileName = ask
        text = (d / "report.txt").read_text(encoding="utf-8")
        assert "Saved report.txt" in dlg.note.text() and str(d) not in text and "see the measurements" not in text
        for words in ("Strong hotspot from f/16", "Flat field made", "corrected", "w16_0.png (f/16, ISO 100)", "After: red"):
            assert words in text, words
        data = [json.loads(x) for x in text.split("for a program to read\n")[1].splitlines()]
        assert {"check", "flat", "corrected"} <= {x["what"] for x in data}
        # it doesn't grow for ever, and a damaged line doesn't matter
        most, HL.MOST = HL.MOST, HL.file().stat().st_size // 2
        try:
            with open(HL.file(), "a", encoding="utf-8") as fh:
                fh.write("{broken\n")
            HL.add("find", photo="x.png", result=None)
        finally:
            HL.MOST = most
        assert HL.file().stat().st_size < len(text) and HL.entries()[-1]["photo"] == "x.png"
        # closed while it is measuring: nothing breaks
        dlg = HotspotDialog(w, files, "590")
        dlg.reject()
        dlg.deleteLater()
        import threading
        wait(lambda: not any(t.name == "hotspot-check" for t in threading.enumerate()))
        app.processEvents()
    finally:
        w.close()
        DS.forget(photo)
        for n, _i in LN.flats():
            if n not in before:
                LN.delete_flat(n)


def _colour_scene(w=640, h=430):
    """Blue sky, orange leaves, a grey wall and a dark post, with a little noise (float RGB)."""
    a = np.empty((h, w, 3), np.float32)
    a[:] = (0.25, 0.42, 0.70)
    a[h // 2:, :w // 2] = (0.85, 0.62, 0.30)
    a[h // 2:, w // 2:] = (0.45, 0.45, 0.45)
    a[:, 300:312] = (0.08, 0.07, 0.07)
    a = cv2.GaussianBlur(a, (0, 0), 1.0)
    return np.clip(a + np.random.default_rng(4).normal(0, 0.01, a.shape).astype(np.float32), 0, 1)


@check("curves, grading, single colours, vignette, defringe: each does its own thing only")
def _():
    import ir_grade as G
    a = _colour_scene()
    h, w = a.shape[:2]
    sky, leaf, wall = (slice(20, 120), slice(20, 250)), (slice(h - 100, h - 20), slice(20, 250)), \
        (slice(h - 100, h - 20), slice(400, 600))
    # nothing set: no steps, also with every key there
    assert C.build_steps({}) == [] and C.build_steps(C.default_params()) == []
    assert C.build_steps({"look_amount": 40}) == []
    # curves: through the points, and never turning between them
    for pts in ([[0, 0], [64, 20], [128, 160], [255, 255]], [[0, 0], [100, 100], [104, 200], [255, 210]],
                [[20, 40], [255, 200]], [[0, 255], [255, 0]]):
        t = G.curve_table(pts)
        for x, y in pts:
            assert abs(t[round(x / 255 * (len(t) - 1))] * 255 - y) < 0.6, (pts, x, y)
        d = np.diff([p[1] for p in pts])
        assert (np.diff(t) >= -1e-6).all() if (d > 0).all() else (np.diff(t) <= 1e-6).all()
    assert G.curves_in_use({"rgb": [[0, 0], [255, 255]], "r": [[0, 10], [255, 255]], "g": []}) == \
        {"r": [[0.0, 10.0], [255.0, 255.0]]}
    out = G.op_curve(a, {"r": [[0, 0], [128, 200], [255, 255]]})
    assert np.abs(out[..., 1:] - a[..., 1:]).max() < 1e-3 and out[..., 0].mean() > a[..., 0].mean() + 0.05
    ramp = np.repeat(np.linspace(0, 1, 65536, dtype=np.float32).reshape(256, 256, 1), 3, 2)
    assert len(np.unique(G.op_curve(ramp, {"rgb": [[0, 0], [128, 150], [255, 255]]})[..., 0])) > 10000, "banding"
    # grading: shadows only touch the dark, highlights only the bright; brightness stays with a tint
    g = np.repeat(np.linspace(0, 1, 400, dtype=np.float32)[None, :, None], 3, 2).repeat(20, 0)
    s = G.op_grade(g, {"shadows": [220, 60, 0]})
    assert np.abs(s[:, 220:] - g[:, 220:]).max() < 1e-4 and s[0, 80, 2] > s[0, 80, 0] + 0.05
    assert np.abs((s - g) @ np.array([0.299, 0.587, 0.114]))[:, 60:].max() < 0.004
    s = G.op_grade(g, {"high": [40, 60, 30]})
    assert np.abs(s[:, :180] - g[:, :180]).max() < 1e-4 and s[0, 320].mean() > g[0, 320].mean() + 0.03
    assert np.abs(G.op_grade(g, {"all": [40, 100, 0]})[0, [0, -1]] - g[0, [0, -1]]).max() < 0.15
    # a single colour: the sky turns, leaves and wall stay
    p = {"color": (np.median(a[sky].reshape(-1, 3), 0) * 255).tolist(), "range": 50, "hue": 60, "sat": 0, "light": 0}
    out = G.op_points(a, [p])
    assert np.abs(out[sky] - a[sky]).mean() > 0.05
    assert np.abs(out[leaf] - a[leaf]).mean() < 0.002 and np.abs(out[wall] - a[wall]).mean() < 0.002
    grey = G.op_points(a, [dict(p, hue=0, sat=-100)])[sky]
    assert (grey.max(-1) - grey.min(-1)).mean() < 0.08
    # vignette: the middle stays; the corners change, and it follows the photo's shape
    v = G.op_vignette(a, {}, -60)
    assert np.abs(v[h // 2 - 20:h // 2 + 20, w // 2 - 20:w // 2 + 20] - a[h // 2 - 20:h // 2 + 20, w // 2 - 20:w // 2 + 20]).max() < 1e-6
    assert v[2, 2].mean() < 0.7 * a[2, 2].mean() and G.op_vignette(a, {}, 60)[2, 2].mean() > a[2, 2].mean()
    # defringe: a purple line along the post goes, the big areas stay
    f = a.copy()
    f[:h // 2 - 5, 312:315] = (0.75, 0.25, 0.85)
    d = G.op_defringe(f, 100, 3.0)
    ref = a[60:150, 330:345].reshape(-1, 3).mean(0)

    def cast(x):
        c = x[60:150, 312:315].reshape(-1, 3).mean(0)
        return float(np.linalg.norm((c - c.mean()) - (ref - ref.mean())))
    assert cast(d) < 0.45 * cast(f), (cast(d), cast(f))
    for area in (sky, leaf, wall):
        assert np.abs(d[area] - f[area]).mean() < 0.002


@check("curves, grading, look strength: preview, crop and saved photo agree")
def _():
    a = _colour_scene(900, 620)
    u = (a * 65535 + 0.5).astype(np.uint16)
    a = C.to_float(u)
    p = {"mixer": C.SWAP_RB, "auto_levels": True, "saturation": 20, "curves": {"rgb": [[0, 0], [90, 70], [255, 250]]},
         "grade": {"shadows": [220, 40, 10], "high": [40, 30, 0]}, "defringe": 80, "vignette": -50, "halation": 40,
         "grain": 40, "points": [{"color": [178, 107, 64], "range": 60, "hue": 30, "sat": 10, "light": -10}]}
    extra = [{"op": "auto_levels", "per_channel": False}, {"op": "hue_map", "points": [(30, 60, 1, 1)]}]
    small = cv2.resize(a, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    for amount in (100, 45, 130):
        steps = C.build_steps(dict(p, look_amount=amount), extra)
        assert any(s["op"] == "group" for s in steps) == (amount != 100)
        ctx = C.measure(steps, small, 900)
        full = C.run_steps(a.copy(), steps, dict(ctx, scale=1.0, full_width=900, origin=(0, 0)))
        for rows, workers in ((100, 1), (220, 3)):
            got = C.render_full(u, steps, ctx, rows=rows, workers=workers)
            assert np.abs(got - full).max() < 2e-3, (amount, rows, float(np.abs(got - full).max()))
        m = C.step_margin(steps, 900, 1.0)
        x0, y0, x1, y1 = 400, 260, 560, 380
        ax, ay = max(0, x0 - m), max(0, y0 - m)
        part = C.run_steps(a[ay:y1 + m, ax:x1 + m].copy(), steps, dict(ctx, scale=1.0, full_width=900, origin=(ax, ay)))
        assert np.abs(part[y0 - ay:y1 - ay, x0 - ax:x1 - ax] - full[y0:y1, x0:x1]).max() < 2e-3, amount
    # strength: 0% is the plain swap, between is between
    q = {k: v for k, v in p.items() if k not in ("vignette", "grain", "halation")}

    def look(q, more=()):
        st = C.build_steps(q, more)
        return C.run_steps(a.copy(), st, dict(C.measure(st, a, 900), scale=1.0, full_width=900, origin=(0, 0)))
    none, half, whole = (look(dict(q, look_amount=v)) for v in (0, 50, 100))
    assert np.abs(none - look({"mixer": C.SWAP_RB, "auto_levels": True})).max() < 1e-5
    assert np.abs(half - (none + whole) / 2).max() < 1e-4
    # the settings of a look are never changed by editing the photo
    src = {"points": [{"color": [1, 2, 3], "hue": 5}], "curves": {"r": [[0, 0], [255, 200]]}, "grade": {"mid": [10, 20, 0]}}
    m = C.merge_params(src)
    m["points"][0]["hue"] = 9
    m["curves"]["r"][0][1] = 50
    m["grade"]["mid"][0] = 99
    assert src["points"][0]["hue"] == 5 and src["curves"]["r"][0][1] == 0 and src["grade"]["mid"][0] == 10
    assert m["grade"]["shadows"] == [0, 0, 0]


@check("Develop: curve editor, colour wheels and picked colours with the mouse; undo; saved")
def _():
    from PySide6 import QtCore, QtGui, QtWidgets
    from unveil import develop_store as DS
    from unveil import develop_tab as DV
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    Qt = QtCore.Qt

    class Main(QtWidgets.QWidget):
        def status_text(self):
            return ""
    f = TMP / "grade.png"
    cv2.imwrite(str(f), (_colour_scene() * 65535).astype(np.uint16)[..., ::-1])
    dv = DV.DevelopTab(Main())
    dv.resize(1300, 900)

    def wait(done, what=""):
        t0 = time.time()
        while not done() and time.time() - t0 < 20:
            app.processEvents()
            time.sleep(0.01)
        assert done(), what

    def mouse(w, kind, x, y, button=Qt.LeftButton):
        down = Qt.NoButton if kind == "Release" else button
        e = QtGui.QMouseEvent(getattr(QtCore.QEvent, "MouseMove" if kind == "Move" else f"MouseButton{kind}"),
                              QtCore.QPointF(x, y), w.mapToGlobal(QtCore.QPointF(x, y)),
                              Qt.NoButton if kind == "Move" else button, down, Qt.NoModifier)
        app.sendEvent(w, e)

    def drag(w, a, b):
        mouse(w, "Press", a.x(), a.y())
        for t in (0.3, 0.7, 1.0):
            mouse(w, "Move", a.x() + (b.x() - a.x()) * t, a.y() + (b.y() - a.y()) * t)
        mouse(w, "Release", b.x(), b.y())
    try:
        dv.show()
        dv.show_tool("adjust")
        for s in dv.sections:
            s._open = True
            s._apply()
        dv.load(f)
        wait(lambda: not dv.loading and dv.src is not None)
        app.processEvents()
        # curve: a click adds a point, dragging moves it
        c = dv.curve
        drag(c, c._at(128, 128), c._at(128, 180))
        pts = dv.params["curves"]["rgb"]
        assert len(pts) == 3 and abs(pts[1][0] - 128) < 3 and abs(pts[1][1] - 180) < 3, pts
        drag(c, c._at(128, 180), c._at(400, 90))                    # not past its neighbour
        pts = dv.params["curves"]["rgb"]
        assert len(pts) == 3 and pts[1][0] <= 253 and abs(pts[1][1] - 90) < 3, pts
        dv._commit_edit()
        q = c._at(*pts[1])
        mouse(c, "Press", q.x(), q.y(), Qt.RightButton)
        assert dv.params["curves"] == {}
        dv._commit_edit()
        dv.undo()
        assert dv.params["curves"]["rgb"] == pts and c.points() == pts
        dv.curve_btns["b"].click()
        assert c.channel == "b" and c.points() == [[0, 0], [255, 255]]
        # wheel: dragging right = red, strong at the rim; its sliders follow
        w = dv.wheels["high"]
        mid, r = w._circle()
        drag(w, mid, QtCore.QPointF(mid.x() + r * 0.8, mid.y()))
        hue, strength, _l = dv.params["grade"]["high"]
        assert min(hue, 360 - hue) < 4 and abs(strength - 80) < 5, dv.params["grade"]
        assert not dv.zone_rows["high"][0].box.isHidden() and dv.zone_rows["shadows"][0].box.isHidden()
        assert abs(dv.sliders["grade.high.1"].value() - strength) < 1
        dv.sliders["grade.high.1"].reset()
        assert w.strength == 0 and dv.params["grade"]["high"][1] == 0
        mouse(w, "Press", mid.x() + 20, mid.y())
        mouse(w, "Release", mid.x() + 20, mid.y())
        assert dv.params["grade"]["high"][1] == 0, "a click only chooses the wheel"
        # pick the sky, turn it: only the sky changes
        dv.toggle_point_pick()
        assert dv.canvas.picking
        dv._picked(100, 60)
        p, = dv.params["points"]
        assert dv.point_box.count() == 1 and dv.point_del.isEnabled() and not dv.canvas.picking
        assert np.abs(np.array(p["color"]) / 255 - C.run_steps(C.to_float(dv.src), C.build_steps(
            dict(dv.params, curves={}, points=[])), {})[60, 100]).max() < 0.05, p
        dv.point_rows["hue"].set_value(50, quiet=False)
        assert dv.params["points"][0]["hue"] == 50
        dv.toggle_point_pick()                                       # stopped by a second click on the button
        dv.toggle_point_pick()
        assert not dv.canvas.picking and dv.point_btn.text() == "Pick a colour"
        dv.toggle_point_pick()
        dv._end_pick()
        dv.toggle_pick()                                             # the white balance pick isn't a colour pick
        dv._picked(500, 380)
        assert len(dv.params["points"]) == 1 and dv.params["wb"] != [1.0, 1.0, 1.0]
        # remembered with the photo
        dv.flush_settings()
        got = DS.get(f)["params"]
        assert got["points"][0]["hue"] == 50 and got["curves"]["rgb"] == pts
        dv.remove_point()
        assert dv.params["points"] == [] and not dv.point_del.isEnabled()
        # a new look starts without them, and at full strength
        dv.sliders["look_amount"].set_value(60, quiet=False)
        dv.apply_preset(next(n for n in dv._all_looks() if "erochrome" in n))
        assert dv.params["curves"] == {} and dv.params["look_amount"] == 100 and c.points() == [[0, 0], [255, 255]]
        wait(lambda: not dv.req_event.is_set())
    finally:
        dv.close()
        DS.forget(f)


@check("foliage and skin: only plants change, picked skin stays pale; preview, crop and export agree")
def _():
    import ir_grade as G
    h, w = 420, 640
    lin = np.empty((h, w, 3), np.float32)
    lin[:] = (0.30, 0.12, 0.06)                                       # sky: little infrared
    lin[200:, :260] = (0.30, 0.36, 0.44)                              # plants
    lin[200:, 260:420] = (0.42, 0.30, 0.26)                           # skin
    lin[200:, 420:] = (0.25, 0.16, 0.11)                              # ground
    a = C.to_gamma(lin * np.random.default_rng(3).normal(1, 0.03, (h, w, 1)).astype(np.float32)).astype(np.float32)
    plants, skin, sky = ((slice(230, 400), slice(20, 230)), (slice(230, 400), slice(290, 390)),
                         (slice(20, 170), slice(20, 600)))
    aero = next(p for p in C.BUILTIN_PRESETS if any(s.get("op") == "aero" for s in p.get("steps") or []))
    pick = [float(np.median(v[skin])) for v in G._ratios(a)]

    def run(**kw):
        st = C.build_steps(dict(aero.get("params") or {}, **kw), aero["steps"])
        return st, C.measure(st, a, w), C.run_steps(a.copy(), st, dict(C.measure(st, a, w), scale=1.0, full_width=w, origin=(0, 0)))
    assert C.build_steps({"skin": pick, "skin_amount": 0}) == [] and C.build_steps({"foliage_size": 20}) == []
    look = run()[2]
    hue = run(foliage_hue=60)[2]
    assert np.abs(hue[plants] - look[plants]).mean() > 0.08
    assert np.abs(hue[sky] - look[sky]).mean() < 0.004
    assert np.abs(run(foliage_hue=60, foliage_size=5)[2][skin] - look[skin]).mean() < 0.004
    a_, b_ = run(skin=pick)[2], run(skin=pick, foliage_hue=60)[2]
    assert np.abs(a_[skin] - b_[skin]).mean() < 0.004 and np.abs(a_[plants] - b_[plants]).mean() > 0.08

    def colour(x, area):
        return float((x[area].max(-1) - x[area].min(-1)).mean())
    st, ctx, kept = run(skin=pick, foliage_sat=-40)
    m = np.median(kept[skin].reshape(-1, 3), 0)
    assert m[0] > m[1] > m[2] and m[0] - m[2] < 0.24, (m, np.median(look[skin].reshape(-1, 3), 0))      # pale and warm
    assert np.abs(kept[sky] - look[sky]).mean() < 0.004
    assert colour(kept, plants) < 0.8 * colour(look, plants)
    # the pick follows white balance and exposure
    g = np.array([1.5, 1.0, 0.7], np.float32)
    st2 = C.build_steps(dict(wb=g.tolist(), exposure=0.5, skin=pick, foliage_hue=1))
    gains = C.wb_gains(C.merge_params({"wb": g.tolist()}))
    at = next(s for s in st2 if s["op"] == "foliage")["skin"][0]
    assert abs(at[0] - pick[0] - np.log(gains[0] / gains[1])) < 1e-6 and abs(at[2] - pick[2] - 0.5) < 1e-6
    # bands and crops as the whole photo, also at half strength
    u = (a * 65535 + 0.5).astype(np.uint16)
    for amount in (100, 50):
        st, ctx, _x = run(skin=pick, foliage_hue=30, foliage_light=20, look_amount=amount, sharpen=30)
        full = C.run_steps(C.to_float(u), st, dict(ctx, scale=1.0, full_width=w, origin=(0, 0)))
        assert np.abs(C.render_full(u, st, ctx, rows=90, workers=2) - full).max() < 2e-3, amount
        mg = C.step_margin(st, w, 1.0)
        part = C.run_steps(C.to_float(u)[200 - mg:320 + mg, 200 - mg:330 + mg], st,
                           dict(ctx, scale=1.0, full_width=w, origin=(200 - mg, 200 - mg)))
        assert np.abs(part[mg:-mg, mg:-mg] - full[200:320, 200:330]).max() < 2e-3, amount
    # its sliders, and later steps, don't change what was measured (so dragging them is quick)
    A, B = (C.build_steps(dict(aero.get("params") or {}, **k), aero["steps"]) for k in (
        {"foliage_hue": 30}, {"foliage_hue": 50, "skin": pick, "contrast": 0, "sharpen": 40}))
    assert C.measured_part(A) == C.measured_part(B) and A != B
    assert C.measure(A, a, w)["stats"] == C.measure(B, a, w)["stats"]
    assert C.measured_part(A) != C.measured_part(C.build_steps(dict(foliage_hue=30)))
    # skin in two kinds of light: each pick covers its own, and one saved by 1.13.0 still works
    ra = tuple(np.float32([[v, v + d]]) for v, d in zip((0.46, -0.26, -0.5), (0.36, -0.08, -1.6)))
    one, two = [0.46, -0.26, -0.5], [0.82, -0.34, -2.1]
    w1, w2 = G.skin_weight(ra, [one])[0], G.skin_weight(ra, [one, two])[0]
    assert w1[0] > 0.99 and w1[1] < 0.05 and w2.min() > 0.99, (w1, w2)
    assert np.array_equal(G.skin_weight(ra, one), G.skin_weight(ra, [one]))
    old, new = (C.build_steps({"skin": s}) for s in (pick, [pick]))
    assert old == new
    # a painted area: protected only there, or (begun by erasing) everywhere but there
    here = {"base_wh": (w, h), "ref": (w, h)}

    def stroke(x, y, erase=False, r=45):
        return {"pts": [[x - w / 2, y - h / 2]], "r": r, "feather": 0.3, "strength": 1.0, "erase": erase}

    def painted(ctx, *strokes, **kw):
        st = C.build_steps(dict(aero.get("params") or {}, skin=pick, skin_area=list(strokes), **kw), aero["steps"])
        c = C.measure(st, a, w, ctx)
        return st, c, C.run_steps(a.copy(), st, dict(c, scale=1.0, full_width=w, origin=(0, 0)))
    face, door = (slice(285, 315), slice(305, 335)), (slice(285, 315), slice(385, 415))
    everywhere = run(skin=pick)[2]

    def near(x, y, area):
        return np.abs(x[area] - y[area]).mean()
    apart = near(everywhere, look, door)
    assert apart > 0.05
    _st, _c, only = painted(here, stroke(320, 300))
    assert near(only, everywhere, face) < 1e-3 and near(only, look, door) < 1e-3
    _st, _c, but = painted(here, stroke(400, 300, True))
    assert near(but, everywhere, face) < 1e-3 and near(but, look, door) < 1e-3
    _st, _c, again = painted(here, stroke(400, 300, True), stroke(400, 300))
    assert near(again, everywhere, door) < 1e-3
    # no area: the very same recipe as before 1.19; one from a photo of another shape is left out
    assert C.build_steps({"skin": pick, "skin_area": []}) == C.build_steps({"skin": pick})
    assert "skin_area" not in C.build_steps({"skin": pick})[0]
    assert np.array_equal(painted(dict(here, ref=(h, w)), stroke(320, 300))[2], everywhere)
    # in bands, in a crop, half size, and straightened and cropped as on the whole photo
    st, c, _x = painted(here, stroke(320, 300), stroke(350, 330, True, 20))
    full = C.run_steps(C.to_float(u), st, dict(c, scale=1.0, full_width=w, origin=(0, 0)))
    assert np.abs(C.render_full(u, st, c, rows=90, workers=2) - full).max() < 2e-3
    mg = C.step_margin(st, w, 1.0)
    part = C.run_steps(C.to_float(u)[250 - mg:350 + mg, 270 - mg:400 + mg], st,
                       dict(c, scale=1.0, full_width=w, origin=(270 - mg, 250 - mg)))
    assert np.abs(part[mg:-mg, mg:-mg] - full[250:350, 270:400]).max() < 2e-3
    f = next(s for s in st if s["op"] == "foliage")
    big = C.skin_shown(a, f, dict(c, scale=1.0, origin=(0, 0)))
    half = C.skin_shown(cv2.resize(a, (w // 2, h // 2), interpolation=cv2.INTER_AREA), f, dict(c, scale=0.5, origin=(0, 0)))
    assert big[face].min() > 0.9 and big[door].max() < 0.01
    assert np.abs(cv2.resize(big, (w // 2, h // 2), interpolation=cv2.INTER_AREA) - half).mean() < 0.01
    p = dict(C.default_params(), spots_ref=[w, h], angle=4.0, crop=[0.3, 0.4, 0.8, 0.95])
    cut = C.prepare(a, p)
    turned = C.skin_shown(cut, f, dict(C.mask_context(p, w, h), scale=1.0, origin=(0, 0)))
    want = C.prepare(np.dstack([big] * 3), p)[..., 0]
    assert turned.shape == want.shape and np.abs(turned - want).mean() < 0.01 and want.max() > 0.9
    # nothing to tell apart (a grey card): nothing is called foliage
    assert G.foliage_stats(np.full((60, 80, 3), 0.4, np.float32))["on"] == 0


@check("black and white from the sensor: finer than the colour route, no checkerboard, same brightness")
def _():
    import types
    rng = np.random.default_rng(1)

    def raw(cam):
        h, w = cam.shape[:2]
        c = np.zeros((h, w), np.uint8)
        c[0::2, 1::2] = c[1::2, 0::2] = 1
        c[1::2, 1::2] = 2
        m = np.take_along_axis(cam, c[..., None].astype(int), 2)[..., 0]
        m = np.clip(m + rng.normal(0, 0.002, m.shape), 0, 1)
        return types.SimpleNamespace(
            raw_image_visible=(m * 16383).astype(np.uint16), raw_colors_visible=c, black_level_per_channel=[0] * 4,
            white_level=16383, color_desc=b"RGBG", camera_whitebalance=[1, 1.8, 1.6, 1.8], rgb_xyz_matrix=np.zeros((4, 3)),
            sizes=types.SimpleNamespace(flip=0))
    h = w = 400
    t = cv2.resize(rng.random((800, 800)).astype(np.float32), (w, h), interpolation=cv2.INTER_AREA)
    t = 0.1 + 0.6 * (t - t.min()) / np.ptp(t)
    resp = np.array([1, 0.55, 0.62], np.float32)
    wb = [1, 1.8, 1.6]
    r = raw(t[..., None] * resp)
    truth = t * float((resp * wb).mean())
    colour = (H.demosaic_u16(r) / 65535.0 * wb).mean(2)
    got = H.mono_camera(r, wb)

    def err(x):
        return float(np.sqrt(np.mean((np.clip(x, 0, 1) - np.clip(truth, 0, 1))[20:-20, 20:-20] ** 2)))
    e = err(got), err(colour)
    assert e[0] < 0.75 * e[1], e
    # two flat colours next to each other, one of them clipped: smooth, and as bright as the colour route
    two = np.empty((h, w, 3), np.float32)
    two[:, :200], two[:, 200:] = (0.4, 0.1, 0.05), (0.98, 1.2, 0.7)
    r = raw(two)
    got = H.mono_camera(r, wb, headroom=2.0) * 2
    ref = (H.demosaic_u16(r) / 65535.0 * wb).mean(2)
    phase = [got[i::2, j::2][20:-20, 5:90].mean() for i in (0, 1) for j in (0, 1)]
    assert max(phase) - min(phase) < 0.003, phase
    assert np.abs(cv2.blur(got - ref, (9, 9)))[:, 5:-5].max() < 0.02
    out = H.render_mono(r, 16, wb, 2.0)
    assert out.dtype == np.uint16 and out.shape == (h, w, 3) and (out[..., 0] == out[..., 2]).all()
    return f"error {e[0]:.3f}, colour route {e[1]:.3f}"


@check("black and white from the sensor: thumbnail matches, reloads, batch, undo")
def _():
    from PySide6 import QtWidgets
    import ir_hotpixel_fix as H_
    from unveil import develop_store as DS
    from unveil import develop_tab as DV
    from unveil import ir_thumbs as IT
    f = TMP / "monosensor.NEF"
    f.write_bytes(b"x" * 100)
    real, clean = H_.RawFrame, C.clean_raw_frame
    C.clean_raw_frame = lambda *a: 0
    H_.RawFrame = _fake_raw(6)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    class Main(QtWidgets.QWidget):
        def status_text(self):
            return ""
    try:
        full, info = C.load_photo(f, headroom=C.RAW_HEADROOM, denoise=False, mono=True)
        assert info["mono"] and (full[..., 0] == full[..., 1]).all()
        small, w, h = IT.small_raw(f, "as-shot", 200, mono=True)
        assert (h, w) == full.shape[:2]
        ref = cv2.resize(full, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_AREA)
        assert np.abs(ref.astype(float) - small)[5:-5, 5:-5].mean() < 700
    finally:
        H_.RawFrame, C.clean_raw_frame = real, clean
    calls = []

    def fake(path, mp=None, raw_wb="as-shot", headroom=1.0, soft_gamut=False, mono=False, **k):
        calls.append(mono)
        return (scene(300, 200).astype(np.uint16) * 60), {"path": str(path), "name": Path(path).name, "kind": "raw",
                                                          "headroom": headroom, "soft_gamut": soft_gamut, "mono": mono}
    load, C.load_photo = C.load_photo, fake
    dv = DV.DevelopTab(Main())

    def wait():
        t0 = time.time()
        while dv.loading and time.time() - t0 < 20:
            app.processEvents()
            time.sleep(0.01)
        assert not dv.loading
    try:
        dv.load(f)
        wait()
        assert calls == [False] and not dv.sensor_chk.isChecked()
        dv.sensor_chk.click()
        wait()
        assert calls == [False, True] and dv.src_info["mono"]
        dv._commit_edit()
        dv.undo()
        wait()
        assert calls[2:] == [False] and not dv.sensor_chk.isChecked(), calls
        dv.redo()
        wait()
        assert calls[3:] == [True], calls
        dv.apply_preset(next(p["name"] for p in C.BUILTIN_PRESETS if p["name"].startswith("Red/blue swap")))
        assert dv.params["mono_raw"] and not dv.loading
        dv.flush_settings()
        assert DS.get(f)["params"]["mono_raw"] and dv._predict_decoding(f)[1]
        dv.reset_all()
        wait()
        assert calls[4:] == [False] and not dv.params["mono_raw"], calls
        got = []
        C.load_photo = lambda *a, **k: got.append(k.get("mono")) or (scene(300, 200).astype(np.uint16) * 60, {})
        from unveil import batch as BT
        BT.develop_one(f, {"params": {"mono_raw": True}}, TMP / "monosensor.png")
        assert got == [True]
    finally:
        C.load_photo = load
        DS.forget(f)
        dv.close()


@check("fill an area: from the surroundings, real pixels, repeatable, any size")
def _():
    import ir_fill as FL
    import ir_retouch as R
    rng = np.random.default_rng(5)
    h, w = 500, 700
    y, x = np.mgrid[:h, :w].astype(np.float32)
    stripes = 0.45 + 0.15 * np.sin(2 * np.pi * (x + y) / 24)
    a = np.dstack([stripes, 0.8 * stripes, 0.3 + 0.2 * y / h]).astype(np.float32)
    a += rng.normal(0, 0.01, a.shape).astype(np.float32)
    hole = np.zeros((h, w), bool)
    hole[200:290, 300:390] = True
    b = a.copy()
    b[hole] = (0.05, 0.9, 0.05)
    out = FL.fill(b, hole)
    assert np.array_equal(out[~hole], b[~hole]) and np.array_equal(out, FL.fill(b, hole))
    e = float(np.sqrt(np.mean((out[hole] - a[hole]) ** 2)))
    flat = float(np.sqrt(np.mean((a[hole].mean(0) - a[hole]) ** 2)))
    assert e < 0.6 * flat, (e, flat)                                  # the stripes go on through it
    noise = out[hole].reshape(90, 90, 3)
    assert (noise - cv2.GaussianBlur(noise, (0, 0), 1.2)).std() > 0.5 * 0.008      # with their grain
    assert not np.array_equal(out, FL.fill(b, hole, 1))
    # a smooth sky getting darker: no step at the border
    sky = np.repeat((0.7 - 0.4 * x / w)[..., None], 3, 2) + rng.normal(0, 0.003, a.shape).astype(np.float32)
    s2 = sky.copy()
    s2[hole] = 0
    assert np.abs(cv2.blur(FL.fill(s2, hole) - sky, (15, 15)))[hole].max() < 0.02
    # degenerate: at the corner, nearly everything, tiny photo
    for box in ((0, 60, 0, 60), (0, 499, 0, 699), (240, 243, 0, 700)):
        m = np.zeros((h, w), bool)
        m[box[0]:box[1], box[2]:box[3]] = True
        assert np.isfinite(FL.fill(b, m)).all()
    m = np.zeros((14, 14), bool)
    m[5:8, 5:8] = True
    assert np.isfinite(FL.fill(b[:14, :14], m)).all()
    # as a spot: full size (16-bit) and a half-size copy, moved with its place
    u = (np.clip(b, 0, 1) * 65535).astype(np.uint16)
    sp = {"kind": "fill", "x": -5.0, "y": -5.0, "r": 45, "strokes": [{"pts": [[-20, -20], [20, -20], [20, 20], [-20, 20]], "r": 36}]}
    got = R.apply_spots(u, [sp], (w, h))
    assert got.dtype == np.uint16 and np.abs(got[hole].astype(float) / 65535 - a[hole]).mean() < 0.12
    assert np.array_equal(got[:100], u[:100])
    n = len(FL._KEPT)
    assert np.array_equal(got, R.apply_spots(u, [sp], (w, h))) and len(FL._KEPT) == n, "remembered"
    half = R.apply_spots(cv2.resize(u, (w // 2, h // 2), interpolation=cv2.INTER_AREA), [sp], (w, h))
    assert half[105:140, 155:190, 1].max() < 0.75 * 65535, "the green is gone there too"
    return f"error {e:.3f} (flat: {flat:.3f})"


@check("Develop: paint to fill, try again, take back; pick skin with the mouse")
def _():
    from PySide6 import QtCore, QtGui, QtWidgets
    from unveil import develop_store as DS
    from unveil import develop_tab as DV
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    Qt = QtCore.Qt

    class Main(QtWidgets.QWidget):
        def status_text(self):
            return ""
    f = TMP / "fillme.png"
    a = _colour_scene()
    a[60:80, 100:120] = (0.9, 0.1, 0.9)
    cv2.imwrite(str(f), (a * 65535).astype(np.uint16)[..., ::-1])
    dv = DV.DevelopTab(Main())
    dv.resize(1300, 900)

    def wait(done, what=""):
        t0 = time.time()
        while not done() and time.time() - t0 < 30:
            app.processEvents()
            time.sleep(0.01)
        assert done(), what

    def mouse(kind, ix, iy, button=Qt.LeftButton):
        c = dv.canvas
        X, Y = c.to_screen(ix, iy)
        e = QtGui.QMouseEvent(getattr(QtCore.QEvent, "MouseMove" if kind == "Move" else f"MouseButton{kind}"),
                              QtCore.QPointF(X, Y), c.mapToGlobal(QtCore.QPointF(X, Y)),
                              Qt.NoButton if kind == "Move" else button,
                              Qt.NoButton if kind == "Release" else button, Qt.NoModifier)
        app.sendEvent(c, e)

    def stroke(*pts):
        ver = dv.src_ver
        mouse("Press", *pts[0])
        for p in pts[1:]:
            mouse("Move", *p)
        mouse("Release", *pts[-1])
        wait(lambda: dv.src_ver > ver, "filled")

    def magenta():
        p = C.to_float(dv.src)[62:78, 102:118]
        return float((p[..., 0] - p[..., 1]).mean())
    try:
        dv.show()
        dv.load(f)
        wait(lambda: not dv.loading and dv.src is not None)
        dv.show_tool("retouch")
        app.processEvents()
        assert dv.canvas.tool is dv.spot_tool
        dv.fill_btn.click()
        assert dv.canvas.tool is dv.fill_tool and not dv.spot_btn.isChecked()
        dv.fill_size_row.set_value(1.5)
        assert magenta() > 0.6
        stroke((104, 70), (110, 70), (116, 70))
        sp, = dv.params["spots"]
        assert sp["kind"] == "fill" and len(sp["strokes"]) == 1
        stroke((100, 60), (120, 60), (120, 80), (100, 80))            # touching: the same area
        assert len(dv.params["spots"]) == 1 and len(sp["strokes"]) == 2 and magenta() < 0.05, magenta()
        assert dv.fill_tool.busy is None
        stroke((400, 40), (420, 40))
        assert len(dv.params["spots"]) == 2
        dv.canvas.repaint()
        mouse("Press", *dv.fill_view()[1][1:3], Qt.RightButton)
        assert len(dv.params["spots"]) == 1
        ver = dv.src_ver
        dv.fill_again()
        assert dv.params["spots"][0]["try"] == 1
        wait(lambda: dv.src_ver > ver)
        dv._commit_edit()
        dv.undo()
        assert "try" not in dv.params["spots"][0]
        dv.spot_btn.click()                                           # among the ordinary spots: moves, keeps its size
        dv.select_spot(0)
        dv.change_spot_size(2)
        assert dv.canvas.tool is dv.spot_tool and not dv.fill_btn.isChecked()
        assert dv.params["spots"][0]["kind"] == "fill" and dv.params["spots"][0]["r"] == sp["r"]
        dv.fill_btn.click()
        dv.keyPressEvent(QtGui.QKeyEvent(QtCore.QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        assert dv.canvas.tool is None and not dv.fill_btn.isChecked()
        # skin
        dv.show_tool("adjust")
        assert not dv.skin_del.isEnabled()
        dv.skin_btn.click()
        assert dv.canvas.picking
        dv._picked(120, 330)
        assert len(dv.params["skin"]) == 1 and dv.skin_del.isEnabled() and dv.skin_btn.text() == "Add skin"
        dv.skin_btn.click()                                      # another place, in other light
        dv._picked(300, 100)
        assert [len(p) for p in dv.params["skin"]] == [3, 3] and dv.skin_btn.text() == "Add skin"
        keep = [list(p) for p in dv.params["skin"]]
        dv.apply_preset(next(n for n in dv._all_looks() if "erochrome" in n))
        assert dv.params["skin"] == keep, "stays with the photo"
        dv.sliders["foliage_hue"].set_value(30, quiet=False)
        dv.flush_settings()
        got = DS.get(f)["params"]
        assert got["skin"] == keep and got["foliage_hue"] == 30 and got["spots"][0]["kind"] == "fill"
        # the area where it is protected
        dv.skin_paint_btn.click()
        assert dv.canvas.tool is dv.skin_tool and dv.skin_paint_btn.isChecked() and not dv.skin_clear_btn.isEnabled()

        def drag(*pts, button=Qt.LeftButton):
            mouse("Press", *pts[0], button)
            for q in pts[1:]:
                mouse("Move", *q, button)
            mouse("Release", *pts[-1], button)
        H_, W = dv.src.shape[:2]
        drag((-400, 30), (-420, 40))                              # beside the photo: nothing
        assert dv.params["skin_area"] == []
        drag((100, 300), (140, 330))
        drag((120, 330), button=Qt.RightButton)
        one, two = dv.params["skin_area"]
        assert not one["erase"] and two["erase"] and abs(one["pts"][0][0] - (100 - W / 2)) < 1.5
        size = dv.skin_brush_row.value()
        for k in (Qt.Key_BracketRight, Qt.Key_X):
            app.sendEvent(dv.canvas, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, k, Qt.NoModifier, "]" if k != Qt.Key_X else "x"))
        assert dv.skin_brush_row.value() > size and dv.skin_erase_chk.isChecked()
        dv.skin_erase_chk.setChecked(False)
        dv._commit_edit()
        assert dv._committed.what == "Protected skin area", dv._committed.what
        dv.skin_show_chk.setChecked(True)
        assert dv.req["skin_show"] if dv.req else True
        dv.keyPressEvent(QtGui.QKeyEvent(QtCore.QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        assert dv.canvas.tool is None and not dv.skin_paint_btn.isChecked()
        dv.apply_preset(next(n for n in dv._all_looks() if "erochrome" in n))
        assert dv.params["skin_area"] == [one, two], "stays with the photo"
        dv.flush_settings()
        assert DS.get(f)["params"]["skin_area"] == [one, two]
        dv.clear_skin_area()
        assert dv.params["skin_area"] == [] and not dv.skin_clear_btn.isEnabled()
        dv._commit_edit()
        dv.undo()
        assert dv.params["skin_area"] == [one, two]
        dv.skin_paint_btn.click()
        dv.show_tool("masks")
        assert dv.canvas.tool is None and not dv.skin_paint_btn.isChecked() and not dv.skin_show_chk.isChecked()
        dv.show_tool("adjust")
        dv.skin_paint_btn.click()
        dv.remove_skin()
        assert dv.params["skin"] is None and dv.skin_btn.text() == "Pick skin"
        assert dv.params["skin_area"] == [] and dv.canvas.tool is None and not dv.skin_paint_btn.isEnabled()
        wait(lambda: not dv.req_event.is_set())
    finally:
        dv.close()
        DS.forget(f)


def _eye(glow, r=20, cast=(1, 1, 1), iris=(0.30, 0.17, 0.10), lid=False):
    """A drawn eye with a pupil of radius r in the middle, on skin."""
    S, k = int(r * 14), 4
    im = np.empty((S * k, S * k, 3), np.float32)
    im[:] = (0.80, 0.60, 0.50)
    m = S * k // 2
    cv2.ellipse(im, (m, m), (int(4 * r * k), int(2.3 * r * k)), 0, 0, 360, (0.85, 0.82, 0.80), -1)
    cv2.circle(im, (m, m), int(2 * r * k), iris, -1)
    cv2.circle(im, (m, m), int(r * k), glow, -1)
    cv2.circle(im, (m + int(0.35 * r * k), m - int(0.35 * r * k)), int(0.18 * r * k), (1, 1, 1), -1)
    if lid:
        im[:m - int(0.5 * r * k)] = (0.80, 0.60, 0.50)
    im = cv2.resize(im, (S, S), interpolation=cv2.INTER_AREA) * np.float32(cast)
    return np.clip(im + np.random.default_rng(1).normal(0, 0.008, im.shape), 0, 1).astype(np.float32)


@check("red eyes: found from a click and darkened, also in infrared; iris, eyelid and catchlight stay")
def _():
    import ir_redeye as E
    import ir_retouch as R
    ir = (1, 0.35, 0.4)                                       # red all over, as before the white balance
    looks = {"red": (0.75, 0.12, 0.12), "dim red": (0.30, 0.05, 0.06), "white": (0.90, 0.85, 0.88), "green": (0.4, 0.9, 0.5)}
    for name, glow in looks.items():
        for r in (6, 20, 60):
            for cast in ((1, 1, 1), ir):
                for lid in (False, True) if "red" in name else (False,):
                    a = _eye(glow, r, cast, lid=lid)
                    m = a.shape[0] / 2
                    for size in (0.6, 1, 2):                  # the search circle needn't fit
                        got = E.find_pupil(a, m + 0.2 * r, m + 0.3 * r, r * size)
                        assert got and np.hypot(got[0] - m, got[1] - m) < 0.35 * r and 0.75 * r < got[2] < 1.35 * r, \
                            (name, r, cast, lid, size, got)
                    sp = {"x": got[0] - m, "y": got[1] - m, "r": got[2], "kind": "eye"}
                    out = R.apply_spots(a, [sp], a.shape[1::-1])
                    d = np.hypot(*(np.mgrid[0:a.shape[0], 0:a.shape[1]] - m))
                    yy = np.mgrid[0:a.shape[0], 0:a.shape[1]][0] - m
                    pupil = (d < 0.75 * r) & (yy > 0.1 * r)
                    assert out[pupil].max(1).mean() < 0.22, (name, r, cast, out[pupil].mean(0))
                    far = (d > 1.6 * r) | (lid & (yy < -0.75 * r))
                    assert np.abs(out - a)[far].max() < 0.02, (name, r, cast, lid, "changed beside the pupil")
                    if not lid and r > 6:
                        c = int(m + 0.35 * r), int(m - 0.35 * r)
                        assert np.abs(out[c[1], c[0]] - a[c[1], c[0]]).max() < 0.05, (name, "the catchlight went")
    # photos of every kind, at the edge, at another size, and nothing to find
    a = _eye(looks["red"])
    h = a.shape[0]
    sp = {"x": 0, "y": 0, "r": 21, "kind": "eye"}
    ref = R.apply_spots(a, [sp], (h, h))
    for t, top in ((np.uint8, 255), (np.uint16, 65535)):
        b = (a * top + 0.5).astype(t)
        out = R.apply_spots(b, [sp], (h, h))
        assert out.dtype == t and np.abs(out / top - ref).max() < 0.02
        assert E.find_pupil(b, h / 2, h / 2, 20)
    half = R.apply_spots(cv2.resize(a, (h // 2, h // 2), interpolation=cv2.INTER_AREA), [sp], (h, h))
    assert half[h // 4 + 3, h // 4].max() < 0.22
    for x, y in ((-h / 2, -h / 2), (h / 2 - 1, 0), (0, h / 2 - 1)):
        out = R.apply_spots(a, [dict(sp, x=x, y=y)], (h, h))
        assert np.isfinite(out).all()
        E.find_pupil(a, x + h / 2, y + h / 2, 20)
    assert E.find_pupil(np.full((200, 200, 3), 0.5, np.float32), 100, 100, 20) is None
    assert E.find_pupil(_eye((0.04, 0.03, 0.03)), 145, 145, 20) is None, "a dark pupil needs nothing"
    assert E.find_pupil(np.zeros((3, 3, 3), np.uint8), 1, 1, 20) is None


@check("Develop: Fix red eyes: click, resize, take back, remembered, thumbnail and history (needs Qt)")
def _():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    Qt = QtCore.Qt
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import develop_store as DS, develop_tab as DV, edit_history as EH, ir_thumbs as IT

    class Main(QtWidgets.QWidget):
        def __getattr__(self, k):
            if k in ("status_text", "set_status"):
                return lambda *a: ""
            raise AttributeError(k)
    f = TMP / "redeye.png"
    a = _eye((0.75, 0.12, 0.12))
    h = a.shape[0]
    cv2.imwrite(str(f), (a * 65535).astype(np.uint16)[..., ::-1])
    dv = DV.DevelopTab(Main())
    dv.resize(1300, 900)
    said = []
    dv.status.connect(said.append)

    def wait(done, what=""):
        t0 = time.time()
        while not done() and time.time() - t0 < 30:
            app.processEvents()
            time.sleep(0.01)
        assert done(), what

    def press(ix, iy, button=Qt.LeftButton):
        c, ver = dv.canvas, dv.src_ver
        X, Y = c.to_screen(ix, iy)
        for kind, held in (("Press", button), ("Release", Qt.NoButton)):
            app.sendEvent(c, QtGui.QMouseEvent(getattr(QtCore.QEvent, f"MouseButton{kind}"), QtCore.QPointF(X, Y),
                                               c.mapToGlobal(QtCore.QPointF(X, Y)), button, held, Qt.NoModifier))
        wait(lambda: dv.src_ver > ver, "redone")

    def pupil():
        return float(C.to_float(dv.src)[h // 2 + 4:h // 2 + 10, h // 2 - 4:h // 2 + 4, 0].mean())
    try:
        dv.show()
        dv.load(f)
        wait(lambda: not dv.loading and dv.src is not None)
        dv.show_tool("retouch")
        app.processEvents()
        assert dv.spot_btn.isChecked() and not dv.eye_btn.isChecked()
        dv.eye_btn.click()
        assert dv.canvas.tool is dv.spot_tool and dv.eye_btn.isChecked() and not dv.spot_btn.isChecked()
        assert dv.kind_box.currentText() == "Red eye"
        dv.size_row.set_value(12)
        assert pupil() > 0.7
        press(h / 2 + 4, h / 2 + 5)
        sp, = dv.params["spots"]
        assert sp["kind"] == "eye" and abs(sp["x"]) < 4 and abs(sp["y"]) < 4 and 16 < sp["r"] < 26 and "sx" not in sp, sp
        assert pupil() < 0.2 and "Red eye fixed." in said and "1 red eye fixed" in dv.spots_lbl.text()
        dv.canvas.repaint()
        was = sp["r"]
        dv.change_spot_size(1.2)
        assert dv.params["spots"][0]["r"] > was
        dv.flush_settings()
        got = DS.get(f)
        assert got["params"]["spots"][0]["kind"] == "eye"
        assert EH.describe(dict(got, params=dict(got["params"], spots=[])), got) == "Red eye fixed"
        small = IT.draw(f, got, h)
        assert small[h // 2 + 6, h // 2, 0] < 60, "the thumbnail shows it"
        # Remove spots goes back to healing; the red eye stays what it is
        dv.spot_btn.click()
        assert dv.spot_btn.isChecked() and not dv.eye_btn.isChecked() and dv.kind_box.currentText() == "Heal"
        assert dv.params["spots"][0]["kind"] == "eye"
        press(30, 30)
        assert [s["kind"] for s in dv.params["spots"]] == ["eye", "heal"]
        assert dv.spots_lbl.text() == "1 spot removed (1 heal), 1 red eye fixed.", dv.spots_lbl.text()
        dv.eye_btn.click()
        press(h / 2, h / 2, Qt.RightButton)
        assert [s["kind"] for s in dv.params["spots"]] == ["heal"] and pupil() > 0.7
        press(h - 25, h - 25)                                    # plain skin: the circle as it is, and says so
        assert dv.params["spots"][-1]["kind"] == "eye" and any("No clear edge" in s for s in said)
        dv.fill_btn.click()
        assert not dv.eye_btn.isChecked() and dv.canvas.tool is dv.fill_tool
        dv.eye_btn.click()
        assert dv.eye_btn.isChecked() and not dv.fill_btn.isChecked()
        dv.eye_btn.click()
        assert dv.canvas.tool is None and not dv.eye_btn.isChecked()
        dv.show_tool("retouch")
        assert dv.spot_btn.isChecked() and dv.kind_box.currentText() == "Heal"
        wait(lambda: not dv.req_event.is_set())
    finally:
        dv.close()
        DS.forget(f)


@check("export choices: colours stay the same in every space, sharpening, watermark, names")
def _():
    import io
    from PIL import Image, ImageCms
    import ir_export as X
    from unveil import export_opts as EO
    img = cv2.GaussianBlur(cv2.cvtColor(scene(600, 400, 3), cv2.COLOR_BGR2RGB), (0, 0), 1).astype(np.float32) / 255
    img[:4, :4], img[:4, 4:8], img[:4, 8:12] = 0, 1, 0.5
    srgb = ImageCms.createProfile("sRGB")
    for space in X.SPACES:                                   # read back by another colour engine
        out = X.convert(img, space)
        assert np.ptp(out[2, 10]) < 1e-4 and out[2, 6].min() > 0.9999 and out[2, 2].max() < 1e-6, "greys got a tint"
        pr = ImageCms.getOpenProfile(io.BytesIO(X.icc_profile(space)))
        back = ImageCms.profileToProfile(Image.fromarray((out * 255 + 0.5).astype(np.uint8)), pr, srgb, renderingIntent=1)
        e = np.abs(np.asarray(back, np.float32) - img * 255)
        assert e.mean() < 1 and np.percentile(e, 99) < 5, (space, e.mean(), np.percentile(e, 99))
        assert space == "srgb" or np.abs(out - img).mean() > 0.005, space
    # sharpening: stronger edges, flat areas untouched, no wide halos
    edge = np.full((60, 60, 3), 0.3, np.float32)
    edge[:, 30:] = 0.6
    soft = cv2.GaussianBlur(edge, (0, 0), 1)
    last = np.abs(np.diff(soft[30, :, 0])).max()
    for k in EO.STRENGTH:
        s = X.sharpen(soft, "matte", k)
        now = np.abs(np.diff(s[30, :, 0])).max()
        assert now > last and np.allclose(s[:, :20], 0.3, atol=1e-4) and 0.2 < s.min() and s.max() < 0.7, k
        last = now
    assert np.array_equal(X.sharpen(img, "off"), img)
    # watermark: in the right corner, readable on dark and light, never larger than the photo
    for ground in (0.1, 0.9):
        flat = np.full((300, 500, 3), ground, np.float32)
        o = EO.clean({"mark": "text", "mark_text": "\u00a9 Zo\u00eb \u0391\u03b2", "mark_size": 10, "mark_opacity": 100})
        got = X.watermark(flat.copy(), o["mark_text"], size=10, opacity=100)
        ys, xs = np.nonzero(np.abs(got - flat).max(2) > 0.4)
        assert len(ys) and ys.min() > 200 and xs.min() > 250 and ys.max() < 295 and xs.max() < 495, (ys, xs)
        assert (got.max() > 0.95) if ground < 0.5 else (got.min() < 0.05)
        for pos in EO.POSITIONS:
            X.watermark(flat.copy(), "long text " * 20, pos=pos, size=50)
            X.watermark(np.full((3, 4, 3), 0.5, np.float32), "tiny", pos=pos)
    logo = np.zeros((20, 40, 4), np.uint8)
    logo[:, 20:] = (0, 0, 255, 255)                          # BGRA: the right half red, the left half clear
    f = TMP / "logo.png"
    cv2.imwrite(str(f), logo)
    got = X.watermark(np.full((200, 300, 3), 0.5, np.float32), picture=f, pos="tl", size=20, opacity=50)
    assert np.allclose(got[26, 20], 0.5, atol=0.01) and np.allclose(got[26, 70], (0.75, 0.25, 0.25), atol=0.01), got[26, 70]
    # what is remembered, and what stops a save
    assert EO.clean({"space": "x", "mark_size": "9", "mark_opacity": 1e9, "meta": None, "other": 1}) == \
        dict(EO.DEFAULTS, mark_size=9.0, mark_opacity=100)
    assert EO.plain(EO.DEFAULTS) and EO.plain(None) and EO.suffix(EO.DEFAULTS) == ""
    assert not EO.plain(o) and EO.suffix(dict(o, space="p3", sharpen="screen")) == "_P3_screen_mark"
    assert EO.problem(EO.clean({"mark": "text"})) and EO.problem(EO.clean({"mark": "picture", "mark_file": "no.png"}))
    assert not EO.problem(o) and not EO.problem(EO.clean({"mark": "picture", "mark_file": str(f)}))


@check("export choices: profile and metadata in JPEG, PNG and TIFF; the defaults change nothing")
def _():
    import io
    from PIL import Image, ImageCms
    import ir_export as X
    import ir_meta as M
    from unveil import batch as BT, export_opts as EO, lenses as LN
    d = TMP / "exportopts"
    d.mkdir(exist_ok=True)
    src = d / "IMG_0700.JPG"
    main, sub = X.exif_tags({"make": "Canon", "model": "Canon EOS R6m2", "lens": "RF 24-105", "iso": 400, "fnumber": 5.6,
                             "focal": 35, "exposure": 1 / 250, "taken": "2026:05:01 12:00:00", "author": "Camera Owner"})
    gps = (0x8825, 4, 1, b"\0\0\0\0")
    cv2.imwrite(str(src), scene(600, 400, 5))
    X.embed(src, exif=X.exif_block([*main, gps], sub))
    m = M.read(src)
    assert (m["camera"], m["iso"], m["fnumber"], m["lens"], m["taken"]) == \
        ("Canon EOS R6m2", 400, 5.6, "RF 24-105", "2026:05:01 12:00:00") and abs(m["exposure"] - 1 / 250) < 1e-9, m
    cur = {"params": C.default_params(), "steps": [], "look": "Test"}
    entry = [{"path": src, "twin": None, "outputs": [], "tag": ""}]

    def pixels(f):
        return cv2.imread(str(f), cv2.IMREAD_UNCHANGED | cv2.IMREAD_IGNORE_ORIENTATION)
    exiftool, H._EXIFTOOL[:] = list(H._EXIFTOOL), [None]              # as on a computer without it
    try:
        for ext in (".jpg", ".png", ".tif"):
            LN._META.clear()
            a = BT.develop_one(src, cur, d / f"a{ext}")
            b = BT.develop_one(src, cur, d / f"b{ext}", options=dict(EO.DEFAULTS))
            assert a.read_bytes() == b.read_bytes(), "the defaults changed the file"
            with Image.open(a) as im:
                assert "icc_profile" not in im.info and not im.getexif().get(0x0110)
            o = EO.clean({"space": "srgb_icc", "meta": "camera", "copyright": "2026 Zo\u00eb"})
            todo, _left = BT.plan(entry, cur, BT.CURRENT_ALL, out_dir=d / "out", ext=ext, options=o)
            done, failed = BT.develop_many(todo, options=o)
            assert not failed, failed
            c = done[0]
            assert np.array_equal(pixels(a), pixels(c)), "the picture itself changed"
            with Image.open(c) as im:
                im.load()
                assert im.info["icc_profile"] == X.icc_profile("srgb")
                ex, sub_ = im.getexif(), im.getexif().get_ifd(0x8769)
                assert ex[0x0110] == "Canon EOS R6m2" and ex[0x013B] == "Camera Owner" and 0x8825 not in ex, dict(ex)
                assert sub_[0x8827] == 400 and float(sub_[0x829D]) == 5.6 and sub_[0xA001] == 1, sub_
            got = M.read(c)
            assert got["copyright"] == "2026 Zo\u00eb" and got["taken"] == m["taken"] and got["lens"] == m["lens"], got
            o = EO.clean({"space": "adobe", "sharpen": "screen", "mark": "text", "mark_text": "Me", "meta": "copyright",
                          "author": "Me"})
            todo, _left = BT.plan(entry, cur, BT.CURRENT_ALL, out_dir=d / "out", ext=ext, options=o)
            assert todo[0][2].name == f"IMG_0700_Test_AdobeRGB_screen_mark{ext}", todo[0][2]
            c = BT.develop_many(todo, options=o)[0][0]
            got = M.read(c)
            assert got["author"] == "Me" and not got["camera"] and not got["taken"], got
            with Image.open(c) as im:
                name = ImageCms.getProfileDescription(ImageCms.getOpenProfile(io.BytesIO(im.info["icc_profile"])))
            assert "Adobe" in name and not np.array_equal(pixels(a), pixels(c))
            c = BT.develop_one(src, cur, d / f"none{ext}", options=EO.clean({"meta": "none", "author": "Me"}))
            with Image.open(c) as im:
                assert not {0x0110, 0x013B, 0x8769} & set(im.getexif()) and "icc_profile" not in im.info
    finally:
        H._EXIFTOOL[:] = exiftool
    if not H._exiftool():
        return "ExifTool not installed: copying with it not tested"
    for ext in (".jpg", ".png", ".tif"):
        c = BT.develop_one(src, cur, d / f"all{ext}", options=EO.clean({"space": "p3", "author": "Me"}))
        with Image.open(c) as im:
            assert im.info["icc_profile"] == X.icc_profile("p3"), "the profile was lost"
            assert im.getexif().get_ifd(0x8769)[0xA001] == 65535
        got = M.read(c)
        assert got["author"] == "Me" and got["camera"] == "Canon EOS R6m2" and got["iso"] == 400, got
    return "also with ExifTool"


@check("export choices: Develop's panel and Develop selected share them; a preview; saving (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from PIL import Image
    from unveil import develop_store as DS, export_opts as EO
    from unveil.app import MainWindow
    from unveil.library_tab import BatchDialog

    def wait(cond, secs=30):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False
    d = TMP / "exportui"
    d.mkdir(exist_ok=True)
    f = d / "IMG_0710.png"
    cv2.imwrite(str(f), scene(900, 600, 7))
    kept = core.load_state().get("export")
    core.save_state({"export": {}})
    ask, say = QtWidgets.QFileDialog.getSaveFileName, QtWidgets.QMessageBox.information
    w = MainWindow()
    try:
        w.resize(1100, 760)
        w.show()
        dv, asked, said = w.develop, [], []
        w.tabs.setCurrentWidget(dv)
        dv.load(f)
        assert wait(lambda: not dv.loading and dv.src is not None)
        dv.show_tool("export")
        c = dv.choices
        assert c.options() == EO.DEFAULTS and c.preview.isHidden() and c.strength.isHidden()
        c.mark_section.set_open(True)
        c.meta_section.set_open(True)
        c.mark.setCurrentIndex(c.mark.findData("text"))
        assert not c.text.isHidden() and c.file.parentWidget().isHidden() and not c.mark_section.mark.isHidden()

        def name(*a, **k):
            asked.append(Path(a[2]).name)
            return str(d / "saved.jpg"), ""
        QtWidgets.QFileDialog.getSaveFileName = staticmethod(name)
        QtWidgets.QMessageBox.information = staticmethod(lambda *a, **k: said.append(a[2]))
        dv.save_dialog()
        assert said and not asked, "saved without the watermark's text"
        c.text.setText("Me")
        c.sharpen.setCurrentIndex(c.sharpen.findData("screen"))
        c.space.setCurrentIndex(c.space.findData("p3"))
        assert wait(lambda: c._base is not None and c.preview._pm is not None), "no preview"
        app.processEvents()
        area = dv.page_areas["export"]
        assert area.widget().minimumSizeHint().width() <= area.viewport().width(), "wider than the panel"
        assert core.load_state()["export"]["mark_text"] == "Me"
        dv.save_dialog()
        assert wait(lambda: (d / "saved.jpg").is_file() and not dv._saving)
        assert asked[0].endswith("_P3_screen_mark.tif"), asked
        with Image.open(d / "saved.jpg") as im:
            assert b"Display P3" in im.info["icc_profile"]
        # layered files and videos are saved without them
        dv.fmt_box.setCurrentIndex(dv.fmt_box.count() - 1)
        assert not c.space.isEnabled() and not c.mark_section.isEnabled()
        dv.fmt_box.setCurrentIndex(0)
        assert c.space.isEnabled() and c.mark_section.isEnabled()
        # the same choices in Develop selected
        dlg = BatchDialog(w.library, 2, dv._snapshot(), photo=dv._mark_photo)
        o = dlg.options()["export"]
        assert o == c.options() and o["space"] == "p3" and o["mark_text"] == "Me"
        dlg.choices._reset(EO.MARK_KEYS)
        o = dlg.options()["export"]
        assert o["mark"] == "none" and o["mark_text"] == "" and o["space"] == "p3" and c.options()["mark"] == "text"
        dlg.close()
        EO.save(o)
        dv.show_tool("export")
        assert c.options() == o and c.mark_section.mark.isHidden()
    finally:
        QtWidgets.QFileDialog.getSaveFileName, QtWidgets.QMessageBox.information = ask, say
        core.save_state({"export": kept or {}})
        w.develop.close()
        DS.forget(f)
        w.close()


@check("shortcuts: defaults, own keys, clashes, reset and a damaged file")
def _():
    from unveil import shortcuts as SC
    keep = core.load_state().get("shortcuts")
    try:
        SC.reset_all()
        now = SC.current()
        assert all(now[a.id] == list(a.keys) and not SC.changed(a.id) for a in SC.ACTIONS), "defaults clash"
        assert len(SC.BY_ID) == len(SC.ACTIONS)
        # the keys people know from before they could be changed
        for place, keys in (("library", "0 1 2 3 4 5 R F1 F2 F3 F4 F5 C F11 Ctrl+Shift+C Ctrl+Shift+V Ctrl+R Ctrl+Shift+R"),
                            ("review", "K D U"),
                            ("develop", "L E C S M H Y J W Left Right F11 \\ Shift+Left Shift+Right Ctrl+Z Ctrl+Shift+Z "
                                        "Ctrl+Y Ctrl+E Ctrl+Shift+C Ctrl+Shift+V"),
                            ("paint", "[ ] X Del Backspace"), ("photo", "F 1 + = -"),
                            ("viewer", "F11 F Z + = - Left Right L Del Return 0 1 2 3 4 5 R")):
            assert all(SC.find(k, place) for k in keys.split()), place
        assert SC.find("Ctrl+Y", "develop") == "develop.redo" and SC.find("C", "library") == "library.compare"
        assert SC.find("C", "review") is None and SC.find("", "develop") is None
        # a clash is only where both keys work at once
        assert [a.id for _k, a in SC.clashes("develop.crop", ["L"])] == ["develop.look"]
        assert [a.id for _k, a in SC.clashes("develop.crop", ["X"])] == ["paint.erase"]
        assert [a.id for _k, a in SC.clashes("review.keep", ["F"])] == ["photo.fit"]
        assert not SC.clashes("library.compare", ["L"]) and not SC.clashes("develop.crop", ["C"])
        # taking a default key: its owner goes without, and gets it back when the taker is reset
        SC.set_keys("develop.crop", ["L", "Ctrl+K"])
        assert SC.find("L", "develop") == "develop.crop" and SC.current()["develop.look"] == []
        assert SC.changed("develop.look") and SC.find("C", "develop") is None
        SC.set_keys("develop.crop", ["C"])
        assert SC.find("L", "develop") == "develop.look" and not core.load_state()["shortcuts"]
        # taking a key someone chose
        SC.set_keys("develop.crop", ["Q", "T"])
        SC.set_keys("paint.erase", ["Q"])
        assert SC.current()["develop.crop"] == ["T"] and SC.find("Q", "develop", "paint") == "paint.erase"
        SC.set_keys("photo.fit", [])
        assert SC.current()["photo.fit"] == [] and SC.shown("photo.fit") == ""
        # still there after closing
        core.flush_state()
        core._STATE["data"] = None
        assert SC.current()["develop.crop"] == ["T"] and SC.current()["photo.fit"] == []
        # keys in texts
        assert SC.fill("Crop ({develop.crop})") == "Crop (T)" and SC.fill("Fit ({photo.fit})") == "Fit"
        assert SC.fill("a ({photo.fit}, or double-click)") == "a (no key, or double-click)"
        assert SC.fill("{\"x\": 1} {no.thing}") == "{\"x\": 1} no key"
        assert [SC.show(k) for k in ("Ctrl++", "+", "Del", "Shift+Return", "Ctrl+Shift+Z")] == \
            ["Ctrl++", "+", "Delete", "Shift+Enter", "Ctrl+Shift+Z"]
        for i, k in (("develop.crop", "Esc"), ("viewer.fit", "Tab"), ("develop.crop", "Space"), ("library.compare", "Up"),
                     ("library.compare", "Ctrl+A")):
            assert SC.refused(i, k), (i, k)
        assert not SC.refused("viewer.develop", "Space") and not SC.refused("library.compare", "A")
        SC.reset_all()
        assert SC.current() == now
        for bad in (["x"], {"develop.crop": "Q", "gone.away": ["Q"], "develop.look": [3, None, ""]}, "x"):
            core.save_state({"shortcuts": bad})
            got = SC.current()
            assert got["develop.crop"] == ["C"] and set(got) == set(now), bad
    finally:
        core.save_state({"shortcuts": keep or {}})
    return f"{len(SC.ACTIONS)} shortcuts"


@check("shortcuts: the window, and new keys at work in every tab (needs Qt)")
def _():
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtCore, QtGui, QtWidgets
        from PySide6.QtTest import QTest
    except ImportError:
        raise _Skip("PySide6 is not installed in this Python")
    from unveil import compare as CP, shortcuts as SC
    from unveil.app import MainWindow
    from unveil.shortcut_panel import ShortcutDialog
    from unveil.widgets import key_text, refresh_keys
    Qt = QtCore.Qt
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    ctrl, shift, alt, none = Qt.ControlModifier, Qt.ShiftModifier, Qt.AltModifier, Qt.NoModifier

    def ev(k, m=none, text="", kind=QtCore.QEvent.KeyPress, again=False):
        return QtGui.QKeyEvent(kind, k, m, text, again)
    for a in SC.ACTIONS:                     # written the way Qt writes them, or they would never match
        for k in a.keys:
            c = QtGui.QKeySequence(k)[0]
            assert key_text(ev(c.key(), c.keyboardModifiers())) == k, (a.id, k)
    assert key_text(ev(Qt.Key_Shift, shift)) == "" and key_text(ev(Qt.Key_Plus, shift, "+")) == "+"
    assert key_text(ev(Qt.Key_BracketLeft, ctrl | alt, "[")) == "[", "AltGr"
    assert key_text(ev(Qt.Key_BracketLeft, ctrl | alt)) == "Ctrl+Alt+["
    assert key_text(ev(Qt.Key_1, Qt.KeypadModifier, "1")) == "1" and key_text(ev(Qt.Key_Enter)) == "Return"

    keep = core.load_state().get("shortcuts")
    SC.reset_all()
    w = MainWindow()
    d = v = None
    try:
        w.show()
        w.activateWindow()
        dv = w.develop
        tip = dv.strip.btns["crop"].toolTip()
        assert tip.endswith("(C)") and w.review.keep_btn.text() == "Keep  (K)", tip
        done = []
        w.review.decide = done.append
        d = ShortcutDialog(w)
        d.show()
        d.activateWindow()
        app.processEvents()

        def pick(i):
            d.tree.setCurrentItem(d.items[i])
        # a free key
        pick("develop.crop")
        d.change()
        QTest.keyClick(d.catch, Qt.Key_Q)
        assert SC.current()["develop.crop"] == ["Q"] and d.items["develop.crop"].text(1) == "Q"
        assert dv.strip.btns["crop"].toolTip().endswith("(Q)") and not d.catch.listening
        # a key in use: nothing changes until the user says so
        d.change()
        QTest.keyClick(d.catch, Qt.Key_L)
        assert d.pending and "already used" in d.catch.text() and "Look" in d.catch.text() and not d.answer.isHidden()
        assert SC.current()["develop.crop"] == ["Q"]
        d.keep_btn.click()
        assert not d.pending and d.answer.isHidden() and SC.current()["develop.crop"] == ["Q"]
        d.change(add=True)
        QTest.keyClick(d.catch, Qt.Key_L)
        d.take_btn.click()
        assert SC.current()["develop.crop"] == ["Q", "L"] and d.items["develop.look"].text(1) == "None"
        assert "no keys now" in d.catch.text() and dv.strip.btns["look"].toolTip().endswith("actions")
        # keys that can't be used, and Esc
        d.change()
        QTest.keyClick(d.catch, Qt.Key_Tab)
        assert d.catch.listening and "can't be used" in d.catch.text()
        QTest.keyClick(d.catch, Qt.Key_Escape)
        assert not d.catch.listening and d.isVisible() and SC.current()["develop.crop"] == ["Q", "L"]
        # in Develop
        w.tabs.setCurrentWidget(dv)
        dv.show_tool("adjust")
        dv.keyPressEvent(ev(Qt.Key_C))
        assert dv.tool == "adjust", "the old key still works"
        dv.keyPressEvent(ev(Qt.Key_Q))
        assert dv.tool == "crop"
        dv.keyPressEvent(ev(Qt.Key_E))
        assert dv.tool == "adjust"
        SC.set_keys("develop.original", ["O"])
        dv.keyPressEvent(ev(Qt.Key_O))
        dv.keyPressEvent(ev(Qt.Key_O, again=True))
        assert dv.orig_chk.isChecked()
        dv.keyReleaseEvent(ev(Qt.Key_O, kind=QtCore.QEvent.KeyRelease))
        assert not dv.orig_chk.isChecked()
        # while painting
        sizes = []
        dv.brush_size_change = sizes.append
        SC.set_keys("paint.larger", ["."])
        assert dv.brush_tool.key(ev(Qt.Key_Period)) and dv.brush_tool.key(ev(Qt.Key_BracketLeft))
        assert not dv.brush_tool.key(ev(Qt.Key_BracketRight)) and sizes == [1.2, 1 / 1.2]
        # Library and Review, whose keys Qt finds itself
        pick("review.keep")
        d.change()
        QTest.keyClick(d.catch, Qt.Key_G, ctrl)
        assert w.review.keep_btn.text() == "Keep  (Ctrl+G)"
        d.accept()
        w.activateWindow()
        w.tabs.setCurrentWidget(w.review)
        w.review.grid.setFocus()
        app.processEvents()
        QTest.keyClick(w.review.grid, Qt.Key_K)
        assert done == []
        QTest.keyClick(w.review.grid, Qt.Key_G, ctrl)
        QTest.keyClick(w.review.grid, Qt.Key_D)
        assert done == ["keep", "delete"], done
        # Compare
        f = TMP / "keys.jpg"
        cv2.imwrite(str(f), scene(300, 200))
        SC.set_keys("viewer.reject", ["B"])
        SC.set_keys("viewer.rate3", ["Alt+3"])
        e, rated = {"path": f, "name": f.name, "rating": 0}, []
        v = CP.Viewer([e], [e], lambda es, n: rated.append(n))
        for k, m in ((Qt.Key_R, none), (Qt.Key_B, none), (Qt.Key_3, alt), (Qt.Key_5, none)):
            v.keyPressEvent(ev(k, m))
        assert rated == [-1, 3, 5], rated
        # everything back
        d.show()
        pick("review.keep")
        d.reset()
        assert SC.current()["review.keep"] == ["K"] and w.review.keep_btn.text() == "Keep  (K)"
        old, QtWidgets.QMessageBox.question = QtWidgets.QMessageBox.question, lambda *a: QtWidgets.QMessageBox.Yes
        try:
            d.reset_all()
        finally:
            QtWidgets.QMessageBox.question = old
        assert not any(SC.changed(a.id) for a in SC.ACTIONS) and dv.strip.btns["crop"].toolTip() == tip
        assert not d.all_btn.isEnabled()
        d.search.setText("label red")
        assert not d.items["library.red"].isHidden() and d.items["library.blue"].isHidden()
    finally:
        core.save_state({"shortcuts": keep or {}})
        refresh_keys()
        for x in (d, v):
            if x is not None:
                x.close()
                x.deleteLater()
        w.develop.flush_settings()
        w.server.close()
        w.close()
        w.deleteLater()
        app.processEvents()


# ================================================================ 1.18.1: problems found in the big check
@check("card import: two cards with the same folder and file names never overwrite each other")
def _():
    from unveil import library as LB
    d = TMP / "two_cards"
    cards = [d / c / "100CANON" for c in "AB"]
    for i, c in enumerate(cards):
        c.mkdir(parents=True)
        (c / "IMG_0001.CR3").write_bytes(bytes([65 + i]) * 90000)          # same name and size, other photo
        (c / "IMG_0002.CR3").write_bytes(b"the same photo on both" * 4000)
    todo, dup = LB.plan_import(cards, d / "lib")
    assert len(todo) == 3 and len({str(t).lower() for _, t in todo}) == 3, [t.name for _, t in todo]
    assert [s.name for s, _ in dup] == ["IMG_0002.CR3"]
    done = LB.copy_files(todo)
    assert sorted(p.read_bytes()[:1] for p in done if "0001" in p.name) == [b"A", b"B"]
    assert not LB.plan_import(cards, d / "lib")[0], "a second import would copy them again"
    # the counter has started again: same name, same size, another photo
    (cards[0] / "IMG_0001.CR3").write_bytes(b"C" * 90000)
    todo, _dup = LB.plan_import([cards[0]], d / "lib")
    assert [t.name for _, t in todo] == ["IMG_0001_2.CR3"], todo
    # the card is pulled out half-way: no half photo stays behind
    real = LB.shutil.copy2

    def half(src, dst):
        Path(dst).write_bytes(b"C" * 10)
        raise OSError("device not ready")
    LB.shutil.copy2 = half
    try:
        LB.copy_files(todo)
        raise AssertionError("the problem wasn't reported")
    except OSError:
        pass
    finally:
        LB.shutil.copy2 = real
    assert not list((d / "lib").rglob("*.part"))


@check("develop selected: same names in different folders all get saved, a RAW and its JPEG once")
def _():
    from unveil import batch as BT
    cur = {"params": C.default_params(), "steps": [], "look": "Demo"}
    d = TMP / "same_names"
    e = lambda *p: {"path": d.joinpath(*p), "twin": None, "outputs": [], "tag": ""}
    es = [e("a", "1", "IMG_1.JPG"), e("a", "2", "IMG_1.JPG"), e("b", "2", "IMG_1.JPG"), e("a", "1", "IMG_1.CR3")]
    todo, left = BT.plan(es, cur, BT.CURRENT_ALL, out_dir=d / "out")
    names = [o.name for _, _, o in todo]
    assert names == ["IMG_1_Demo.tif", "IMG_1_Demo_2.tif", "IMG_1_Demo_2_2.tif"], names
    assert left["same"] == 1 and left["exists"] == 0, left
    assert [o.name for _, _, o in BT.plan(es, cur, BT.CURRENT_ALL, out_dir=d / "out")[0]] == names


@check("cleaning: a RAW saved as JPEG and the camera's own JPEG get a file each")
def _():
    from unveil import cleaner_logic as CL
    d = TMP / "clash" / "in"
    files = [d / "DSC_1.JPG", d / "DSC_1.NEF", TMP / "clash" / "other" / "in" / "DSC_1.NEF"]
    s = dict(CL.DEFAULTS, input=str(d), output=str(TMP / "clash" / "out"), raw_format="JPEG")
    args = CL.build_args(s, set_global=False)
    args.raw_output = "tif+jpg"
    H.give_own_names(files, args, s["output"])
    outs = [[p.name for p in H.expected_outputs(f, args, s["output"])] for f in files]
    flat = [str(p).lower() for f in files for p in H.expected_outputs(f, args, s["output"])]
    assert len(set(flat)) == len(flat) == 5, outs
    assert outs[0] == ["DSC_1_clean.JPG"] and outs[1] == ["DSC_1_clean.tif", "DSC_1_clean_2.jpg"], outs
    again = CL.build_args(s, set_global=False)
    again.raw_output = "tif+jpg"
    H.give_own_names(files[::-1], again, s["output"])                 # any order: the same names
    assert outs == [[p.name for p in H.expected_outputs(f, again, s["output"])] for f in files]


@check("cleaning: a problem is reported as one, not as 'finished'; folders inside each other are explained")
def _():
    from unveil import cleaner_logic as CL
    d = TMP / "clean_problem"
    (d / "in").mkdir(parents=True)
    cv2.imwrite(str(d / "in" / "good.png"), scene(120, 90))
    (d / "in" / "broken.png").write_bytes(b"not a picture")

    def run(**kw):
        r = CL.Runner()
        r._run(dict(CL.DEFAULTS, input=str(d / "in"), output=str(d / "out"), map="", skip_existing=False, **kw), "fix")
        got = []
        while not r.q.empty():
            got.append(r.q.get())
        return [v for k, v in got if k == "summary"][-1]
    cores, H.plan_cores = H.plan_cores, lambda *a, **k: (1, 1)          # in this process, as in the other tests
    text = run()
    assert "Finished 1 file " in text and "1 couldn't be cleaned" in text, text
    real = H.process_files

    def full(*a, **k):
        raise OSError("No space left on device")
    H.process_files = full
    try:
        text = run()
    finally:
        H.process_files, H.plan_cores = real, cores
    assert text.startswith("Cleaning failed") and "No space left" in text, text
    s = dict(CL.DEFAULTS, input=str(d / "out" / "sub"), output=str(d / "out"))
    (d / "out" / "sub").mkdir(parents=True, exist_ok=True)
    assert "inside the output folder" in (CL.check_settings(s) or "")
    assert "in the output folder already" in (CL.check_settings(s, [str(d / "out" / "sub" / "x.jpg")]) or "")
    assert CL.check_settings(dict(s, input=str(d / "in"))) is None


@check("folders with accents or other alphabets: photos are read and saved at full quality (as on Windows)")
def _():
    from unveil import batch as BT
    import ir_files as IO
    d = TMP / "Fotos Zürich Ωμέγα"
    d.mkdir()
    img = np.random.default_rng(3).integers(0, 65535, (40, 60, 3), np.uint16)
    read, write = cv2.imread, cv2.imwrite                        # OpenCV on Windows can't open such names
    cv2.imread = lambda p, *a: read(p, *a) if str(p).isascii() else None
    cv2.imwrite = lambda p, *a: write(p, *a) if str(p).isascii() else False
    try:
        for ext in (".tif", ".png", ".jpg"):
            f = C.save_result(d / f"é{ext}", img, quality=100)
            back, _info = C.load_photo(f)
            assert back.dtype == (np.uint8 if ext == ".jpg" else np.uint16), (ext, back.dtype)
            assert ext == ".jpg" or np.array_equal(back, img), ext
        H.save_rgb(d / "ü.png", img, None, 95)
        assert np.array_equal(C.load_photo(d / "ü.png")[0], img)
        assert not IO.write_picture(d / "no folder" / "x.png", img) and IO.read_picture(d / "none.png") is None
        s = {"params": C.default_params(), "steps": [], "look": "Demo"}
        done, failed = BT.develop_many([(d / "é.tif", s, d / "out.png")])
        assert done and not failed, failed
    finally:
        cv2.imread, cv2.imwrite = read, write
    real, ran = (H._exiftool, H.subprocess.run), []
    H._exiftool, H.subprocess.run = lambda: "exiftool", lambda cmd, **k: ran.append((cmd, k.get("input")))
    try:
        H.copy_metadata(d / "a.nef", d / "b.tif")
        H.copy_metadata("/x/a.nef", "/x/b.tif")
    finally:
        H._exiftool, H.subprocess.run = real
    assert ran[0][0][-2:] == ["-@", "-"] and str(d / "b.tif") in ran[0][1].decode("utf-8").splitlines()
    assert ran[1][0][-1] == "/x/b.tif" and ran[1][1] is None


@check("flat fields: names in other alphabets don't replace each other; older files are still found")
def _():
    from unveil import lenses as LN
    fs = [LN._flat_file(n) for n in ("Нижний", "Верхний", "wide 24mm")]
    assert len(set(fs)) == 3 and fs[2].name == "wide 24mm.npz", fs
    old = LN.flat_dir() / "Z_rich.npz"
    np.savez_compressed(old, map=np.ones((2, 2), np.float32), info=json.dumps({"name": "Zürich"}))
    try:
        assert LN.load_flat("Zürich") is not None and LN._flat_file("Zorich é") != old
        assert "Zürich" in [n for n, _ in LN.flats()]
    finally:
        LN.delete_flat("Zürich")
    assert not old.exists()


@check("albums: names, order, RAW and JPEG as one, renamed photos, a full disk and a damaged file")
def _():
    from unveil import albums as AL
    f = TMP / "albums_logic.json"
    p = lambda *n: [str(TMP / "alb" / x) for x in n]
    s = AL.AlbumStore(f)
    a = s.create("  Winter\n trees ", p("b.jpg", "a.NEF", "a.jpg", "b.jpg"))
    assert s.name(a) == "Winter trees" and s.photos(a) == p("b.jpg", "a.NEF", "a.jpg")
    assert s.count(a) == 2 and s.count(a, False) == 3
    assert AL.pairs(s.photos(a)) == [(Path(p("b.jpg")[0]), None), (Path(p("a.NEF")[0]), Path(p("a.jpg")[0]))]
    # the same name in two folders is two photos
    assert len(AL.pairs(p("x/a.NEF", "y/a.jpg"))) == 2
    b = s.create("alps")
    assert [n for _i, n in s.all()] == ["alps", "Winter trees"]
    for bad in ("", " \t", "WINTER trees"):
        try:
            s.create(bad)
            assert False, f"{bad!r} was allowed"
        except ValueError:
            pass
    s.rename(a, "winter Trees")                                   # its own name in other capitals
    assert s.add(b, p("a.jpg", "c.jpg", "a.jpg")) == p("a.jpg", "c.jpg") and s.add(b, p("c.jpg")) == []
    assert s.names_of(p("a.jpg")) == ["alps", "winter Trees"] and s.names_of(p("zz.jpg")) == []
    # photos renamed by Unveil stay in every album, in place, also when names are swapped
    assert s.renamed({p("a.jpg")[0]: p("c.jpg")[0], p("c.jpg")[0]: p("a.jpg")[0], p("q.jpg")[0]: p("r.jpg")[0]}) == 2
    assert s.photos(b) == p("c.jpg", "a.jpg") and s.photos(a) == p("b.jpg", "a.NEF", "c.jpg")
    assert s.renamed({p("c.jpg")[0]: p("a.jpg")[0], p("a.jpg")[0]: p("c.jpg")[0]}) == 2 and s.renamed({}) == 0
    assert AL.AlbumStore(f).all() == s.all() and AL.AlbumStore(f).photos(a) == s.photos(a) == p("b.jpg", "a.NEF", "a.jpg")
    # a change that can't be saved changes nothing
    real, before = AL.write_json, (s.all(), s.photos(a), s.photos(b))

    def full(*_a, **_k):
        raise OSError(28, "No space left on device")
    AL.write_json = full
    try:
        for change in (lambda: s.create("new"), lambda: s.delete(a), lambda: s.add(a, p("n.jpg")),
                       lambda: s.remove(a, p("b.jpg")), lambda: s.renamed({p("b.jpg")[0]: p("n.jpg")[0]})):
            try:
                change()
                assert False, "a failed save wasn't reported"
            except OSError:
                pass
    finally:
        AL.write_json = real
    assert (s.all(), s.photos(a), s.photos(b)) == before and s.has(a, p("b.jpg")[0]) and not s.has(a, p("n.jpg")[0])
    s.remove(a, p("a.NEF", "a.jpg"))
    s.delete(b)
    assert s.photos(a) == p("b.jpg") and [i for i, _n in AL.AlbumStore(f).all()] == [a]
    # whatever a damaged file holds
    f.write_text(json.dumps({"albums": [3, {"id": "x"}, {"id": "x", "name": "again"}, {"id": 5, "name": "n"},
                                        {"id": "y", "name": "Album", "photos": [1, "", "p.jpg"]}]}))
    s = AL.AlbumStore(f)
    assert s.all() == [("x", "Album"), ("y", "Album (2)")] and s.photos("y") == ["p.jpg"]
    f.write_text("{broken")
    assert AL.AlbumStore(f).all() == [] and f.with_name(f.name + ".bad").exists()


@check("Library: albums from several folders: menu, keys, drag, missing photos, restart (needs Qt)")
def _():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
        from PySide6.QtTest import QTest
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import album_list, albums as AL, library as LB, library_tab as LT
    from unveil.app import MainWindow
    Qt = QtCore.Qt
    d = TMP / "albtab"
    for sub in ("one", "two"):
        (d / sub).mkdir(parents=True)
        for i in range(3):
            cv2.imwrite(str(d / sub / f"P{i}.jpg"), scene(300, 200, i + 7 * len(sub)))
    shutil.copy(d / "one" / "P0.jpg", d / "one" / "P0.NEF")          # a RAW and its JPEG
    before = {p: p.read_bytes() for p in d.rglob("*") if p.is_file()}

    def wait(done, what=""):
        t0 = time.time()
        while not done() and time.time() - t0 < 30:
            app.processEvents()
            time.sleep(0.01)
        assert done(), what
    AL._STORE = None
    ask, question = QtWidgets.QInputDialog.getText, QtWidgets.QMessageBox.question
    drag, answers, asked = LT.drag_photos, [], []
    QtWidgets.QInputDialog.getText = staticmethod(lambda *a, **k: (asked.append(a[2]), answers.pop(0))[1])
    QtWidgets.QMessageBox.question = staticmethod(lambda *a, **k: (asked.append(a[2]), QtWidgets.QMessageBox.Yes)[1])
    pairs_were = core.load_state().get("library_pairs", True)
    w = MainWindow()
    try:
        lib, store = w.library, AL.store()
        w.resize(1400, 900)
        w.show()
        w.tabs.setCurrentWidget(lib)
        w.activateWindow()
        lib.pair_chk.setChecked(True)
        lib.show_box.setCurrentIndex(0)
        names = lambda: [f"{e['path'].parent.name}/{e['path'].name}" for e in getattr(lib, "entries", [])]
        rows = lambda: ["{}  ({})".format(*map(lib.albums.tree.topLevelItem(i).text, (0, 1))) for i in range(lib.albums.tree.topLevelItemCount())]
        said = []
        lib.status.connect(said.append)

        def select(*which):
            lib.grid.clearSelection()
            for i in range(lib.grid.count()):
                it = lib.grid.item(i)
                it.setSelected(lib._entry(it)["path"].stem in which)
        lib.open_folder(d / "one")
        wait(lambda: names() == ["one/P0.NEF", "one/P1.jpg", "one/P2.jpg"], "read")
        assert not rows() and lib.albums.note.isVisible() and not lib.unalbum_btn.isEnabled()
        lib.album_menu()
        assert "Select the photos" in said[-1]
        # a new album with the selected photos; a taken or empty name is asked for again
        select("P0", "P1")
        answers[:] = [("", True), ("Best", True)]
        lib.album_menu()
        lib._menu.actions()[-1].trigger()
        lib._menu.close()
        best = store.find("best")
        assert "Type a name" in asked[-1] and rows() == ["Best  (2)"] and len(store.photos(best)) == 3, (asked, rows())
        assert "Albums: Best" in lib.info.text()
        answers[:] = [("BEST", True), ("", False)]
        QTest.mouseClick(lib.albums.new_btn, Qt.LeftButton)
        assert "already an album" in asked[-1] and rows() == ["Best  (2)"] and not answers
        # another folder: by the right-click menu, and by dragging
        lib.open_folder(d / "two")
        wait(lambda: names() == ["two/P0.jpg", "two/P1.jpg", "two/P2.jpg"], "second folder")
        select("P2")
        lib._grid_menu(lib.grid.visualItemRect(lib.grid.item(2)).center())
        sub = next(a.menu() for a in lib._menu.actions() if a.text() == "Add to album")
        sub.actions()[0].trigger()
        lib._menu.close()
        assert rows() == ["Best  (3)"] and "Added 1 photo" in said[-1]
        dragged = []
        LT.drag_photos = lambda _src, files, n: dragged.append((files, n))
        vp, at = lib.grid.viewport(), lib.grid.visualItemRect(lib.grid.item(2)).center()
        QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, at)
        for k in (10, 30, 50):
            ev = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(at.x() - k, at.y()),
                                   QtCore.QPointF(vp.mapToGlobal(at)), Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
            QtWidgets.QApplication.sendEvent(vp, ev)
        QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, at)
        assert dragged and dragged[0] == ([d / "two" / "P2.jpg"], 1), dragged
        t = lib.albums.tree

        def drop(files, on):
            data = QtCore.QMimeData()
            data.setData(album_list.PHOTOS, json.dumps([str(f) for f in files]).encode())
            t.dropEvent(QtGui.QDropEvent(QtCore.QPointF(on), Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier))
        drop([d / "two" / "P0.jpg", d / "two" / "P2.jpg"], t.visualItemRect(t.topLevelItem(0)).center())
        assert rows() == ["Best  (4)"] and "Added 1 photo" in said[-1], (rows(), said[-1])
        drop([d / "two" / "P1.jpg"], QtCore.QPoint(5, t.viewport().height() - 2))          # beside the albums
        assert rows() == ["Best  (4)"]
        # open it: photos of both folders, in the order they were added
        QTest.mouseClick(t.viewport(), Qt.LeftButton, Qt.NoModifier, t.visualItemRect(t.topLevelItem(0)).center())
        inside = ["one/P0.NEF", "one/P1.jpg", "two/P2.jpg", "two/P0.jpg"]
        wait(lambda: names() == inside, "album opened")
        assert lib.folder is None and lib.tree.current_path() is None and lib.entries[0]["twin"].name == "P0.jpg"
        assert lib.unalbum_btn.isEnabled() and not lib.sub_chk.isEnabled()
        lib.search.setText("p0")
        lib.refresh()
        assert lib.grid.count() == 2
        lib.search.clear()
        lib.refresh()
        # ratings reach the photos, and a RAW and its JPEG count as two when shown apart
        select("P1")
        lib.rate(3)
        assert LB.read_sidecar(d / "one" / "P1.jpg")[0] == 3
        lib.pair_chk.setChecked(False)
        wait(lambda: len(names()) == 5, "shown apart")
        assert rows() == ["Best  (5)"]
        lib.pair_chk.setChecked(True)
        wait(lambda: names() == inside, "together again")
        # Develop's "more photos" stays in an album that holds the open photo
        assert lib.shows_in_album(d / "two" / "P2.jpg") and not lib.shows_in_album(d / "two" / "P1.jpg")
        # Delete takes the photo out of the album, not off the disk
        select("P2")
        w.activateWindow()                                       # (the menus took the keyboard)
        lib.grid.setFocus()
        app.processEvents()
        QTest.keyClick(lib.grid, Qt.Key_Delete)
        wait(lambda: names() == ["one/P0.NEF", "one/P1.jpg", "two/P0.jpg"], "removed")
        assert rows() == ["Best  (3)"] and (d / "two" / "P2.jpg").is_file()
        # renamed by Unveil: still there. Gone from the disk: said, kept, and removed when asked to
        (d / "one" / "P1.jpg").rename(d / "one" / "Fir.jpg")
        (d / "two" / "P0.jpg").rename(d / "two" / "away.jpg")
        store.renamed({d / "one" / "P1.jpg": d / "one" / "Fir.jpg"})
        lib._refresh_now()
        wait(lambda: names() == ["one/P0.NEF", "one/Fir.jpg"], "renamed")
        assert "1 can't be found" in lib.count_lbl.text() and rows() == ["Best  (3)"], lib.count_lbl.text()
        lib.albums._menu(t.visualItemRect(t.topLevelItem(0)).center())
        next(a for a in lib.albums.menu.actions() if "can't be found" in a.text()).trigger()
        lib.albums.menu.close()
        wait(lambda: rows() == ["Best  (2)"] and "can't be found" not in lib.count_lbl.text()
             and "Reading" not in lib.count_lbl.text(), "forgotten")
        answers[:] = [("Trees", True)]
        lib.rename_album(best)
        assert rows() == ["Trees  (2)"]
        # a full disk is reported and nothing pretends to be saved
        real = AL.write_json

        def full(*_a, **_k):
            raise OSError(28, "No space left on device")
        AL.write_json = full
        try:
            lib.add_to_album(best, [d / "two" / "P1.jpg"])
        finally:
            AL.write_json = real
        assert "Couldn't save the albums: the disk is full" in said[-1] and rows() == ["Trees  (2)"], said[-1]
        # it opens again after a restart
        AL._STORE = None
        w2 = MainWindow()
        try:
            wait(lambda: [e["path"].name for e in getattr(w2.library, "entries", [])] == ["P0.NEF", "Fir.jpg"], "restart")
            assert w2.library.album == best
        finally:
            w2.server.close()
            w2.close()
            w2.deleteLater()
        AL._STORE = store
        # deleting an album leaves the photos alone
        w.activateWindow()
        t.setFocus()
        app.processEvents()
        t.setCurrentItem(t.topLevelItem(0))
        QTest.keyClick(t, Qt.Key_Delete)
        assert not rows() and lib.album is None and not lib.entries and lib.albums.note.isVisible()
        lib.open_folder(d / "one")
        wait(lambda: len(names()) == 3, "back to a folder")
        assert lib.sub_chk.isEnabled() and not lib.unalbum_btn.isEnabled()
        now = sorted(p.read_bytes() for p in d.rglob("*") if p.is_file() and p.suffix != ".xmp")
        assert now == sorted(before.values()), "a photo was changed"
    finally:
        QtWidgets.QInputDialog.getText, QtWidgets.QMessageBox.question = ask, question
        LT.drag_photos = drag
        core.save_state({"library_pairs": pairs_were, "library_album": ""})
        AL._STORE = None
        w.server.close()
        w.close()
        w.deleteLater()
        app.processEvents()


@check("Library: new exports show at once; a locked folder, a removed folder and a late search are handled (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import library as LB
    from unveil.app import MainWindow
    d = TMP / "lib_check"
    for sub in ("one", "two", "out/Color"):
        (d / sub).mkdir(parents=True)
    for sub, n in (("one", "P_1.jpg"), ("one", "P_2.jpg"), ("two", "P_3.jpg")):
        cv2.imwrite(str(d / sub / n), scene(120, 90))

    def wait(ok, secs=20):
        t = time.time()
        while not ok() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        assert ok(), "took too long"
    keep = core.load_settings().get("output")
    core.save_settings(dict(core.load_settings(), output=str(d / "out")))
    w = MainWindow()
    lib, real = w.library, LB.write_sidecar
    names = lambda: [Path(e["path"]).name for e in getattr(lib, "entries", [])]
    try:
        lib.open_folder(d / "one")
        wait(lambda: names() == ["P_1.jpg", "P_2.jpg"])
        assert not any(e["edited"] for e in lib.entries)
        cv2.imwrite(str(d / "out" / "Color" / "P_1_Demo.jpg"), scene(60, 40))
        lib.load_folder()
        wait(lambda: any(e["edited"] for e in lib.entries))
        # a card that can't be written to: said so, nothing pretends to be saved, the rest goes on
        said = []
        lib.status.connect(said.append)

        def locked(p, **kw):
            if Path(p).name == "P_1.jpg":
                raise PermissionError(13, "Permission denied")
            real(p, **kw)
        LB.write_sidecar = locked
        lib.grid.selectAll()
        lib.set_label("red", True)
        lib.rate(4)
        LB.write_sidecar = real
        assert [(e["labels"], e["rating"]) for e in lib.entries] == [([], 0), (["red"], 4)], lib.entries
        assert LB.read_sidecar(d / "one" / "P_2.jpg") == (4, ["red"])
        assert sum("Couldn't save that for 1 photo" in t for t in said) == 2, said
        # a similar-photo search that ends after another folder was opened
        old = lib.folder
        lib.open_folder(d / "two")
        wait(lambda: names() == ["P_3.jpg"])
        lib._similar_done(old, [[{"path": d / "one" / "P_1.jpg", "best": True}]], 2, 1.0, "")
        assert not lib.sim and len(lib.view) == 1, "the new folder went empty"
        # a folder taken out of the library while it is being read
        lib.set_roots([str(d / "one"), str(d / "two")])
        lib.load_folder()
        lib.remove_root(str(d / "two"))
        end = time.time() + 0.6
        while time.time() < end:
            app.processEvents()
        assert lib.folder is None and not lib.entries and not lib.view and not lib.grid.count()
    finally:
        LB.write_sidecar = real
        core.save_settings(dict(core.load_settings(), output=keep or ""))
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("Review: the details follow Keep and Delete at once (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil.app import MainWindow
    w = MainWindow()
    try:
        rv = w.review
        rv.view = [{"src": str(TMP / f"r{i}.jpg"), "status": "motion", "reason": "x", "camera": "c"} for i in (1, 2)]
        rv._fill_grid()
        rv.grid.setCurrentRow(1)
        rv.view[1]["rejected"] = True
        assert rv._current() is rv.view[1] and rv._current()["rejected"]
    finally:
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("Develop: Reset photo also takes the hotspot, lens and flat-field correction off the picture (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil.app import MainWindow
    f = TMP / "reset_grey.png"
    cv2.imwrite(str(f), np.full((400, 600, 3), 120, np.uint8))
    w = MainWindow()
    dv = w.develop

    def wait(ok, secs=20):
        t = time.time()
        while not ok() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        assert ok(), "took too long"
    try:
        dv.load(str(f))
        wait(lambda: not dv.loading and dv.src is not None)
        middle = lambda: float(np.mean(dv.src[200, 300]))
        plain = middle()
        dv.params["hot_bright"] = 80
        dv._reprep()
        wait(lambda: middle() < plain - 5)
        dv.reset_all()
        assert dv.params["hot_bright"] == 0
        wait(lambda: abs(middle() - plain) < 0.5)
        dv.undo()
        wait(lambda: middle() < plain - 5)
    finally:
        dv.flush_settings()
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("Develop: straightening runs in the background, a late answer is dropped, tool hints go with the tool (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import develop_tab as DT
    from unveil.app import MainWindow
    a, b = TMP / "late_a.png", TMP / "late_b.png"
    for f, seed in ((a, 71), (b, 72)):
        cv2.imwrite(str(f), scene(600, 400, seed))
    w = MainWindow()
    dv, real = w.develop, DT.R.auto_straighten

    def wait(ok, secs=20):
        t = time.time()
        while not ok() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        assert ok(), "took too long"

    def load(f):
        dv.load(str(f))
        wait(lambda: not dv.loading and dv.src is not None and dv.src_info.get("name") == f.name)

    def slow(_img):
        time.sleep(0.6)
        return 1.5
    DT.R.auto_straighten = slow
    try:
        w.tabs.setCurrentWidget(dv)
        load(a)
        t = time.time()
        dv.auto_straighten()
        assert time.time() - t < 0.3, "the window waited"
        wait(lambda: dv.params["angle"] == 1.5)
        dv.auto_straighten()
        load(b)                                                   # another photo before the answer
        wait(lambda: not any(th.name == "develop-measure" for th in DT.threading.enumerate()))
        app.processEvents()
        assert dv.params["angle"] == 0, "the late answer turned the wrong photo"
        dv._flat_done({"name": "x", "photos": 3, "corner": 0.8}, None, object())
        assert not dv.params["flat"], "a flat field was switched on for another photo"
        # the hint is there while the tool is, comes back with the tab and goes with the tool
        dv.show_tool("retouch")
        text = w.status_text()
        assert text.startswith("Click each spot"), text
        w.tabs.setCurrentWidget(w.clean)
        assert w.status_text() == ""
        w.tabs.setCurrentWidget(dv)
        assert w.status_text() == text
        dv.show_tool("adjust")
        assert w.status_text() == ""
    finally:
        DT.R.auto_straighten = real
        dv.flush_settings()
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("Develop: a photo opened for the first time doesn't take over the last photo's spots, crop and masks (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil.app import MainWindow
    fs = [TMP / f"carry_{i}.png" for i in (1, 2)]
    for i, f in enumerate(fs):
        cv2.imwrite(str(f), scene(600, 400, 80 + i))
    w = MainWindow()
    dv = w.develop

    def load(f):
        dv.load(str(f))
        t = time.time()
        while (dv.loading or dv.src is None or dv.src_info.get("name") != f.name) and time.time() - t < 20:
            app.processEvents()
            time.sleep(0.01)
    try:
        load(fs[0])
        dv.add_spot(300, 200)
        dv.params.update(angle=2.0, crop=[0.1, 0.1, 0.6, 0.6], saturation=20)
        dv._reprep()
        load(fs[1])
        neutral = C.default_params()
        assert all(dv.params[k] == neutral[k] for k in ("spots", "angle", "crop", "local")), dv.params
        assert dv.src.shape[:2] == (400, 600) and dv.params["saturation"] == 20            # the look goes along
        load(fs[0])
        assert len(dv.params["spots"]) == 1 and dv.params["angle"] == 2.0 and dv.params["crop"]
    finally:
        dv.flush_settings()
        w.server.close()
        w.deleteLater()
        app.processEvents()


def broken_files(folder):
    """Files as a failed copy, a dying card or a wrong name leaves them."""
    folder.mkdir()
    ok, jpg = cv2.imencode(".jpg", scene(600, 400, 90))
    ok2, png = cv2.imencode(".png", scene(600, 400, 91))
    assert ok and ok2
    noise = np.random.default_rng(5).integers(0, 256, 60000, np.uint8).tobytes()
    for ext in (".jpg", ".png", ".tif", ".nef", ".cr3", ".dng", ".mp4"):
        (folder / f"empty{ext}").write_bytes(b"")
        (folder / f"noise{ext}").write_bytes(noise)
    (folder / "half.png").write_bytes(png.tobytes()[:len(png) // 2])
    (folder / "half.jpg").write_bytes(jpg.tobytes()[:len(jpg) // 2])
    (folder / "photo.nef").write_bytes(jpg.tobytes())                      # a JPEG called .nef
    (folder / "folder.jpg").mkdir()
    return folder


@check("broken files: empty, cut-off and mislabelled files are refused in plain words, one by one")
def _():
    import errno
    from ir_files import jpeg_cut_off, plain_reason
    from unveil import batch as BT, combine as CB
    d = broken_files(TMP / "broken")
    for f in sorted(d.iterdir()):
        if f.suffix == ".mp4":
            continue
        try:
            _img, info = C.load_photo(f)
        except Exception as e:
            why = plain_reason(e, f)
            assert why in ("the file is empty", "it is a folder, not a photo",
                           "the file is damaged, or isn't a kind Unveil can read"), (f.name, why)
        else:
            assert f.name == "half.jpg" and info["cut_off"], f.name      # the half that is there can be used
    good = d / "good.jpg"
    cv2.imwrite(str(good), scene(600, 400, 92))
    assert "cut_off" not in C.load_photo(good)[1] and not jpeg_cut_off(good)
    assert plain_reason(OSError(errno.ENOSPC, "x")) == "the disk is full"
    assert plain_reason(ValueError("choose two photos")) == "choose two photos"
    # one of several photos: the others are still done, and the message names the broken one
    edit = {"params": C.default_params(), "steps": [], "look": "x"}
    done, bad = BT.develop_many([(d / "noise.nef", edit, d / "1.tif"), (good, edit, d / "2.tif"),
                                 (d / "empty.mp4", edit, d / "3.mp4")])
    assert len(done) == 1 and (d / "2.tif").is_file() and [Path(b[0]).name for b in bad] == ["noise.nef", "empty.mp4"]
    assert "empty" in bad[1][1], bad
    try:
        CB.stack_run([str(good), str(d / "noise.dng")])
        raise AssertionError("stacked a broken file")
    except ValueError as e:
        assert "noise.dng" in str(e), e
    left = [f.name for f in d.iterdir() if ".part" in f.name]
    assert not left, left


@check("broken files: a damaged settings, tag, queue or edit file is kept aside and never stops Unveil")
def _():
    from ir_files import read_json, write_json
    from unveil import cleaner_logic as CL, core, library as LB
    f = TMP / "small.json"
    write_json(f, {"a": 1})
    assert read_json(f) == {"a": 1} and read_json(TMP / "none.json") == {}
    for junk in (b"", b"\0" * 200, b'{"a": ', b"[1]", b"null", b"\xff\xfe\x00"):
        f.write_bytes(junk)
        assert read_json(f) == {} and not f.exists() and (TMP / "small.json.bad").read_bytes() == junk, junk
    # filter tags: tagging one more photo after the damage doesn't destroy what can be rescued
    tags = TMP / "tags.json"
    tags.write_text('{"tags": {"x|one": "r72", "x|two": "r7')
    store = LB.TagStore(tags)
    assert store.tags == {}
    store.set(["/x/three.jpg"], "r72")
    assert "x|one" in (TMP / "tags.json.bad").read_text() and LB.TagStore(tags).tags
    for odd in ("[1]", '{"tags": null}', '{"tags": 5}', '{"tags": {"a": null}}'):
        tags.write_text(odd)
        assert LB.TagStore(tags).tags == {}, odd
    s = CL._checked({"input": 5, "workers": "many", "noise": None, "output": "/out", "bright_stops": 1})
    assert s["input"] == "" and s["workers"] == 0 and s["noise"] == "Normal", s
    assert s["output"] == "/out" and s["bright_stops"] == 1
    q, before = CL.queue_path(), None
    if q.exists():
        before = q.read_bytes()
    try:
        q.write_text('[{"id": "a", "settings": {"noise": null}}, {"id": "b", "settings": 3}, 7]')
        jobs = CL.load_queue()
        assert [j["id"] for j in jobs] == ["a"] and CL.job_summary(jobs[0])
    finally:
        q.unlink(missing_ok=True)
        if before is not None:
            q.write_bytes(before)
    # start_afresh and put_back, for a window that couldn't be built
    state, old = core.state_path(), dict(core.load_state())
    try:
        write_json(state, {"tab": "zz"})
        moved = core.start_afresh()
        assert state in [a for a, _b in moved] and not state.exists() and core.load_state() == {}
        core.put_back(moved)
        assert read_json(state) == {"tab": "zz"}
    finally:
        core._STATE["data"] = old
        write_json(state, old)


@check("broken files: ratings and keywords are saved although the photo's .xmp file is empty; a damaged one is named")
def _():
    from unveil import keywords as KW, library as LB
    p = TMP / "xmp_broken.jpg"
    cv2.imwrite(str(p), scene(60, 40, 93))
    sc = LB.sidecar(p)
    for junk in (b"", b"\0" * 50):
        sc.write_bytes(junk)
        LB.write_sidecar(p, rating=4)
        assert LB.read_sidecar(p)[0] == 4, junk
        sc.write_bytes(junk)
        KW.edit(p, ["tree"])
        assert KW.of_photo([p]) == ["tree"], junk
    sc.write_bytes(b"<x:xmpmeta")                             # something is in it: left alone, and said
    for new in ({"rating": 4}, {"labels": ["red"]}):
        try:
            LB.write_sidecar(p, **new)
            raise AssertionError("nothing was saved, and nothing said so")
        except ValueError as e:
            assert "xmp_broken.jpg.xmp" in str(e) and sc.read_bytes() == b"<x:xmpmeta"


@check("broken files: a damaged hot-pixel map is named, and a failed save leaves nothing behind")
def _():
    import ir_retouch
    m = TMP / "broken_map.npz"
    for junk in (b"", b"junk" * 50):
        m.write_bytes(junk)
        try:
            H.load_map(m)
            raise AssertionError("read a damaged map")
        except H.MapDamaged as e:
            assert "broken_map.npz" in str(e)
    real = ir_retouch.os.replace

    def full(*_a):
        raise OSError(28, "No space left on device")
    out = TMP / "full.ora"
    ir_retouch.os.replace = full
    try:
        ir_retouch.save_ora(out, [("a", np.zeros((8, 8, 3), np.float32), True)])
        raise AssertionError("saved")
    except OSError:
        pass
    finally:
        ir_retouch.os.replace = real
    assert not list(TMP.glob("full.ora*"))


@check("Develop: a photo that can't be opened says why, and never changes the last photo's edit (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import develop_store as DS
    from unveil.app import MainWindow
    d = broken_files(TMP / "broken_open")
    good = d / "good.png"
    cv2.imwrite(str(good), scene(600, 400, 94))
    w = MainWindow()
    dv, said = w.develop, []
    dv.status.connect(said.append)

    def load(f, meanwhile=lambda: None):
        dv.load(str(f))
        meanwhile()
        t = time.time()
        while dv.loading and time.time() - t < 20:
            app.processEvents()
            time.sleep(0.01)
        t = time.time()
        while time.time() - t < 0.15:                                      # frames drawn late
            app.processEvents()
            time.sleep(0.01)
    try:
        for bad in ("empty.nef", "noise.jpg", "half.png", "noise.mp4"):
            load(good)
            assert dv.src is not None
            dv.params["contrast"] = 25
            dv.flush_settings()
            load(d / bad)
            assert dv.src is None and dv.canvas.message.startswith(f"Couldn't open {bad}: the file is"), \
                (bad, dv.canvas.message)
            assert said[-1] == dv.canvas.message and dv.canvas.img is None
            dv.params["contrast"] = -60                                    # a slider moved with nothing open
            dv.request(True)
            dv.flush_settings()
            assert DS.get(good)["params"]["contrast"] == 25, bad
        load(d / "half.jpg")
        assert dv.src is not None and "half.jpg is cut off" in said[-1], said[-1]
        # a slider moved while a photo is opening: the picture follows once it's open
        load(good, lambda: dv.params.update(hot_bright=80.0))
        t = time.time()
        while abs(int(dv.src.mean()) - int(dv.base.mean())) < 3 and time.time() - t < 10:
            app.processEvents()
            time.sleep(0.01)
        assert dv.params["hot_bright"] == 80 and abs(int(dv.src.mean()) - int(dv.base.mean())) >= 3, "not shown"
        # the edit saved for a photo is damaged: the photo opens all the same
        DS.put(good, {"params": {"mixer": None, "local": [None]}, "steps": 5})
        load(good)
        assert dv.src is not None and dv.src_info["name"] == "good.png"
        load(d / "gone.png")
        assert "isn't there any more" in said[-1]
    finally:
        dv.flush_settings()
        w.server.close()
        w.deleteLater()
        app.processEvents()


def gps_jpeg(path, place, status=None, order="<"):
    """A small JPEG with a place saved the way a phone does (None: without)."""
    from PIL import Image
    ex = Image.Exif()
    ex[0x010F] = "Test"
    if place:
        dms = lambda v: (int(abs(v)), int(abs(v) * 60 % 60), round(abs(v) * 3600 % 60, 3))
        ex[0x8825] = {1: "N" if place[0] >= 0 else "S", 2: dms(place[0]), 3: "E" if place[1] >= 0 else "W",
                      4: dms(place[1]), **({9: status} if status else {})}
    Image.new("RGB", (90, 60), (90, 60, 160)).save(path, exif=ex)


@check("map: the place in a photo and in its .xmp file; one given by hand counts first and can be taken away")
def _():
    import struct
    import xml.etree.ElementTree as ET
    import ir_meta
    from unveil import library as LB
    from unveil import places as PL
    d = TMP / "places"
    d.mkdir()
    near = lambda a, b: a is not None and abs(a[0] - b[0]) < 1e-5 and abs(a[1] - b[1]) < 1e-5
    for i, p in enumerate(((51.5007, -0.1246), (-33.8568, 151.2153), (0.5, -78.25))):
        gps_jpeg(d / f"{i}.jpg", p)
        assert near(ir_meta.place(d / f"{i}.jpg"), p), (p, ir_meta.place(d / f"{i}.jpg"))
    gps_jpeg(d / "nofix.jpg", (51.5, -0.1), "V")
    gps_jpeg(d / "zero.jpg", (0, 0))
    gps_jpeg(d / "none.jpg", None)
    (d / "empty.jpg").write_bytes(b"")
    (d / "noise.nef").write_bytes(b"II*\0" + bytes(range(256)) * 4)
    for n in ("nofix.jpg", "zero.jpg", "none.jpg", "empty.jpg", "noise.nef", "gone.jpg"):
        assert ir_meta.place(d / n) is None, n
    # RAW files: a TIFF kind with either byte order, and Canon's CR3
    for e, name in (("<", "a.NEF"), (">", "b.NEF")):
        def ifd(tags, at):
            body, extra, end = b"", b"", at + 2 + 12 * len(tags) + 4
            for tag, typ, cnt, data in tags:
                if len(data) > 4:
                    data, extra = struct.pack(e + "I", end + len(extra)), extra + data
                body += struct.pack(e + "HHI", tag, typ, cnt) + data.ljust(4, b"\0")
            return struct.pack(e + "H", len(tags)) + body + b"\0" * 4 + extra
        rat = lambda *v: struct.pack(e + "%dI" % (2 * len(v)), *(x for a in v for x in (int(a * 1000), 1000)))
        gps = [(1, 2, 2, b"S\0"), (2, 5, 3, rat(10, 30, 0)), (3, 2, 2, b"W\0"), (4, 5, 3, rat(20, 15, 36))]
        head = (b"II*\0" if e == "<" else b"MM\0*") + struct.pack(e + "I", 8)
        (d / name).write_bytes(head + ifd([(0x8825, 4, 1, struct.pack(e + "I", 26))], 8) + ifd(gps, 26))
        assert near(ir_meta.place(d / name), (-10.5, -20.26)), ir_meta.place(d / name)
    box = lambda t, b: struct.pack(">I4s", len(b) + 8, t) + b
    (d / "c.CR3").write_bytes(box(b"ftyp", b"crx \0\0\0\1") + box(b"moov", box(b"uuid", ir_meta.CANON_UUID + box(
        b"CMT4", head + ifd(gps, 8)))))
    assert near(ir_meta.place(d / "c.CR3"), (-10.5, -20.26))
    # by hand: beside the rating, readable as XML, the photo untouched
    f = d / "0.jpg"
    was = f.read_bytes()
    LB.write_sidecar(f, rating=4, labels=["red"])
    assert PL.of_photo([f])[2] is False and PL.put(f, (-12.999999999, 179.5)) is None
    ET.fromstring(LB.sidecar(f).read_bytes())
    assert near(PL.of_photo([f]), (-13, 179.5)) and PL.of_photo([f])[2] and ",60." not in LB.sidecar_text(f)
    assert near(PL.put(f, (1.25, 2)), (-13, 179.5)) and LB.sidecar_text(f).count("GPSLatitude") == 1
    PL.put(f, None)
    assert near(PL.of_photo([f]), (51.5007, -0.1246)) and "GPSL" not in LB.sidecar_text(f)
    assert LB.read_sidecar(f) == (4, ["red"]) and f.read_bytes() == was
    PL.put(d / "1.jpg", None)
    assert not LB.sidecar(d / "1.jpg").exists(), "a file made for nothing"
    # as other programs write it
    ns = '<rdf:Description xmlns:exif="http://ns.adobe.com/exif/1.0/"'
    assert near(PL.read(ns + " exif:GPSLatitude='48,51,30N' exif:GPSLongitude='2,21.0E'/>"), (48.858333, 2.35))
    t = ns + "><exif:GPSLatitude>48,30.0S</exif:GPSLatitude><exif:GPSLongitude>2,0.0W</exif:GPSLongitude></rdf:Description>"
    assert near(PL.read(t), (-48.5, -2)) and near(PL.read(PL.change(t, (3, 4))), (3, 4)) and PL.read("exif") is None
    assert PL.read(ns + ' exif:GPSLatitude="95,0N" exif:GPSLongitude="2,0E"/>') is None
    # one that can't be saved is named, the others still are; a RAW and its JPEG are one photo
    LB.sidecar(d / "none.jpg").write_bytes(b"not xmp")
    now, before, failed = PL.put_many([[d / "none.jpg"], [d / "a.NEF", d / "2.jpg"]], lambda _f: (5.0, 6.0))
    assert [Path(p).name for p, _e in failed] == ["none.jpg"] and now[str(d / "a.NEF")] == (5, 6, True)
    assert before == {str(d / "a.NEF"): None, str(d / "2.jpg"): None}
    assert LB.sidecar(d / "none.jpg").read_bytes() == b"not xmp"


@check("map: places and map points agree, pins join and part, fitting across the date line, finding a town")
def _():
    from unveil import places as PL
    for lat, lon in ((0, 0), (51.5, -0.12), (-33.9, 151.2), (84.9, 179.9)):
        x, y = PL.to_world(lat, lon)
        a, b = PL.to_place(float(x), float(y))
        assert abs(a - lat) < 1e-6 and abs(b - lon) < 1e-6
    pt = lambda lat, lon: tuple(float(v) for v in PL.to_world(lat, lon))
    x, y, z = PL.fit([pt(-17, 178), pt(-17, -178)], 800, 600, 14)            # Fiji, on both sides of the edge
    assert min(x, 1 - x) < 1e-6 and z == 8, (x, z)
    assert PL.fit([pt(50, 5)], 800, 600, 14)[2] == 14
    pts = [pt(51.5, -0.12), pt(51.501, -0.12), pt(48.85, 2.35), pt(0, 179.99), pt(0, -179.99)]
    assert PL.groups(pts, 3, 60) == [[0, 1, 2], [3, 4]] and PL.groups(pts, 8, 60) == [[0, 1], [2], [3, 4]]
    assert len(PL.groups(pts, 17, 60)) == 5 and PL.groups([], 5, 60) == []
    assert PL.find("51.5, -0.12") == PL.find("51.5 N 0.12 W") == (51.5, -0.12) and PL.find("95, 0") is None
    for t, lat in (("paris", 48.9), ("Paris, France", 48.9), ("Reykjav\u00edk", 64.1), ("reykj", 64.1)):
        assert abs(PL.find(t)[0] - lat) < 0.2, t
    assert PL.find("no such town") is None and PL.find(" ") is None
    many = [pt(*p) for p in np.random.default_rng(1).uniform((-60, -180), (70, 180), (20000, 2))]
    t0 = time.time()
    n = len(PL.groups(many, 10, 60))
    assert time.time() - t0 < 5
    return f"20000 photos into {n} pins in {time.time() - t0:.2f} s"


@check("map in the Library: pins, placing and undo, no internet until agreed to, a refusing server (needs Qt)")
def _():
    try:
        from PySide6 import QtCore, QtTest, QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    import http.server
    import threading
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import library as LB
    from unveil import map_view as MV
    from unveil import places as PL
    from unveil.app import MainWindow
    d = TMP / "map_lib"
    for sub in ("one", "two"):
        (d / sub).mkdir(parents=True)
    for n, p in (("a", (51.5, -0.12)), ("b", (51.5, -0.12)), ("c", (43.7, 7.26)), ("d", None)):
        gps_jpeg(d / "one" / f"{n}.jpg", p)
    gps_jpeg(d / "two" / "e.jpg", None)
    seen, answer = [], {"status": 200}
    png = cv2.imencode(".png", np.full((256, 256, 3), 200, np.uint8))[1].tobytes()

    class Server(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, dict(self.headers)))
            self.send_response(answer["status"])
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "max-age=3600")
            self.end_headers()
            self.wfile.write(png if answer["status"] == 200 else b"")

        def log_message(self, *_a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def wait(ok, secs=20):
        t = time.time()
        while not ok() and time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
        assert ok(), "took too long"

    def pause(secs=0.4):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            time.sleep(0.01)
    url, ask = PL.TILE_URL, QtWidgets.QMessageBox.question
    core.save_state({"map_online": False, "map_online_agreed": False, "map_view": "damaged"})
    PL.TILE_URL = f"http://127.0.0.1:{srv.server_port}/{{z}}/{{x}}/{{y}}.png"
    w = MainWindow()
    w.resize(1500, 1000)
    w.show()
    lib = w.library
    w.tabs.setCurrentWidget(lib)
    page, m = lib.map_page, lib.map_page.map
    left = lambda pos, mod=QtCore.Qt.NoModifier: QtTest.QTest.mouseClick(m, QtCore.Qt.LeftButton, mod, pos.toPoint())
    names = lambda: sorted(Path(e["path"]).stem for e in lib._selected())
    pin = lambda n: next(r.center() for g, r in m.visible() if any(m.names[i].startswith(n) for i in g))
    said = []
    lib.status.connect(said.append)
    try:
        lib.open_folder(d / "one")
        wait(lambda: len(getattr(lib, "entries", [])) == 4)
        assert not any("place" in e for e in lib.entries), "read before the map was opened"
        lib.show_map(True)
        wait(lambda: page.count_lbl.text() == "3 of 4 photos have a place")
        assert lib.mapped() and len(m.pins()) == 2 and len(m.visible()) == 2
        left(pin("a"))
        assert names() == ["a", "b"] and m.chosen and not page.remove_btn.isEnabled()
        left(pin("c"), QtCore.Qt.ControlModifier)
        assert names() == ["a", "b", "c"]
        left(pin("a"), QtCore.Qt.ControlModifier)
        assert names() == ["c"]
        lib.search.setText("a")                                            # the map follows the search
        lib.refresh()
        assert len(m.points) == 1
        lib.search.clear()
        lib.refresh()
        # placing: Esc gives up, a click saves, Undo takes back
        page.none_btn.click()
        assert names() == ["d"]
        page.place_btn.click()
        assert m.placing and "Click where" in m.message
        QtTest.QTest.keyClick(m, QtCore.Qt.Key_Escape)
        assert not m.placing and not page.place_btn.isChecked()
        page.place_btn.click()
        at = QtCore.QPointF(m.width() * 0.6, m.height() * 0.7)
        lat, lon = PL.to_place(*m.from_screen(QtCore.QPointF(at.toPoint())))
        left(at)
        wait(lambda: not lib.placing)
        got = PL.read(LB.sidecar_text(d / "one" / "d.jpg"))
        assert abs(got[0] - lat) < 1e-4 and abs(got[1] - lon) < 1e-4 and len(m.points) == 4, (got, lat, lon)
        assert page.remove_btn.isEnabled() and page.undo_btn.isVisible() and said[-1] == "Put 1 photo on the map."
        page.undo_btn.click()
        wait(lambda: not lib.placing)
        assert PL.read(LB.sidecar_text(d / "one" / "d.jpg")) is None and len(m.points) == 3
        # moving about: the world has an end above and below, not at the sides
        m.go(-0.1, -3, 99)
        assert 0 <= m.x < 1 and 0 < m.y < 1 and m.zoom == PL.SIMPLE_ZOOM
        page.find.setText("Paris, France")
        page.find_town()
        assert abs(PL.to_place(m.x, m.y)[0] - 48.87) < 0.1
        m.grab()
        # the internet: nothing without a yes
        pause()
        QtWidgets.QMessageBox.question = staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Cancel)
        page.net_chk.click()
        pause()
        assert not seen and not page.net_chk.isChecked() and not m.detailed
        QtWidgets.QMessageBox.question = staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Ok)
        page.net_chk.click()
        wait(lambda: len(seen) >= len(m._in_view()) and not m.tiles.asked)
        n = len(seen)
        assert len({p for p, _h in seen}) == n and n <= len(m._in_view()), \
            f"asked for more than is in view: {[p for p, _h in seen]}, in view {m._in_view()} at zoom {m.zoom}, {m.size()}"
        assert all(h["User-Agent"].startswith("Unveil/") and "Referer" not in h for _p, h in seen), seen[0]
        m.tiles.got.clear()                                                # kept on disk: not asked for again
        m.changed()
        wait(lambda: len(m.tiles.got) >= len(m._in_view()))
        assert len(seen) == n
        assert MV.CREDIT[True][0] == "\u00a9 OpenStreetMap contributors" and m._credit_at.width() > 50
        # the server refuses: said on the map, and left in peace
        answer["status"] = 403
        m.step(1)
        wait(lambda: m.tiles.refused)
        pause()
        n = len(seen)
        m.step(1)
        pause()
        assert len(seen) == n and "403" in m.trouble
        m.grab()
        page.net_chk.click()
        assert not m.detailed and m.zoom <= PL.SIMPLE_ZOOM
        # another folder; back to the thumbnails with the same photos selected
        lib.open_folder(d / "two")
        wait(lambda: page.count_lbl.text() == "0 of 1 photo has a place")
        assert "None of these photos" in m.message
        page.none_btn.click()
        QtTest.QTest.keyClick(m, QtCore.Qt.Key_M)
        assert not lib.mapped() and names() == ["e"] and not lib.map_btn.isChecked()
    finally:
        PL.TILE_URL, QtWidgets.QMessageBox.question = url, ask
        srv.shutdown()
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("printing: places on the page, fit, turn, size, caption, and damaged choices")
def _():
    from unveil import printing as P
    a4, near = (210, 297), lambda a, b, t=0.6: abs(a - b) < t
    o = P.clean({})
    assert o == P.DEFAULTS
    # one landscape photo: the page lies down, the photo keeps its shape inside the margins
    lying, (p,) = P.page(o, a4, [1.5])
    assert lying and near(p.w / p.h, 1.5, 0.01) and p.x >= 9.99 and p.y >= 9.99 and not p.turned
    assert near(p.x + p.w / 2, 148.5) and near(p.y + p.h / 2, 105) and p.crop == (0, 0, 1, 1)
    assert not P.page(o, a4, [2 / 3])[0] and P.page(dict(o, page="landscape"), a4, [2 / 3])[0]
    # every layout stays inside the margins and no two photos overlap
    for n in P.GRIDS:
        for lie in (False, True):
            c = P.cells(dict(o, per_page=str(n)), a4, lie)
            w, h = sorted(a4, reverse=lie)
            assert len(c) == n and min(x for x, *_r in c) >= 9.99 and min(y for _x, y, *_r in c) >= 9.99
            assert max(x + cw for x, _y, cw, _h in c) <= w - 9.99 and max(y + ch for _x, y, _w, ch in c) <= h - 9.99
            for i, a in enumerate(c):
                for b in c[:i]:
                    assert a[0] >= b[0] + b[2] + 4.99 or a[1] >= b[1] + b[3] + 4.99 or b[0] >= a[0] + a[2] + 4.99
    # fill: the space is full and the edges are cut evenly
    q = P.place(dict(o, fill="fill"), 1.5, (0, 0, 100, 100))
    assert (q.w, q.h) == (100, 100) and near(q.crop[2] - q.crop[0], 2 / 3, 0.001) and near(q.crop[0], 1 / 6, 0.001)
    # turned: only when it helps, and the cut is that of the photo before the turn
    t = P.place(dict(o, turn=True), 1.5, (0, 0, 100, 150))
    assert t.turned and near(t.w, 100) and near(t.h, 150) and not P.place(dict(o, turn=True), 1.0, (0, 0, 100, 150)).turned
    t = P.place(dict(o, turn=True, fill="fill"), 2.0, (0, 0, 100, 150))
    assert t.turned and near(t.crop[2] - t.crop[0], 0.75, 0.001) and t.crop[1::2] == (0, 1)
    # a size in centimetres, either way up, and one that doesn't fit
    s = P.place(dict(o, size="10x15", fill="fill"), 1.4, (0, 0, 190, 277))
    assert near(s.w, 150, 0.01) and near(s.h, 100, 0.01) and not s.reduced
    assert P.place(dict(o, size="20x30"), 1.5, (0, 0, 190, 277)).reduced
    assert P.place(dict(o, caption="name"), 1.0, (0, 0, 100, 100)).h == 95
    assert P.pages(dict(o, per_page="4", repeat=3.0), 2) == [[0, 0, 0, 1], [1, 1]] and P.pages(o, 0) == []
    assert near(P.pixels_per_inch(P.place(o, 1.5, (0, 0, 254, 254)), (3000, 2000)), 300)
    # the picture has the size on paper, and shows the right part the right way round
    img = np.zeros((200, 300, 3), np.float32)
    img[:, 200:] = (1, 0, 0)                            # red on the right
    plain = dict(o, sharpen="off")
    out = P.picture(img, P.place(plain, 1.5, (0, 0, 50.8, 50.8)), plain)
    assert out.shape == (400, 600, 3) and out[200, 590, 0] == 255 and out[200, 10, 0] == 0
    out = P.picture(img, P.place(dict(plain, turn=True), 1.5, (0, 0, 50.8, 76.2)), plain)
    assert out.shape == (900, 600, 3) and out[890, 300, 0] == 255 and out[10, 300, 0] == 0, "clockwise turn"
    out = P.picture(img, P.place(dict(plain, fill="fill"), 1.5, (0, 0, 25.4, 25.4)), plain)
    assert out.shape == (300, 300, 3) and near(int((out[150, :, 0] > 127).sum()), 75, 3)
    # a paper profile changes the numbers, not the look; a wrong file is refused in words
    import ir_export as X
    icc = TMP / "paper.icc"
    icc.write_bytes(X.icc_profile("adobe"))
    prof = dict(plain, colours="profile", profile=str(icc), intent="relative")
    assert P.problem(prof, a4) == ""
    got = P.picture(img, P.place(plain, 1.5, (0, 0, 50.8, 50.8)), prof)[200, 590]
    want = X.convert(np.array([[[1, 0, 0]]], np.float32), "adobe")[0, 0] * 255
    assert np.abs(got - want).max() <= 2, (got, want)
    (TMP / "bad.icc").write_bytes(b"nothing")
    assert "can't be read" in P.problem(dict(prof, profile=str(TMP / "bad.icc")), a4)
    assert "Choose" in P.problem(dict(prof, profile=""), a4)
    assert "no room" in P.problem(dict(o, per_page="30", margin=50.0), (105, 148)) and not P.problem(o, a4)
    # damaged choices
    bad = {"per_page": "7", "margin": "x", "gap": float("nan"), "repeat": 900, "page": None, "turn": 1, "gone": 3}
    assert P.clean(bad) == dict(o, repeat=30, turn=True) and P.clean("x") == o


@check("printing: photos chosen, and an edit prints as Export saves it")
def _():
    from unveil import batch as BT, develop_store as DS, printing as P
    d = TMP / "printpick"
    d.mkdir(exist_ok=True)
    f = d / "a.png"
    cv2.imwrite(str(f), scene(300, 200, 3))
    its, videos = P.items([{"path": f, "twin": None, "outputs": []}, {"path": d / "b.mp4", "twin": None}])
    assert [i.path for i in its] == [str(f)] and videos == 1
    keep = core.load_state().get("infrared_thumbs", True)
    try:
        rgb = cv2.cvtColor(cv2.imread(str(f)), cv2.COLOR_BGR2RGB)
        assert np.abs(P.full(its[0]) * 255 - rgb).max() < 1, "an unedited photo is printed as it is"
        s = {"params": {"contrast": 40, "crop": [0, 0, 0.5, 1]}, "steps": []}
        DS.put(f, s)
        for shown in (True, False):                     # also while the Library shows the camera's pictures
            core.save_state({"infrared_thumbs": shown})
            got = P.full(its[0])
            size = P.preview(its[0], 100)[1]
            assert got.shape == (200, 150, 3) and abs(size[0] - 150) <= 2 and abs(size[1] - 200) <= 2, size
        out = BT.develop_one(f, DS.get(f), d / "out.tif")
        saved = cv2.cvtColor(cv2.imread(str(out), cv2.IMREAD_UNCHANGED), cv2.COLOR_BGR2RGB) / 65535
        assert np.abs(got - saved).max() < 1e-3
        assert P.full(its[0]._replace(settings={"params": {}})).shape == (200, 300, 3), "the edit given wins"
    finally:
        core.save_state({"infrared_thumbs": keep})
        DS.forget(f)


@check("printing: the window, a PDF, landscape pages on a printer, stopping and failures (needs Qt)")
def _():
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtGui, QtWidgets
        from PySide6.QtPdf import QPdfDocument
        from PySide6.QtPrintSupport import QPrinter
    except ImportError:
        raise _Skip("PySide6 is not installed in this Python")
    from unveil import print_window as W, printing as P
    from unveil.app import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def wait(cond, secs=30):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return False

    def page_colours(pdf, n):
        """Page n at 1 pixel per mm."""
        doc = QPdfDocument()
        doc.load(str(pdf))
        size = doc.pagePointSize(n)
        w, h = round(size.width() / 72 * 25.4), round(size.height() / 72 * 25.4)
        im = QtGui.QImage(w, h, QtGui.QImage.Format_RGB888)
        im.fill(QtGui.QColor("white"))
        p = QtGui.QPainter(im)
        p.drawImage(0, 0, doc.render(n, im.size()))
        p.end()
        count = doc.pageCount()
        doc.close()
        return count, (w, h), lambda x, y: im.pixelColor(x, y).getRgb()[:3]
    d = TMP / "printui"
    d.mkdir(exist_ok=True)
    wide, tall = np.zeros((400, 600, 3), np.uint8), np.zeros((600, 400, 3), np.uint8)
    wide[:, :300], wide[:, 300:] = (0, 0, 255), (255, 0, 0)        # red left, blue right (BGR)
    tall[:] = (0, 255, 0)
    cv2.imwrite(str(d / "wide.png"), wide)
    cv2.imwrite(str(d / "tall.png"), tall)
    (d / "broken.png").write_bytes(b"no picture")
    kept = core.load_state().get("print")
    core.save_state({"print": {}})
    ask, find = QtWidgets.QFileDialog.getSaveFileName, W.find_printers
    W.find_printers = lambda: ({"Test printer": [QtGui.QPageSize(QtGui.QPageSize.A6), QtGui.QPageSize(QtGui.QPageSize.A4)]},
                               "Test printer")
    w = MainWindow()
    dlg = None
    try:
        w.show()
        items = [P.Item(str(d / n)) for n in ("wide.png", "tall.png")]
        dlg = W.PrintDialog(w, w.printing, items)
        dlg.show()
        assert wait(lambda: dlg.printer.isEnabled() and len(dlg.pics) == 2), "no preview"
        assert dlg.printer.currentText() == "Test printer" and dlg.paper.currentText() == "A6"
        assert dlg.page_lbl.text() == "Page 1 of 2" and dlg.preview.lying and not dlg.prev_btn.isEnabled()
        dlg.next_btn.click()
        assert dlg.page_lbl.text() == "Page 2 of 2" and not dlg.preview.lying and not dlg.next_btn.isEnabled()
        dlg.colours.setCurrentIndex(1)
        assert not dlg.print_btn.isEnabled() and "profile" in dlg.note.text() and not dlg.profile.isHidden()
        # a PDF needs no profile; its pages lie the way they are read
        dlg.printer.setCurrentText(W.PDF)
        assert dlg.print_btn.isEnabled() and dlg.print_btn.text() == "Save PDF..." and dlg.paper.currentText() == "A6"
        dlg.paper.setCurrentIndex(dlg.paper.findText("A4"))
        assert "look soft" in dlg.note.text(), dlg.note.text()
        pdf = d / "out.pdf"
        QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(d / "out"), ""))
        dlg._go()
        assert w.printing.left and w.printing.busy_tasks() and not w.printing.stop_btn.isHidden()
        assert wait(lambda: not w.printing.left) and w.printing.stop_btn.isHidden()
        assert core.load_state()["print"]["paper"] == "A4" and not (d / "out.pdf.part").exists(), w.status_text()
        n, size, at = page_colours(pdf, 0)
        assert n == 2 and size == (297, 210), (n, size)
        assert at(20, 105)[0] > 240 and at(277, 105)[2] > 240 and at(4, 4) == (255, 255, 255), "margins or sides"
        n, size, at = page_colours(pdf, 1)
        assert size == (210, 297) and at(105, 148)[1] > 240 and at(105, 148)[0] < 15
        # a printer gets upright paper: the landscape page is turned on it (a file stands in for the printer)
        o = dict(P.clean({"page": "landscape", "sharpen": "off", "caption": "name"}))

        def to_file(name, its, **k):
            pr = QPrinter(QPrinter.HighResolution)
            pr.setOutputFormat(QPrinter.PdfFormat)
            pr.setOutputFileName(str(d / name))
            W.PrintDialog._set_up(pr, QtGui.QPageSize(QtGui.QPageSize.A4))
            w.printing.start(pr, its, o, (210, 297), **k)
            assert wait(lambda: not w.printing.left)
            return w.status_text()
        assert "Sent 1 page" in to_file("turned.pdf", items, only=(1, 1))
        n, size, at = page_colours(d / "turned.pdf", 0)
        assert n == 1 and size == (210, 297) and at(100, 277)[0] > 240 and at(100, 20)[2] > 240, "turned the wrong way"
        # a photo that can't be read is left out and named; the others are printed
        text = to_file("some.pdf", [P.Item(str(d / "broken.png")), items[1]])
        assert "Sent 1 page" in text and "broken.png" in text, text
        text = to_file("none.pdf", [P.Item(str(d / "broken.png"))])
        assert "Nothing was printed" in text and not (d / "none.pdf").exists(), text
        # stopping leaves the PDF that was there alone
        old, full = pdf.read_bytes(), P.full
        P.full = lambda *a: (w.printing.stop.set(), full(*a))[1]
        try:
            dlg._save_pdf(o, QtGui.QPageSize(QtGui.QPageSize.A4))
            assert wait(lambda: not w.printing.left)
        finally:
            P.full = full
        assert "stopped" in w.status_text() and pdf.read_bytes() == old and not (d / "out.pdf.part").exists()
        # a folder that isn't there
        QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(d / "gone" / "x.pdf"), ""))
        dlg._save_pdf(o, QtGui.QPageSize(QtGui.QPageSize.A4))
        assert wait(lambda: not w.printing.left) and "Couldn't print" in w.status_text(), w.status_text()
    finally:
        QtWidgets.QFileDialog.getSaveFileName, W.find_printers = ask, find
        core.save_state({"print": kept or {}})
        if dlg is not None:
            dlg.close()
        w.close()


@check("slideshow: the order - shuffle, repeat, going back, photos that can't be opened, damaged settings")
def _():
    import random
    from unveil import slides as SL
    s = SL.Slides(4, 2, repeat=False)
    assert (s.now, s.place()) == (2, 3) and s.step(1) == 3 and s.peek(1) is None and s.step(1) is None and s.now == 3
    assert s.restart() == 0 and s.step(-1) is None
    s.repeat = True
    assert [s.step(-1) for _ in range(5)] == [3, 2, 1, 0, 3] and s.place() == 4
    assert [s.step(1) for _ in range(5)] == [0, 1, 2, 3, 0]
    for seed in range(40):
        s = SL.Slides(5, 3, True, True, random.Random(seed))
        seen = [s.now] + [s.step(1) for _ in range(14)]
        assert seen[0] == 3 and all(sorted(seen[i:i + 5]) == [0, 1, 2, 3, 4] for i in (0, 5, 10)), seen
        assert all(a != b for a, b in zip(seen, seen[1:])), seen
        assert [s.step(-1) for _ in range(14)] == seen[-2::-1], "going back shows what was shown"
        assert s.step(-1) != 3
        now = s.now
        s.set_shuffle(False)
        assert s.now == now and s.peek(1) == (now + 1) % 5
        s.repeat = False                          # ends with this round, however many there were
        assert [s.step(1) for _ in range(5 - now)][-1] is None and s.now == 4
    s = SL.Slides(4, 0)
    s.bad = {1, 2}
    assert s.peek(1) == 3 and s.step(1) == 3 and s.step(1) == 0
    s.bad = {1, 2, 3}
    assert s.peek(1) is None and s.peek(-1) is None
    s.bad = {0, 1, 2, 3}
    assert s.step(1) is None
    assert SL.Slides(1).peek(1) is None
    for bad in (None, [], "x", {"seconds": "5", "fade": 1, "shuffle": None}, {"seconds": 0}, {"seconds": True}):
        assert SL.options(bad) == SL.DEFAULTS, bad
    assert SL.options({"seconds": 10, "names": True, "old": 1}) == dict(SL.DEFAULTS, seconds=10, names=True)


@check("slideshow: the window - plays, pauses, waits for slow photos, passes over broken ones, and the Library (needs Qt)")
def _():
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtCore, QtTest, QtWidgets
    except ImportError:
        raise _Skip("PySide6 is not installed in this Python")
    import threading
    from unveil import awake, ir_thumbs as IT, slides as SL, slideshow as SS
    from unveil.app import MainWindow
    from unveil.widgets import photo_hub
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    K, key = QtCore.Qt, QtTest.QTest.keyClick
    grey = {"a": 40, "b": 90, "c": 140, "d": 190}
    slow, fulls, asked = threading.Event(), [], []
    slow.set()

    def sized(p, others=(), long_side=0):
        if p == "b":
            slow.wait(15)
        if p not in grey:
            raise ValueError("broken")
        return np.full((200, 300, 3), grey[p], np.uint8), (300, 200)

    def full_picture(p, others=()):
        fulls.append(p)
        return np.full((400, 600, 3), grey[p] + 5, np.uint8)
    old = IT.sized, IT.full_picture, IT.recipe, awake.keep, core.load_state().get("slideshow")
    IT.sized, IT.full_picture, awake.keep = sized, full_picture, asked.append
    IT.recipe = lambda p, others=(): (p, {}) if p == "d" else None      # only d has an edit
    v = w = None

    def until(what):
        t0 = time.time()
        while not what() and time.time() - t0 < 15:
            app.processEvents()
            time.sleep(0.005)
        assert what()

    def middle():
        return v.grab().toImage().pixelColor(v.width() // 2, 200).red()

    def show(names, start=0, **opts):
        core.save_state({"slideshow": dict(SL.DEFAULTS, **opts)})
        s = SS.Slideshow([{"path": n, "rating": 0} for n in names], start)
        s.resize(1100, 760)
        s.show()
        return s
    try:
        # by hand: a slow photo is waited for with the last one still on screen
        slow.clear()
        v = show("ab?d", fade=False, seconds=60)
        until(lambda: v.shown == 0)
        assert abs(middle() - 40) < 3 and v.timer.isActive() and asked == [True]
        key(v, K.Key_Right)
        assert v.slides.now == 1 and v.shown == 0 and v.message and not v.timer.isActive() and abs(middle() - 40) < 3
        slow.set()
        until(lambda: v.shown == 1 and not v.message)
        assert abs(middle() - 90) < 3 and v.timer.isActive()
        key(v, K.Key_Right)                              # the broken one is passed over
        until(lambda: v.shown == 3)
        until(lambda: v.pics[3][1])                      # and the edited one gets its finished picture
        assert abs(middle() - 195) < 3 and set(fulls) == {"d"} and v.slides.bad == {2}
        photo_hub().looksChanged.emit(["d"])             # edited meanwhile
        until(lambda: len(fulls) == 2 and v.pics[3][1])
        key(v, K.Key_Left)
        until(lambda: v.shown == 1)
        # pause, and the controls: gone while it plays, there while it is paused
        assert v.bar.geometry().bottom() == v.height() - 1 and v.bar.isVisible()
        v._hide_bar()
        assert v.bar.isHidden() and v.cursor().shape() == K.BlankCursor
        key(v, K.Key_Space)
        assert not v.playing and not v.timer.isActive() and v.bar.isVisible() and v.play_btn.text() == "Play"
        v._hide_bar()
        assert v.bar.isVisible() and asked == [True, False]
        key(v, K.Key_Space)
        assert v.playing and v.timer.isActive() and asked[-1] is True
        key(v, K.Key_N)
        assert core.load_state()["slideshow"]["names"] is True and v.checks["names"].isChecked()
        assert v.timer.interval() > 50000
        v.secs.setCurrentIndex(0)
        v.secs.activated.emit(0)
        assert v.timer.interval() == 2000 and core.load_state()["slideshow"]["seconds"] == 2
        got = []
        v.ended.connect(got.append)
        key(v, K.Key_Escape)
        assert v.closed and got[0]["path"] == "b" and asked[-1] is False
        # by itself, with fades, to the end; Play starts again
        v = show("ac", fade=True, repeat=False, seconds=2)
        v.opts["seconds"] = 0.05
        until(lambda: v.anim.state() == v.anim.State.Running and 0.3 < v.anim.currentValue() < 0.8)
        t = v.anim.currentValue()
        assert abs(middle() - (40 * (1 - t) + 140 * t)) < 4, "the pictures add up while fading"
        until(lambda: v.finished)
        assert v.shown == 1 and v.old is None and "The end" in v.where.text() and not v.playing
        key(v, K.Key_Space)
        until(lambda: v.shown == 0)
        assert v.playing
        v.close()
        v = show("??")
        until(lambda: "None of these" in v.message)
        assert not v.playing
        key(v, K.Key_Right)
        v.close()
        v = None
        # from the Library: the selection, or everything but rejected photos from the selected one on
        w = MainWindow()
        lib, opened = w.library, []
        w.show()

        class Fake(QtCore.QObject):
            ended = QtCore.Signal(object)
        fake = Fake()
        real, SS.open_slideshow = SS.open_slideshow, lambda tab, es, start=0: (
            opened.append(("".join(e["path"].stem for e in es), start)), fake)[1]
        try:
            lib.slideshow()
            assert not opened and "no photos" in w.status_text()
            lib.entries = [{"path": TMP / f"{n}.jpg", "twin": None, "rec": None, "status": None, "outputs": [], "edited": [],
                            "rating": -1 if n == "b" else 0, "labels": [], "keywords": [], "tag": "", "dev": False}
                           for n in "abcd"]
            lib.show_box.setCurrentIndex(0)
            lib.refresh()
            item = lambda n: lib.items[str(TMP / f"{n}.jpg")]
            lib.slideshow()
            item("c").setSelected(True)
            lib.slideshow()
            fake.ended.emit(lib.entries[3])
            assert [e["path"].stem for e in lib._selected()] == ["d"]
            item("b").setSelected(True)
            lib.slideshow()
            lib.grid.clearSelection()
            lib.show_box.setCurrentText("Rejected")
            lib.refresh()
            lib.slideshow()
            assert opened == [("acd", 0), ("acd", 1), ("bd", 0), ("b", 0)], opened
        finally:
            SS.open_slideshow = real
    finally:
        slow.set()
        IT.sized, IT.full_picture, IT.recipe, awake.keep = old[:4]
        core.save_state({"slideshow": old[4]})
        if v is not None:
            v.close()
        if w is not None:
            w.develop.flush_settings()
            w.server.close()
            w.deleteLater()
        app.processEvents()


def _light_photo():
    """A photo as RAW files are developed (2 stops darker, light above white kept), with four
    bands: dark, mid-grey, just white, and 2 stops above white."""
    img = np.empty((400, 600, 3), np.float32)
    for i, light in enumerate((0.02, 0.18, 1.0, 4.0)):
        img[:, i * 150:(i + 1) * 150] = light / 4
    return C.to_u16(C.to_gamma(img))


@check("HDR: only bright places get brighter, by the light above white; the look and old edits stay the same")
def _():
    import ir_hdr as HD
    from unveil import batch as BT
    assert C.default_params()["hdr"] is False and C.merge_params({"contrast": 5})["hdr"] is False
    img = _light_photo()
    mid = lambda a: [float(a[a.shape[0] // 2, int(a.shape[1] * (i + 0.5) / 4)]) for i in range(4)]

    def run(headroom=4.0, src=img, **p):
        info = {}
        out = BT.render(src, C.merge_params(p), [], "x.nef", headroom, meta={}, dust=[], extras={}, info=info)
        return out, info["hdr"]
    plain, none = run()
    assert none is None
    out, g = run(hdr=True, hdr_boost=0, hdr_peak=4.0)
    assert np.array_equal(out, plain) and g.shape == (200, 300) and g.dtype == np.float32
    dark, grey, white, above = mid(g)
    assert dark == grey == 0 and white < 0.02 and 1.4 < above < 2, mid(g)       # (it nears the limit softly)
    for curve in ("sigmoid", "soft"):                                           # squeezed in, not cut off
        assert mid(run(hdr=True, hdr_boost=0, hdr_peak=4.0, tone_curve=curve)[1])[3] > 1.2, curve
    assert mid(run(hdr=True, hdr_boost=0, hdr_peak=0.5)[1])[3] <= 0.5           # never above the limit
    assert mid(run(hdr=True, hdr_boost=0, exposure=-2.0)[1])[3] < 0.02          # darker: nothing above white left
    # the boost, for photos with nothing above white
    jpeg = C.to_u16(C.to_gamma(np.minimum(C.to_linear(C.to_float(img)) * 4, 1)))
    assert max(mid(run(1.0, jpeg, hdr=True, hdr_boost=0)[1])) == 0
    got = mid(run(1.0, jpeg, hdr=True, hdr_boost=100)[1])
    assert got[0] == got[1] == 0 and got[3] > 1, got
    # what the look makes dark stays dark, also where the scene was bright
    up = np.zeros((40, 40), np.float32) + 2
    assert HD.stops(np.full((40, 40, 3), 0.3, np.float32), up, {"hdr_peak": 4}).max() == 0
    return f"2 stops above white: +{above:.2f}"


@check("HDR: the JPEG is the ordinary photo with a gain map any HDR program finds; metadata, sizes, watermark")
def _():
    import re
    import struct
    import ir_hdr as HD
    from PIL import Image
    from unveil import export_opts as EO
    d = TMP / "hdr"
    d.mkdir(exist_ok=True)
    src = d / "IMG_1.png"
    cv2.imwrite(str(src), scene(601, 401, 3))
    img = cv2.cvtColor(cv2.imread(str(src)), cv2.COLOR_BGR2RGB).astype(np.float32) / 255
    gain = np.tile(np.linspace(0, 1.5, 301, dtype=np.float32), (201, 1))
    a, b = d / "plain.jpg", d / "hdr.jpg"
    EO.save_photo(a, img, src, None)
    EO.save_photo(b, img, src, None, hdr=gain)
    assert not list(d.glob("*.part*")) and np.array_equal(cv2.imread(str(a)), cv2.imread(str(b)))

    def parts(f):
        """The two pictures, found the two ways programs do, and the second one's numbers."""
        data = f.read_bytes()
        xmp = re.search(rb'Item:Semantic="GainMap"[^>]*Item:Length="(\d+)"', data)
        second = data[-int(xmp[1]):]
        at = data.index(b"MPF\0") + 4
        size1, off1 = struct.unpack("<II", data[at + 50 + 4:at + 50 + 12])
        size2, off2 = struct.unpack("<II", data[at + 50 + 20:at + 50 + 28])
        assert off1 == 0 and size1 + size2 == len(data) and data[at + off2:] == second and size2 == len(second)
        assert second[:2] == b"\xff\xd8" and data[size1 - 2:size1] == b"\xff\xd9"
        most = float(re.search(rb'hdrgm:GainMapMax="([\d.]+)"', second)[1])
        iso = second.index(HD._ISO) + len(HD._ISO)
        n = struct.unpack(">HHB14i", second[iso:iso + 61])
        assert n[:3] == (0, 0, 0x40) and [round(x / y, 4) for x, y in zip(n[3::2], n[4::2])] == \
            [0, round(most, 4), 0, round(most, 4), 1, round(1 / 64, 4), round(1 / 64, 4)], n
        assert data[:size1].count(HD._ISO) == 1
        return cv2.imdecode(np.frombuffer(second, np.uint8), cv2.IMREAD_UNCHANGED).astype(np.float32) / 255 * most
    back = parts(b)
    assert back.shape == gain.shape and np.abs(back - gain).max() < 0.05
    with Image.open(b) as im:
        assert im.info.get("icc_profile"), "without a profile programs don't show the HDR"
    # the metadata choices, another colour space; a watermark doesn't glow; a smaller photo
    o = EO.clean({"space": "p3", "mark": "text", "mark_text": "MMMM", "mark_size": 20, "mark_opacity": 100,
                  "author": "Me"})
    EO.save_photo(b, img[:200, :300], src, o, hdr=gain)
    back = parts(b)
    assert back.shape == (100, 150) and back[60:95, 90:].min() < 0.1 < back[:40, 90:].min(), "the watermark glows"
    with Image.open(b) as im:
        assert b"Display P3" in im.info["icc_profile"] and im.getexif()[0x013B] == "Me"
    # the photo's own XMP stays; a gain map described by an older one goes
    own = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="r"><rdf:Description xmp:Rating="4"/></rdf:RDF></x:xmpmeta>'
    raw = a.read_bytes()
    with_own = raw[:2] + HD._segment(0xE1, HD._XMP + own) + raw[2:]
    once = HD.pack(with_own, gain)
    assert b'xmp:Rating="4"' in once and once.count(HD._XMP) == 2
    f = d / "twice.jpg"
    f.write_bytes(HD.pack(once[:len(once) - int(re.search(rb'Item:Length="(\d+)"', once)[1])], gain))
    parts(f)
    assert f.read_bytes().count(b"MPF\0") == 1 and f.read_bytes().count(b"Item:Semantic=\"GainMap\"") == 1
    # TIFF and PNG don't hold it
    EO.save_photo(d / "a.tif", img, src, None)
    EO.save_photo(d / "b.tif", img, src, None, hdr=gain)
    assert (d / "a.tif").read_bytes() == (d / "b.tif").read_bytes()
    try:
        import imagecodecs
        data = (d / "twice.jpg").read_bytes()
        got = imagecodecs.ultrahdr_decode(data, dtype="float16")[..., :3].astype(np.float32)
    except ImportError:
        return "not compared with Google's decoder (imagecodecs isn't installed)"
    want = HD.linear(cv2.imread(str(a))[..., ::-1].astype(np.float32) / 255, cv2.resize(gain, (601, 401)))
    off = np.abs(np.log2((got.sum(2) + 1 / 64) / (want.sum(2) + 1 / 64)))
    assert np.median(off) < 0.05 and np.percentile(off, 95) < 0.3, (np.median(off), np.percentile(off, 95))
    return "Google's decoder agrees"


@check("HDR: Develop's controls, the preview of what gets brighter, saving, batch, undo, the HDR view (needs Qt)")
def _():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
        from unveil import hdr_view as HV
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import batch as BT, develop_store as DS, edit_copy as EC
    from unveil.app import MainWindow

    def wait(cond, secs=30):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False
    d = TMP / "hdrui"
    d.mkdir(exist_ok=True)
    f = d / "IMG_0720.png"
    pic = np.full((600, 900, 3), 60, np.uint8)
    pic[:300] = 250
    cv2.imwrite(str(f), pic)
    ask = QtWidgets.QFileDialog.getSaveFileName
    w = MainWindow()
    try:
        w.resize(1100, 760)
        w.show()
        dv, said = w.develop, []
        dv.status.connect(said.append)
        w.tabs.setCurrentWidget(dv)
        dv.load(f)
        assert wait(lambda: not dv.loading and not dv.provisional and dv.src is not None)
        dv.show_tool("adjust")
        assert dv.hdr_btn.isHidden() and not dv.hdr_chk.isChecked()
        frames = []
        show = dv.canvas.show_frame
        dv.canvas.show_frame = lambda img, *a: (frames.append(img), show(img, *a))
        dv.hdr_chk.click()
        assert dv.params["hdr"] and not dv.hdr_btn.isHidden()
        assert wait(lambda: frames), "no preview"

        def rows(q):
            """The colour of the bright and of the dark half."""
            return [q.pixelColor(q.width() // 2, q.height() * k // 4).getRgb()[:3] for k in (1, 3)]
        assert rows(frames[-1]) == [(250,) * 3, (60,) * 3], "HDR changed the ordinary preview"
        dv.hdr_show_chk.click()

        def shown():                                      # (a preview asked for before the click can still arrive after it)
            (r, _g, b), dark = rows(frames[-1])
            return r > b + 60 and max(dark) - min(dark) < 3 and max(dark) < 50
        assert wait(shown), rows(frames[-1])
        dv.show_tool("look")
        assert not dv.hdr_show_chk.isChecked(), "the preview stayed on in another panel"
        # it goes along with copied settings, and undo takes it back
        dv._commit_edit()
        assert "tone" in EC.FIRST and EC.used(dv._snapshot(), "tone")
        dv.undo()
        assert not dv.params["hdr"] and not dv.hdr_chk.isChecked() and dv.hdr_btn.isHidden(), "undo"
        dv.redo()
        assert dv.params["hdr"] and dv.hdr_chk.isChecked(), "redo"
        # saved: JPEG with it, TIFF without it and says so; Develop selected makes the same file
        for name in ("one.jpg", "one.tif"):
            QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, n=name, **k: (str(d / n), ""))
            said.clear()
            dv.save_dialog()
            assert wait(lambda: (d / name).is_file() and not dv._saving), (name, said)
            assert ("Only JPEG" in said[-1]) == (name == "one.tif"), said
        dv.flush_settings()
        BT.develop_one(f, DS.get(f), d / "two.jpg")
        assert b"hdr-gain-map" in (d / "one.jpg").read_bytes(), "saved without it"
        assert (d / "one.jpg").read_bytes() == (d / "two.jpg").read_bytes(), "Develop selected saves something else"
        # the view: on a screen without HDR it says so
        dv.show_tool("adjust")
        dv.view_hdr()
        assert wait(lambda: dv.hdr_view is not None and dv.hdr_view.hdr is not None), said
        v = dv.hdr_view
        screen = "HDR screen" if v.hdr else "screen without HDR"
        assert v.page.property("note").startswith("HDR\n" if v.hdr else "This screen isn't showing HDR"), \
            (v.hdr, v.page.property("note"))
        assert v.hdr or v.pictures.img.pixelColor(2, 2).red() == 250
        # and what it hands to one that has it: light, white as bright as in other programs
        key = lambda k: QtWidgets.QApplication.sendEvent(v, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, k,
                                                                            QtCore.Qt.NoModifier))
        v.start(True, white=2.5)
        light = v.pictures.img.pixelColor(2, 2).getRgbF()[0] if v.pictures.img.format() != \
            QtGui.QImage.Format_RGBA16FPx4 else np.frombuffer(v.pictures.img.constBits(), np.float16)[0]
        key(QtCore.Qt.Key_Space)
        plain = np.frombuffer(v.pictures.img.constBits(), np.float16)[0]
        assert abs(plain - 2.5 * ((250 / 255 + 0.055) / 1.055) ** 2.4) < 0.01 and light > plain * 1.3, (light, plain)
        key(QtCore.Qt.Key_Escape)
        assert wait(lambda: dv.hdr_view is None)
    finally:
        QtWidgets.QFileDialog.getSaveFileName = ask
        w.develop.close()
        DS.forget(f)
        w.close()

    class Screens:                                    # two screens, as Windows describes them
        NAMES = {7: "\\\\.\\DISPLAY1", 8: "\\\\.\\DISPLAY2"}

        class MonitorFromWindow:
            def __new__(cls, *_):
                return 1

        def GetMonitorInfoW(self, _mon, info):
            info._obj.name[:12] = [ord(c) for c in self.NAMES[8]]
            return 1

        def GetDisplayConfigBufferSizes(self, _f, a, b):
            a._obj.value, b._obj.value = 2, 4
            return 0

        def QueryDisplayConfig(self, _f, _n, paths, *_):
            for i, (src, target) in enumerate(((7, 70), (8, 80))):
                paths[i * 18 + 2], paths[i * 18 + 7] = src, target
            return 0

        def DisplayConfigGetDeviceInfo(self, q):
            h = q._obj.header
            if h.type == 1:
                q._obj.name[:12] = [ord(c) for c in self.NAMES[h.id]]
            else:
                q._obj.level = {70: 1000, 80: 3000}[h.id]
            return 0
    assert HV.white_level(5, Screens()) == 3.0, "the brightness of the wrong screen"
    assert HV.white_level(5, object()) == 203 / 80
    return screen


# ================================================================ 1.19: MIDI controllers
@check("MIDI: messages, telling knobs from buttons, waiting knobs, and a damaged file")
def _():
    import ctypes as ct
    from unveil import midi as M, midi_map as MM, shortcuts as SC
    assert M.parse(bytes((0xBA, 1, 64))) == ("cc/11/1", 64, 127) and M.parse(bytes((0x9A, 8, 127))) == ("note/11/8", 127, 127)
    assert M.parse(bytes((0x8A, 8, 64)))[1] == 0 and M.parse(bytes((0xE0, 0, 64))) == ("bend/1/0", 8192, 16383)
    assert M.parse(bytes((0xC0, 5))) == ("prog/1/5", 127, 127)
    assert all(M.parse(bytes(x)) is None for x in ((), (0xF8,), (0xFE, 0, 0), (0xD0, 5, 0), (10, 10)))
    assert M.message("cc/11/1", 1.0) == bytes((0xBA, 1, 127)) and M.message("bend/2/0", 0) == bytes((0xE1, 0, 0))
    assert M.message("note/1/1", 1) is None
    assert ct.sizeof(M.InCaps) == 76 and ct.sizeof(M.OutCaps) == 84 and ct.sizeof(M.SeqEvent) == 28
    assert M.windows_name("2- X-TOUCH MINI") == "X-TOUCH MINI" and \
        M.windows_name("MIDIIN2 (nano)") == M.windows_name("MIDIOUT2 (nano)") == "nano port 2"
    assert M.number_doubles(["a", "b", "a"]) == ["a", "b", "a (2)"]
    # ALSA's own library agrees about how an event is laid out
    alsa = "no ALSA here"
    try:
        a = ct.CDLL("libasound.so.2")
    except OSError:
        a = None
    if a is not None:
        dev, e = ct.c_void_p(), M.SeqEvent()
        assert a.snd_midi_event_new(ct.c_size_t(16), ct.byref(dev)) == 0
        a.snd_midi_event_no_status(dev, 1)
        for data in ((0xBA, 1, 64), (0x9A, 8, 127), (0x81, 8, 3), (0xE3, 5, 100), (0xC2, 9)):
            data = bytes(data)
            ct.memset(ct.byref(e), 0, ct.sizeof(e))
            assert a.snd_midi_event_encode(dev, data, ct.c_long(len(data)), ct.byref(e)) == len(data)
            assert M.event_bytes(e) == data, data
            if data[0] >> 4 in (0xB, 0xE):
                buf = ct.create_string_buffer(8)
                n = a.snd_midi_event_decode(dev, buf, ct.c_long(8), ct.byref(M.fill_event(M.SeqEvent(), data)))
                assert buf.raw[:n] == data, (n, buf.raw)
        a.snd_midi_event_free(dev)
        alsa = "ALSA agrees"

    def learn(*msgs, gap=0.05):
        ln, t = MM.Learner(), 0.0
        for c, v in msgs:
            t += gap
            ln.feed("X|" + c, v, t)
            got = ln.result(t)
            if got:
                return got
        return ln.result(t + 0.6) or ln.result(t + 1.6)
    knob = [("cc/1/7", v) for v in (60, 61, 62, 64)]
    assert learn(*knob) == ("X|cc/1/7", "knob") and learn(("cc/1/7", 60)) == ("X|cc/1/7", "knob")
    assert learn(("note/1/3", 90), ("note/1/3", 0)) == ("X|note/1/3", "button")
    assert learn(("cc/1/3", 127), ("cc/1/3", 0)) == ("X|cc/1/3", "button")
    assert learn(*[("cc/1/7", v) for v in (1, 1, 2, 1)])[1] == "endless"
    assert learn(*[("cc/1/7", v) for v in (65, 65, 66)])[1] == "endless64"
    assert learn(("note/1/104", 127), *[("bend/1/0", v) for v in (100, 220, 400)]) == ("X|bend/1/0", "knob")
    assert learn(*[(c, v) for v in (50, 51, 52) for c in ("cc/1/1", "cc/1/33")])[0] == "X|cc/1/1", "a fine fader"
    assert MM.Learner().result(5) is None
    assert [MM.clicks(v, "endless") for v in (1, 3, 127, 125, 65, 67)] == [1, 3, -1, -3, -1, -3]
    assert [MM.clicks(v, "endless64") for v in (65, 63)] == [1, -1]
    # the ends and the middle are exact, and what is sent back is where the knob would be
    for lo, hi in ((-300, 300), (0, 100), (30, 300)):
        for top in (127, 16383):
            assert MM.place(0, top, lo, hi) == lo and MM.place(top, top, lo, hi) == hi
            assert MM.place((top + 1) // 2, top, lo, hi) == round((lo + hi) / 2)
            assert all(abs(round(MM.part(MM.place(v, top, lo, hi), lo, hi, top) * top) - v) <= top / (hi - lo) + 1
                       for v in range(0, top + 1, max(1, top // 127)))
    # a waiting knob takes hold when it passes the slider, also in a quick turn
    k = MM.Knob()
    assert k.turn(10, 127, "knob", 0, -100, 100, "wait") is None and k.turn(40, 127, "knob", 0, -100, 100, "wait") is None
    assert k.turn(80, 127, "knob", 0, -100, 100, "wait") == MM.place(80, 127, -100, 100)
    at = k.put
    assert k.turn(127, 127, "knob", at, -100, 100, "wait") == 100, "it has hold: any step is followed"
    assert k.turn(126, 127, "knob", 0, -100, 100, "wait") is None, "the slider was moved meanwhile"
    assert MM.Knob().turn(10, 127, "knob", 0, -100, 100, "jump") == MM.place(10, 127, -100, 100)
    assert MM.Knob().turn(70, 127, "knob", 0, -100, 100, "send") and MM.Knob().turn(70, 127, "knob", 0, -100, 100, "wait") is None
    assert MM.Knob().turn(2, 127, "endless", 99, -100, 100, "wait") == 100

    keep = core.load_state().get("midi")
    try:
        core.save_state({"midi": {}})
        assert not MM.is_on() and MM.mode() == "wait" and MM.current() == {}
        MM.assign("X|cc/1/1", "slider.exposure", "knob")
        MM.assign("X|note/1/1", "slider.exposure", "button")
        MM.assign("X|note/1/2", "develop.next", "button")
        assert MM.controls("slider.exposure") == ["X|cc/1/1", "X|note/1/1"]
        MM.assign("X|cc/1/2", "slider.exposure", "endless")          # another knob: the first is free again
        MM.assign("X|note/1/1", "develop.next", "button")
        assert MM.controls("slider.exposure") == ["X|cc/1/2"] and MM.controls("develop.next") == ["X|note/1/1"]
        MM.set_on(True)
        core.flush_state()
        core._STATE["data"] = None
        assert MM.is_on() and MM.current() == {"X|cc/1/2": ("slider.exposure", "endless"),
                                               "X|note/1/1": ("develop.next", "button")}
        MM.remove("develop.next")
        assert list(MM.current()) == ["X|cc/1/2"]
        for bad in ("x", [1], {"map": [1], "mode": 5, "on": "yes"}, {"mode": ["wait"], "map": {
                "X|cc/1/1": 5, "nothing": {"to": "a", "kind": "knob"}, "X|cc/1/\u00b2": {"to": "a", "kind": "knob"},
                "X|cc/1": {"to": "a", "kind": "knob"}, "X|cc/1/1/1": {"to": "a", "kind": "knob"},
                "X|cc/1/2": {"to": "a", "kind": []}, "X|cc/1/3": {"to": None, "kind": "knob"}}}):
            core.save_state({"midi": bad})
            assert MM.current() == {} and MM.mode() == "wait" and not MM.is_on(), bad
    finally:
        core.save_state({"midi": keep or {}})
    name, many = MM.layout_for("X-TOUCH MINI")
    assert len(many) == 16 + 16 + 2 + 32 and all(t in SC.BY_ID or t.startswith("slider.") for t, _k in many.values())
    assert MM.layout_for("nanoKONTROL2") is None
    return alsa


@check("MIDI: knobs and buttons at work in every tab, and the setup window (needs Qt)")
def _():
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        raise _Skip("PySide6 is not installed in this Python")
    import queue
    import threading
    from unveil import compare as CP, develop_store as DS, midi as M, midi_map as MM
    from unveil.app import MainWindow
    from unveil.midi_control import MidiControl, action_list
    from unveil.midi_panel import MidiDialog
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    class Fake:
        """A controller that isn't there."""
        plugged, sent, inbox = ["X-TOUCH MINI"], [], queue.Queue()

        def __init__(self, deliver):
            self.deliver, self.event = deliver, threading.Event()

        def refresh(self):
            return list(self.plugged), {"Other": "in use by another program"}

        def send(self, name, data):
            self.sent.append((name, data))

        def wait(self, _secs):
            self.event.wait(0.02)
            self.event.clear()
            while not self.inbox.empty():
                self.deliver("X-TOUCH MINI", self.inbox.get())

        def wake(self):
            self.event.set()

        def close(self):
            self.sent.append("closed")

    def until(ok, what, secs=15):
        end = time.time() + secs
        while not ok():
            assert time.time() < end, what
            app.processEvents()
            time.sleep(0.005)

    def turn(n, *values):
        for v in values:
            m.receive(f"X-TOUCH MINI|cc/11/{n}", v, 127)

    def press(n, v=127):
        m.receive(f"X-TOUCH MINI|note/11/{n}", v, 127)
    keep, look = core.load_state().get("midi"), M.LOOK_EVERY
    core.save_state({"midi": {}})
    M.LOOK_EVERY = 0.05
    w = MainWindow()
    d = v = None
    f, f2 = TMP / "midi1.jpg", TMP / "midi2.jpg"
    try:
        w.midi.stop()
        m = w.midi = MidiControl(w, Fake)
        assert m.service is None and m.status() == "Off."
        w.show()
        w.activateWindow()
        dv = w.develop
        ids = [s.id for s in m.sliders.values()]
        assert len(ids) == len(set(ids)) and all(not s.group.startswith(":") and s.group[-1] != " " for s in m.sliders.values())
        names = [(s.group, s.name) for s in m.sliders.values()]
        assert len(names) == len(set(names)), "two sliders can't be told apart"
        assert all(t in m.sliders or t in {a.id for a in action_list()} for t, _k in MM.layout_for("X-TOUCH MINI")[1].values())
        # the window: switching on, the ready-made layout
        d = MidiDialog(m, w)
        d.show()
        d.on_chk.setChecked(True)
        until(lambda: m.devices == ["X-TOUCH MINI"], "the controller wasn't found")
        assert "Connected: X-TOUCH MINI." in d.state_lbl.text() and "in use by another program" in d.state_lbl.text()
        assert not d.layout_btn.isHidden()
        d.use_layout()
        assert MM.mode() == "send" and d.layout_btn.isHidden() and d.items["slider.exposure"].text(1) == \
            "X-TOUCH MINI knob 3, button 2", d.items["slider.exposure"].text(1)
        until(lambda: ("X-TOUCH MINI", bytes((0xBA, 3, 64))) in Fake.sent, "the slider's value wasn't sent")
        # moving a control finds it in the list; assigning, through the thread
        d.search.setText("glow")
        Fake.inbox.put(bytes((0xBA, 4, 70)))
        until(lambda: d.picked() == "slider.contrast", "the control wasn't found in the list")
        assert not d.search.text() and dv.params["contrast"] == 0, "sliders stay while the window is open"
        d.tree.setCurrentItem(d.items["slider.gamma"])
        d.assign()
        assert d.learner is not None and "Midtones" in d.say.text()
        for x in (30, 31, 32):
            Fake.inbox.put(bytes((0xBA, 4, x)))
        until(lambda: d.pending, "the knob wasn't recognised")
        assert "already used for \u2018Contrast\u2019" in d.say.text() and MM.controls("slider.gamma") == []
        d._stop()
        assert MM.current()["X-TOUCH MINI|cc/11/4"][0] == "slider.contrast"
        d.assign()
        for x in (30, 31, 32):
            Fake.inbox.put(bytes((0xBA, 4, x)))
        until(lambda: d.pending, "the knob wasn't recognised")
        d.take_btn.click()
        assert MM.controls("slider.gamma") == ["X-TOUCH MINI|cc/11/4"] and not d.kind_box.isHidden()
        assert len(MM.controls("slider.contrast")) == 1
        d.tree.setCurrentItem(d.items["develop.next"])               # a command needs a button
        d.assign()
        for x in (30, 31, 32):
            Fake.inbox.put(bytes((0xBA, 4, x)))
        until(lambda: "needs a button" in d.say.text(), "a knob was taken for a command")
        d.clear()
        assert MM.controls("develop.next") == [] and d.kind_box.isHidden()
        MM.assign_all(MM.layout_for("X-TOUCH MINI")[1])
        d.accept()
        MM.set_mode("wait")
        m.reload()

        # Develop: a turn is one step to undo
        for i, p in enumerate((f, f2)):
            cv2.imwrite(str(p), scene(300, 200, seed=i))
            DS.forget(p)
        w.activateWindow()
        w.tabs.setCurrentWidget(dv)
        dv.load(f)
        until(lambda: not dv.loading and dv.src is not None, "the photo didn't open")
        assert m.place() == {"develop", "paint", "photo"}
        steps = len(dv._undo)
        turn(3, 20)
        assert dv.params["exposure"] == 0 and "turn the knob" in w.status_text()
        turn(3, 70, 80, 96)
        assert abs(dv.params["exposure"] - 3 * 32 / 63) < 0.02 and w.status_text().startswith("Exposure: +1.5"), w.status_text()
        assert dv.sliders["exposure"].slider.isSliderDown()
        until(lambda: not m.held, "the slider wasn't let go")
        assert not dv.sliders["exposure"].slider.isSliderDown()
        dv._commit_edit()
        assert len(dv._undo) == steps + 1, (steps, len(dv._undo))
        press(18)                                                     # (develop.undo)
        assert dv.params["exposure"] == 0, "undo"
        turn(3, 97)
        assert dv.params["exposure"] == 0, "after undo the knob waits again"
        turn(3, 60)
        assert dv.params["exposure"] < 0
        press(2)
        assert dv.params["exposure"] == 0 and not m.held, "pressing the knob resets"
        # buttons
        press(10)
        press(10, 0)
        assert dv.tool == "crop"
        dv.toggle_crop(False)
        press(15)
        assert dv.orig_chk.isChecked()
        press(15, 0)
        assert not dv.orig_chk.isChecked()
        press(23)
        assert abs(dv.canvas.zoom - 1) < 1e-6
        # sliders that can't be used now stay as they are
        MM.assign("X-TOUCH MINI|cc/11/1", "mask.exposure", "endless")
        m.reload()
        turn(1, 1)
        assert dv.adj_rows["exposure"].value() == 0
        dv.add_adjustment(None)
        turn(1, 1, 1)
        assert abs(dv._cur_adj()["exposure"] - 0.06) < 1e-6, dv._cur_adj()
        MM.assign("X-TOUCH MINI|note/11/9", "paint.larger", "button")
        m.reload()
        press(9)
        assert "works while painting" in w.status_text()
        dv.toggle_fill_tool(True) if not dv.fill_btn.isChecked() else None
        size = dv.fill_size_row.value()
        press(9)
        assert dv.fill_size_row.value() > size
        # many messages at once, through the thread
        MM.assign("X-TOUCH MINI|cc/11/1", "slider.vibrance", "knob")
        m.reload()
        for x in range(0, 128):
            Fake.inbox.put(bytes((0xBA, 1, x)))
        until(lambda: dv.params["vibrance"] == 100, "the knob's last position was lost")
        # the controller is told, but not while its knob is turned
        MM.set_mode("send")
        m.reload()
        until(lambda: not m.held and not m.unsent, "not sent")
        Fake.sent.clear()
        dv.sliders["vibrance"].set_value(-100)
        until(lambda: ("X-TOUCH MINI", bytes((0xBA, 1, 0))) in Fake.sent, "a slider moved elsewhere wasn't sent")
        # other tabs: the same button does the same there
        done = []
        w.review.decide = done.append
        MM.assign("X-TOUCH MINI|note/11/40", "review.keep", "button")
        MM.assign("X-TOUCH MINI|note/11/41", "library.rate3", "button")
        m.reload()
        w.tabs.setCurrentWidget(w.review)
        app.processEvents()
        press(40)
        press(10)
        assert done == ["keep"] and "doesn't work here" in w.status_text()
        before = dv.params["vibrance"]
        turn(1, 0, 60, 127)
        assert dv.params["vibrance"] == before and "Develop tab" in w.status_text()
        w.review.preview.set_photo_size(300, 200)
        press(23)
        assert abs(w.review.preview.zoom - 1) < 1e-6
        e, rated = {"path": f, "name": f.name, "rating": 0}, []
        v = CP.Viewer([e], [e], lambda es, n: rated.append(n))
        v.show()
        v.activateWindow()
        app.processEvents()
        press(41)
        press(23)
        assert rated == [3], "stars in Compare"
        # unplugged while a button is down, and off
        w.activateWindow()
        w.tabs.setCurrentWidget(dv)
        app.processEvents()
        press(15)
        assert dv.orig_chk.isChecked()
        Fake.plugged = []
        until(lambda: not m.devices, "unplugging wasn't noticed")
        assert not dv.orig_chk.isChecked() and "Other" in m.status()
        m.set_on(False)
        assert Fake.sent[-1] == "closed" and m.status() == "Off." and not MM.is_on()

        def broken(_deliver):
            raise M.MidiError("no luck")
        m.make = broken
        m.start()
        until(lambda: m.problem, "the problem wasn't told")
        assert m.status() == "MIDI can't be used: no luck."
    finally:
        M.LOOK_EVERY = look
        w.midi.stop()
        core.save_state({"midi": keep or {}})
        for x in (d, v):
            if x is not None:
                x.close()
                x.deleteLater()
        w.develop.flush_settings()
        w.server.close()
        w.close()
    return f"{len(ids)} sliders"


# ================================================================ 1.19: the new features together
@check("together: skin area, red eye, HDR and keywords in one saved photo, also from a photo that was HDR already")
def _():
    from unveil import batch as BT, develop_store as DS, keywords as KW, printing as PR
    import ir_grade as G
    import ir_hdr as HD
    import ir_xmp
    d = TMP / "together"
    d.mkdir(exist_ok=True)
    f = d / "a.jpg"
    img = np.full((300, 400, 3), 235, np.uint8)
    img[:, :200] = (120, 150, 210)                                     # (BGR) skin
    cv2.circle(img, (300, 150), 14, (40, 30, 220), -1)                 # a red eye
    cv2.imwrite(str(f), img, [cv2.IMWRITE_JPEG_QUALITY, 98])
    f.write_bytes(HD.pack(f.read_bytes(), np.ones((150, 200), np.float32)))      # as a phone saves it
    KW.edit(f, add=["Oslo", "Tom & Eva"])
    look = next(p for p in C.BUILTIN_PRESETS if p["name"].startswith("Aerochrome"))
    p = C.merge_params(look["params"])
    pick = [float(np.median(v)) for v in G._ratios(C.to_float(C.load_photo(f)[0])[140:160, 40:60])]
    p.update(spots_ref=[400, 300], hdr=True, skin=[pick], skin_amount=100.0,
             spots=[{"x": 100, "y": 0, "r": 16, "kind": "eye"}],
             skin_area=[{"pts": [[-150, 0], [-150, 1]], "r": 40, "feather": 0.1, "strength": 1.0, "erase": False}])
    s = {"params": p, "steps": look.get("steps") or []}
    out = BT.develop_one(f, s, d / "out.jpg")
    data = out.read_bytes()
    assert data.count(b"MPF\0") == 1 and data.count(b'Item:Semantic="GainMap"') == 1, "saved without its HDR"
    assert KW.inside(out) == ["Oslo", "Tom & Eva"], KW.inside(out)
    # keywords stay when the rest of the XMP describes another HDR photo
    stale = HD.pack(f.read_bytes(), np.ones((150, 200), np.float32), xmp=ir_xmp.packet(["Oslo"]))
    (d / "stale.jpg").write_bytes(stale)
    assert KW.inside(d / "stale.jpg") == ["Oslo"] and stale.count(b'Item:Semantic="GainMap"') == 1
    # each did its own part of the picture: a black pupil, and skin that is protected only where it was painted
    got = cv2.imread(str(out)).astype(int)
    assert got[145:155, 295:305].max() < 20, "the red eye is still there"
    assert np.abs(got[150, 50] - got[150, 150]).max() > 40, "the painted skin area has no effect"
    # printed without the HDR part, but otherwise the same
    DS.put(f, s)
    try:
        assert np.abs(PR.full(PR.Item(str(f), (), s))[..., ::-1] * 255 - got).mean() < 3
    finally:
        DS.forget(f)


@check("together: renaming in an open album keeps the album, place, keywords and edit; the slideshow and undo (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    from unveil import albums as AL, develop_store as DS, keywords as KW, places as PL, rename as RN
    from unveil.app import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    d = TMP / "togtab"
    d.mkdir()
    a, b = d / "A.jpg", d / "B.jpg"
    for i, f in enumerate((a, b)):
        cv2.imwrite(str(f), scene(300, 200, i + 40))

    def wait(done, what):
        t0 = time.time()
        while not done():
            assert time.time() - t0 < 30, what
            app.processEvents()
            time.sleep(0.01)
    were = core.load_state().get("library_pairs", True)
    AL._STORE = None
    w = MainWindow()
    try:
        lib = w.library
        w.resize(1400, 900)
        w.show()
        w.tabs.setCurrentWidget(lib)
        lib.show_box.setCurrentIndex(0)
        id_ = AL.store().create("Trip", [a, b])
        KW.edit(a, add=["Oslo"])
        DS.put(a, {"params": dict(C.default_params(), contrast=20.0)})
        lib.open_album(id_)
        wait(lambda: len(getattr(lib, "entries", [])) == 2, "the album wasn't read")
        lib.show_map(True)
        wait(lambda: all("place" in e for e in lib.entries), "the places weren't read")
        lib._select_rows([0])
        assert lib._selected()[0]["path"] == a
        lib.set_place((59.9, 10.7))
        wait(lambda: lib._place_undo and not lib.placing, "the place wasn't saved")
        assert lib.map_page.fitted == id_, "the map can't tell two albums apart"
        lib.slideshow()
        show = lib.show_window
        gone = []
        show.destroyed.connect(lambda *_: gone.append(1))
        # the two swap their names
        rows = [RN.Row((a,), ("B.jpg",)), RN.Row((b,), ("A.jpg",))]
        lib._run_rename(rows, False)
        wait(lambda: not lib.renaming and gone, "the slideshow stayed open, with the old names")
        wait(lambda: len(lib.entries) == 2 and all("place" in e for e in lib.entries), "the album wasn't read again")
        e = next(e for e in lib.entries if e["path"] == b)
        assert e["keywords"] == ["Oslo"] and e["place"][:2] == (59.9, 10.7) and DS.get(b)["params"]["contrast"] == 20, e
        assert sorted(map(str, AL.store().photos(id_))) == [str(a), str(b)] and lib.album == id_
        assert PL.of_photo([a]) is None and DS.get(a) is None and not KW.for_export(a) and KW.for_export(b) == ["Oslo"]
        # Undo on the map now means the photo's new name
        lib.undo_place()
        wait(lambda: not lib.placing and PL.of_photo([b]) is None, "Undo went to the photo that has the old name")
        assert PL.of_photo([a]) is None
    finally:
        w.close()
        DS.forget(a)
        DS.forget(b)
        core.save_state({"library_pairs": were, "library_album": ""})
        AL._STORE = None


@check("together: MIDI buttons in the slideshow and the HDR view, the skin brush on a knob, one overlay at a time (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    from unveil import shortcuts as SC, slideshow as SS
    from unveil.app import MainWindow
    from unveil.hdr_view import HdrView
    from unveil.midi_control import action_list
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    f = TMP / "togmidi.jpg"
    cv2.imwrite(str(f), scene(300, 200, 5))
    ids = [a.id for a in action_list()]
    assert len(ids) == len(set(ids)) and {"slideshow.play", "slideshow.names", "hdr.on_off", "library.print", "library.map",
                                          "library.album", "library.rename"} <= set(ids)
    assert "slideshow.next" not in ids and "viewer.next" not in ids, "Next photo is listed more than once"
    for a in SC.ACTIONS:                                   # as they come, no key means two things
        assert not SC.clashes(a.id, a.keys), (a.id, SC.clashes(a.id, a.keys))
    w = MainWindow()
    v = h = None
    try:
        w.show()
        m, dv = w.midi, w.develop
        assert "brush.skin" in m.sliders and "slider.hdr_peak" in m.sliders
        m.map = {"X|note/1/1": ("slideshow.play", "button"), "X|note/1/2": ("develop.next", "button"),
                 "X|note/1/3": ("hdr.on_off", "button")}
        press = lambda n: m.receive(f"X|note/1/{n}", 127, 127)
        v = SS.Slideshow([{"path": f, "twin": None, "outputs": []}] * 3, 0, w)
        v.show()
        m._window = lambda: v
        assert m.place() == {"slideshow"} and v.playing
        press(1)
        press(2)
        assert not v.playing and v.slides.now == 1
        v.close()
        v = None
        h = HdrView(np.full((20, 30, 3), 0.9, np.float32), np.ones((20, 30), np.float32))
        h.start(True, white=2.5)
        m._window = lambda: h
        assert h.with_gain and m.place() == {"hdr"}
        press(3)
        assert not h.with_gain and "Space" in h.page.property("note")
        # the two boxes that colour the preview
        dv.hdr_show_chk.setChecked(True)
        dv.skin_show_chk.setChecked(True)
        assert not dv.hdr_show_chk.isChecked()
        dv.hdr_show_chk.setChecked(True)
        assert not dv.skin_show_chk.isChecked()
    finally:
        for x in (v, h):
            if x is not None:
                x.close()
        w.close()


@check("Smart masks: finding, keeping, copying, placing, and brush strokes on top")
def _():
    import copy
    import ir_smart as S
    import ir_tone as T
    from unveil import batch as BT, edit_copy as EC, models as MD, smart_masks as SM
    real = S.find_sky, S.find_subject, S.look_at, S.find_object, MD.Pack.ready, MD.gives_scores
    MD.gives_scores = lambda: False                        # the sky by itself, as on a phone
    half = np.zeros((400, 600), np.float32)
    half[:200] = 1
    calls = []
    S.find_sky = lambda x, run: calls.append("sky") or half
    S.find_subject = lambda x, run, *_: calls.append("subject") or half[::-1].copy()
    S.look_at = lambda x, run: calls.append("look") or "seen"
    S.find_object = lambda x, seen, run, box, points, *_: half * (0.5 if points else 1.0)
    MD.Pack.ready = lambda self: True
    try:
        # brush strokes and drawn shapes without a smart mask come out as they always did
        Y, X = np.mgrid[0:400, 0:600].astype(np.float32)
        st = lambda y, erase=False: {"pts": [[-50, y], [50, y]], "r": 40, "feather": 0.3, "strength": 1.0, "erase": erase}
        brush = {"type": "brush", "strokes": [st(-100), st(-100, True)]}
        assert T.shape_mask([brush], X, Y, (600, 400), 600, 400)[100, 300] < 0.05
        img = np.full((400, 600, 3), 0.4, np.float32)
        f = SM.Finder(img)
        sky = SM.new_shape("sky")
        assert abs(f.fill(sky) - 0.5) < 0.01 and sky["size"] == [600, 400] and len(sky["mask"]) == 20
        assert f.find("sky")[0] == sky["mask"] and calls == ["sky"], "only worked out once"
        back = SM.new_shape("background")
        f.fill(back)
        m = T.shape_mask([sky], X, Y, (600, 400), 600, 400)
        assert m[50].min() > 0.98 and m[350].max() < 0.02
        assert np.allclose(T.shape_mask([back], X, Y, (600, 400), 600, 400)[[50, 350]].mean(1), [1, 0], atol=0.02)
        # the same mask on the photo at half the size
        m = T.shape_mask([sky], X / 2 - 0.25, Y / 2 - 0.25, (600, 400), 300, 200)
        assert m[50].min() > 0.98 and m[350].max() < 0.02
        # the brush takes away from it and adds to it, whatever comes first in the list
        for order in (1, -1):
            shapes = [sky, {"type": "brush", "strokes": [st(-100, True), st(100)]}][::order]
            m = T.shape_mask(shapes, X, Y, (600, 400), 600, 400)
            assert m[100, 300] < 0.05 and m[300, 300] > 0.95 and m[100, 20] > 0.95 and m[300, 20] < 0.05, order
        # a mask that isn't found yet changes nothing, not even inverted
        adj = {"name": "a", "on": True, "shapes": [SM.new_shape("sky")], "invert": True, "exposure": -2.0, "opacity": 100}
        assert T.adjustment_mask(adj, img, {}).max() == 0
        # copying: found again on the other photo; an object and drawn shapes keep their place
        obj = dict(SM.new_shape("object"), box=[0, 0, 1, 1], points=[])
        f.fill(obj)
        params = dict(C.default_params(), local=[dict(adj, invert=False, shapes=[sky, back, obj])], spots_ref=[600, 400])
        before = copy.deepcopy(params)
        there = SM.for_another_photo(params)
        assert params == before and [s["kind"] for s in SM.waiting(there)] == ["sky", "background"]
        assert SM.placed(params["local"]) and not SM.placed([dict(adj, shapes=[sky])])
        own = EC.fresh(TMP / "x.png")
        own["params"].update(spots=[{"x": 5, "y": 5, "r": 9}], spots_ref=[3000, 2000])
        src = EC.fresh(TMP / "y.png")
        src["params"].update(local=[dict(adj, shapes=[sky])], spots_ref=[600, 400])
        got, left = EC.merge(own, src, ["masks"])
        assert not left and got["params"]["local"] and got["params"]["spots_ref"] == [3000, 2000]
        src["params"]["local"][0]["shapes"].append(obj)
        assert EC.merge(own, src, ["masks"])[1] == ["masks"]
        # exporting finds what is waiting, and says what is missing without the models
        info = {}
        look = dict(C.default_params(), local=[dict(adj, invert=False, shapes=[SM.new_shape("sky")])])
        out = BT.render(img, C.merge_params(look), [], TMP / "x.png", info=info)
        assert out[50].mean() < 0.7 * out[350].mean() and not SM.waiting(info["params"]) and SM.waiting(look)
        MD.Pack.ready = lambda self: False
        try:
            BT.render(img, C.merge_params(look), [], TMP / "x.png")
            raise AssertionError("no error without the models")
        except RuntimeError as e:
            assert "smart mask" in str(e)
        look["local"][0]["on"] = False
        BT.render(img, C.merge_params(look), [], TMP / "x.png")          # (switched off: not needed)
        assert SM._read("../../settings") is None
    finally:
        S.find_sky, S.find_subject, S.look_at, S.find_object, MD.Pack.ready, MD.gives_scores = real


@check("Smart masks: the sky models that come with Unveil are whole, and find a sky by day and at night (needs ONNX Runtime)")
def _():
    import hashlib
    import ir_smart as S
    from unveil import models as MD, smart_masks as SM
    for f in SM.PACK.files[:2]:
        data = MD.path_of(f).read_bytes()
        assert f.name in S.SKY_MODELS and len(data) == f.size and hashlib.sha256(data).hexdigest() == f.sha256
    assert S._no_memory().shape == (1, 256, 1, 1)
    if not MD.runtime_ready():
        raise _Skip("ONNX Runtime not installed here")
    rng = np.random.default_rng(1)                         # soft clouds over dark, rough hills
    yy, xx = np.mgrid[0:400, 0:600].astype(np.float32)
    soft, rough = (cv2.normalize(cv2.GaussianBlur(rng.random((400, 600), np.float32), (0, 0), r), None, 0, 1, cv2.NORM_MINMAX)
                   for r in (25, 1.2))
    img = np.where(yy < 240 + 25 * np.sin(xx / 70), 0.7 - 0.0006 * yy + 0.15 * soft, 0.08 + 0.3 * rough)
    m = S.find_sky(np.repeat(img[..., None], 3, 2).astype(np.float32), MD.run)
    assert m.shape == (400, 600) and m[:180].mean() > 0.8 and m[320:].mean() < 0.2, (m[:180].mean(), m[320:].mean())
    # at night: stars and a band of the Milky Way over a dark ridge
    h, w = 600, 900
    yy, xx = np.mgrid[:h, :w].astype(np.float32)
    ridge = 420 + 40 * np.sin(xx / 90) + 25 * np.sin(xx / 37)
    stars = np.zeros((h, w), np.float32)
    stars[rng.integers(0, h, 2500), rng.integers(0, w, 2500)] = rng.uniform(0.5, 6, 2500)
    sky = 0.1 + 0.1 * yy / h + 0.12 * np.exp(-((xx - yy / 2 - 300) / 90) ** 2) + cv2.GaussianBlur(stars, (0, 0), 0.9)
    img = np.clip(np.where(yy < ridge, sky, 0.015) + rng.normal(0, 0.008, (h, w)), 0, 1)
    m = S.find_sky(np.repeat(img[..., None], 3, 2).astype(np.float32), MD.run)
    assert m[yy < ridge].mean() > 0.9 and m[yy > ridge].mean() < 0.1, (m[yy < ridge].mean(), m[yy > ridge].mean())


@check("Masks: those that may be wrong are marked, until somebody says they are right")
def _():
    import ir_parts as P
    from unveil import smart_masks as SM
    # a model that is sure of the left and not of the right, where it says 55% wall and 45% plant
    h, w = 400, 600
    p = np.zeros((len(P.PARTS), h, w), np.float32)
    sky, plants, walls = (P.PARTS.index(k) for k in ("sky", "plants", "walls"))
    p[sky, :200], p[plants, 200:, :300], p[walls, 200:, 300:], p[plants, 200:, 300:] = 1, 1, 0.55, 0.45
    out = {k: (p.argmax(0) == P.PARTS.index("other" if k == "rest" else k)).astype(np.float32) for k in ("sky", "plants", "walls", "rest")}
    where, about = P._doubts(p, out, np.zeros((h, w), np.float32))
    assert about["walls"][0] > 0.95 and about["walls"][1] == "plants" and about["sky"][0] < 0.05 and about["plants"][0] < 0.05, about
    assert where[300, 450] == 1 and where[100, 300] == 0 and where[300, 100] == 0
    # what was traced in the photo itself isn't the model's doubt
    line = np.zeros((h, w), np.float32)
    line[300:] = 1
    assert P._doubts(p, out, line)[0][380, 450] == 0
    sh = SM.took(SM.new_shape("walls"), {"mask": "x", "unsure": about["walls"][0], "maybe": "plants", "doubts": "y"})
    a, sure = {"on": True, "shapes": [sh]}, {"on": True, "shapes": [dict(SM.new_shape("sky"), mask="z", unsure=0.1)]}
    assert SM.doubtful(a) == [sh] and "may be plants" in SM.why(a) and not SM.why(sure) and not SM.doubtful(None)
    assert [m[0]["mask"] for m in SM.places([a, sure])[0]] == ["x", "y"] and len(SM.places([a, sure])) == 1
    # another photo's mask starts anew; an edit from before this has nothing to say
    there = SM.for_another_photo({"local": [a]})["local"][0]["shapes"][0]
    assert there == SM.new_shape("walls") and sh["mask"] == "x"
    # an edit file takes along what is said about it, and the phone doesn't take it for something newer
    from unveil import edit_file as EF
    where, walls = SM.keep(where), SM.keep(out["walls"])
    edit = EF.outgoing({"params": dict(C.default_params(), local=[
        {"name": "Walls", "on": True, "soften": 0.2, "grow": 0.1, "color": 50, "color_hue": 20, "shapes": [dict(sh, mask=walls, doubts=where)]}])})
    assert EF._mask_names(edit) == {where, walls} and EF.differs(edit, True) == ([], []), EF.differs(edit, True)
    SM.say_right(a)
    assert not SM.why(a) and not SM.places([a])
    assert SM.why({"shapes": [SM.took(sh, {"mask": "x", "unsure": 0.9})]}), "found again: not looked at yet"
    assert not SM.why({"shapes": [dict(SM.new_shape("walls"), mask="x")]})


@check("Masks: the parts of a photo add up, with wires, clouds and borders found in the photo itself")
def _():
    import ir_parts as P
    import ir_smart as S
    rng = np.random.default_rng(3)
    h, w = 600, 900
    yy, xx = np.mgrid[:h, :w].astype(np.float32)
    ground, tree = yy > 450 + 10 * np.sin(xx / 60), (xx < 260) & (yy > 180 + 12 * np.sin(xx / 9))
    wire = np.abs(yy - 120 - 0.1 * xx) < 1.5
    cloud = np.clip(1.5 - np.hypot(xx - 620, yy - 250) / 110, 0, 1)
    g = 0.3 + 0.5 * cloud + rng.normal(0, 0.004, (h, w))
    g[wire] = 0.06
    g = np.where(tree, 0.55 + 0.35 * cv2.GaussianBlur(rng.normal(0, 3, (h, w)), (0, 0), 2), g)
    g = np.where(ground, 0.15 + rng.normal(0, 0.01, (h, w)), g)
    x = np.repeat(np.clip(g, 0, 1)[..., None], 3, 2).astype(np.float32)
    truth = np.where(ground, 6, np.where(tree, 4, 2)).astype(np.uint8)           # road, tree, sky
    asked = []

    def run(name, page, also=""):
        """A model that is right, but rough, and doesn't know the wire; it sees the part of the photo it is given."""
        pic = page["images"][0, 0]
        asked.append(also)
        nh = 427
        full = cv2.resize(x[..., 0], (640, nh), interpolation=cv2.INTER_AREA)
        whole = np.abs(pic[:nh] - S.balanced(np.repeat(full[..., None], 3, 2))[..., 0]).mean() < 0.05
        crops = [(0, 0, h, w)] if whole else [(y, a, round(h * .58), round(w * .58)) for y in (0, h - round(h * .58)) for a in (0, w - round(w * .58))]
        bal = cv2.cvtColor(S.balanced(x), cv2.COLOR_RGB2GRAY)
        y, a, ch, cw = min(crops, key=lambda c: np.abs(cv2.resize(bal[c[0]:c[0] + c[2], c[1]:c[1] + c[3]], (160, 107), interpolation=cv2.INTER_AREA)
                                                       - cv2.resize(pic[:nh], (160, 107), interpolation=cv2.INTER_AREA)).mean())
        t = cv2.resize(truth[y:y + ch, a:a + cw], (80, 54), interpolation=cv2.INTER_NEAREST)
        o = np.zeros((1, 150, 80, 80), np.float16)
        for k in (2, 4, 6):
            o[0, k, :54] = (t == k) * 8
        o[0, :, 53:], o[0, 2, 53:] = 0, 12          # the real one calls the grey under the photo sky
        m = np.zeros((1, 640, 640), np.int64)
        m[0, :nh] = cv2.resize(t, (640, nh), interpolation=cv2.INTER_NEAREST)
        return [m, o] if also else [m]
    got = P.find_parts(x, run)
    assert P.SCORES in asked and set(got) == {"clearsky", "clouds", "plants", "ground", "walls", "poles", "water", "people", "rest"}, set(got)
    assert np.allclose(sum(got.values()), 1, atol=1e-3) and min(m.min() for m in got.values()) >= -1e-4
    inside = cv2.erode((~ground & ~tree).astype(np.uint8), np.ones((25, 25), np.uint8)) > 0
    assert got["poles"][wire & inside].mean() > 0.6 and got["poles"][~cv2.dilate(wire.astype(np.uint8), np.ones((9, 9))).astype(bool)].mean() < 0.01
    assert got["ground"][-12:].min() > 0.9, "the last rows must not be sky"
    assert got["clouds"][250, 620] > 0.95 and got["clearsky"][300, 420] > 0.9 and got["clearsky"][250, 620] < 0.05
    for part, where in (("ground", ground), ("plants", tree & ~ground)):
        both = (got[part] > 0.5) & where
        assert both.sum() / ((got[part] > 0.5) | where).sum() > 0.93, part
    assert P.cloudiness(0.3 + 0.0003 * yy, np.ones((h, w), np.float32)) is None, "the light of the horizon isn't cloud"


@check("Masks: a look for each mask, blended without the photo's own look between them; old edits keep their steps")
def _():
    import ir_areas as A
    import ir_tone as T
    from unveil import mask_presets as MP
    presets = {p["name"]: {"name": p["name"], "params": p.get("params", {}), "steps": p.get("steps", [])} for p in C.BUILTIN_PRESETS}
    bw = next(v for k, v in presets.items() if k.startswith("Infrared black & white"))
    swap = next(v for k, v in presets.items() if k.startswith("Aerochrome-style (LifePixel)"))
    img = cv2.cvtColor(scene(900, 600, 7), cv2.COLOR_BGR2RGB)
    h, w = img.shape[:2]
    small = C.to_float(img)

    def made(p, steps=(), **kw):
        st = C.build_steps(p, steps)
        return C.render_full(img, st, C.measure(st, small, w, C.mask_context(p, w, h)), **kw)

    def alone(look):
        return made(*C.look_params(look, C.default_params()))
    left = {"name": "l", "on": True, "shapes": [{"type": "gradient", "x1": -60, "y1": 0, "x2": 60, "y2": 0}], "look": bw}
    right = {"name": "r", "on": True, "shapes": [{"type": "gradient", "x1": 60, "y1": 0, "x2": -60, "y2": 0}], "look": swap}
    p = C.default_params()
    p.update(local=[left, right], spots_ref=[w, h], exposure=0.2)
    st = C.build_steps(p)
    assert [s["op"] for s in st] == ["areas"]
    p["exposure"] = 0.0
    out, one, two = made(p), alone(bw), alone(swap)
    assert np.abs(out[:, :350] - one[:, :350]).max() < 2e-3 and np.abs(out[:, 560:] - two[:, 560:]).max() < 2e-3
    k = ((out - two) * (one - two)).sum((0, 2)) / np.maximum(((one - two) ** 2).sum((0, 2)), 1e-6)       # share of the left look
    mix = one * k[None, :, None] + two * (1 - k[None, :, None])
    assert np.abs(out - mix)[:, 380:520].max() < 0.02 and np.all(np.diff(k[395:505]) < 0.005), "one look fades into the other"
    assert np.abs(out - made(p, rows=100)).max() < 1e-4
    full = np.ones((1, 1), np.float32)
    assert np.allclose(A.weights([full, full])[:, 0, 0], [0, 1]) and np.allclose(A.weights([full / 2, full / 2]).sum(0), 1)
    # switched off, or without a look: the steps every edit had before
    for a in (left, right):
        a["on"] = False
    assert C.build_steps(p) == C.build_steps(dict(p, local=[]))
    plain = {"name": "x", "on": True, "shapes": left["shapes"], "exposure": -1.0, "look": None}
    assert C.build_steps(dict(p, local=[plain])) == [{"op": "local", "adjustments": [plain]}]
    # a softer and a moved edge: the same in a crop as on the whole photo
    box = {"type": "ellipse", "x": 0, "y": 0, "rx": 150, "ry": 150, "angle": 0, "feather": 0.0}
    ctx = {"base_wh": (w, h), "ref": (w, h)}
    area = lambda **kw: T.adjustment_mask(dict(shapes=[box], **kw), small, ctx)
    plain, grown, shrunk, soft = area(), area(grow=2), area(grow=-2), area(soften=3)
    assert shrunk.sum() < 0.9 * plain.sum() < 0.9 * 0.95 * grown.sum() and np.abs(soft - soft[::-1]).max() < 0.05
    assert soft.sum() == soft.sum() and abs(soft.sum() / plain.sum() - 1) < 0.05 and np.abs(np.diff(soft, axis=1)).max() < 0.05
    part = T.adjustment_mask(dict(shapes=[box], soften=3), small[200:400, 300:500], dict(ctx, origin=(300, 200)))
    assert np.abs(part - soft[200:400, 300:500]).max() < 1e-3
    # a colour on grey, its light kept
    grey = np.repeat(np.linspace(0.1, 0.9, 200, dtype=np.float32)[None, :, None], 3, 2).repeat(20, 0)
    blue = T.apply_adjust(grey, {"color": 80, "color_hue": 214}, {})
    lum = lambda v: v @ np.float32([0.3, 0.59, 0.11])
    assert np.abs(lum(blue) - lum(grey)).max() < 0.01 and (blue[..., 2] - blue[..., 0])[:, 60:140].min() > 0.15
    # presets
    a = {"shapes": [], "exposure": 2.0, "tint": 9.0}
    first, more = MP.order(["clouds"])
    assert "Stormy clouds" in first and "Brighter" in first and "Golden leaves" in more and len(first + more) == len(MP.PRESETS)
    assert MP.apply(a, "Deep blue sky") and a["tint"] == 0 and a["color"] == 75
    assert all(set(v) <= set(MP.KEYS) and set(k) <= set(__import__("ir_smart").KINDS) for _, k, v in MP.PRESETS)
    try:
        MP.save("Mine", dict(a, look=bw))
        b = {}
        assert MP.apply(b, "Mine", True) and b["look"]["name"] == bw["name"] and b["color"] == 75
        MP.delete("Mine")
        assert not MP.own() and not MP.apply(b, "Mine", True)
    finally:
        MP._file().unlink(missing_ok=True)


@check("Masks: the sky model's scores can be read with ONNX Runtime, and find sky and ground (needs ONNX Runtime)")
def _():
    import ir_parts as P
    from unveil import models as MD, smart_masks as SM
    if not MD.runtime_ready():
        raise _Skip("ONNX Runtime not installed here")
    page = {"images": np.full((1, 3, 640, 640), 0.4, np.float32)}
    one, two = MD.run(SM.S.SKY_MODELS[0], page, also=P.SCORES), MD.run(SM.S.SKY_MODELS[0], page)
    assert len(one) == 2 and len(two) == 1 and one[1].shape == (1, 150, 80, 80) and np.array_equal(one[0], two[0])
    MD.unload()


@check("Develop: all parts at once, a look and a preset for a mask, trying looks, pasting, undo (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    import ir_parts as P
    from unveil import mask_presets as MP, models as MD, smart_masks as SM
    from unveil.app import MainWindow
    real = P.find_parts, MD.Pack.ready, MD.RUNNER

    def parts(x, run, doubts=None):
        h, w = x.shape[:2]
        where = np.zeros((h, w), np.float32)
        where[h // 2:] = 1
        doubts.update(map=where, about={"clearsky": (0.1, "plants"), "clouds": (0.1, "plants"), "ground": (0.8, "walls")})
        out = {k: np.zeros((h, w), np.float32) for k in ("clearsky", "clouds", "plants", "ground", "walls", "poles", "water", "people", "rest")}
        out["clearsky"][:h // 2, :w // 2] = out["clouds"][:h // 2, w // 2:] = out["ground"][h // 2:] = 1
        return out
    P.find_parts, MD.Pack.ready, MD.RUNNER = parts, lambda self: True, None
    fs = [TMP / f"parts_{i}.png" for i in (1, 2)]
    for i, f in enumerate(fs):
        cv2.imwrite(str(f), scene(600, 400, 190 + i))
    w = MainWindow()
    w.resize(1100, 760)
    w.show()
    w.tabs.setCurrentWidget(w.develop)
    dv = w.develop

    def wait(cond, secs=20):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return
            time.sleep(0.01)
        raise AssertionError("timed out")

    def load(f):
        dv.load(str(f))
        wait(lambda: not dv.loading and dv.src is not None and dv.src_info.get("name") == f.name)
    try:
        load(fs[0])
        dv.show_tool("masks")
        dv.parts_btn.click()
        wait(lambda: dv._adjs())
        assert [a["name"] for a in dv._adjs()] == ["Clear sky", "Clouds", "Ground"] and dv.parts_btn.isEnabled()
        assert dv.show_all_chk.isChecked() and len(dv._all_shown()) == 3 and dv._adjs()[0]["soften"] == SM.SOFT_USUAL
        wait(lambda: dv.req is None)
        dv.parts_btn.click()                                # a second time: nothing twice
        wait(lambda: "already" in w.status_text())
        assert len(dv._adjs()) == 3
        # the ground may be wrong: a sign in the list, why, and stripes on that half of the photo
        assert not dv.adj_list.item(2).icon().isNull() and dv.adj_list.item(0).icon().isNull() and dv.doubt_box.isHidden()
        dv.adj_list.setCurrentRow(2)
        assert not dv.doubt_box.isHidden() and "about 80%" in dv.doubt_lbl.text() and "walls" in dv.doubt_lbl.text()
        assert dv.doubts_chk.isChecked()
        flat, ctx = np.full((40, 60, 3), 0.5, np.float32), {"origin": (0, 0), "scale": 0.1, "full_width": 600, "full_height": 400}
        marked = np.abs(dv._stripes_over(flat, dv._doubts_shown(), dict(ctx, **dv._mask_ctx()), (40, 60)) - flat).max(2) > 0.2
        assert marked[22:].mean() > 0.1 and not marked[:18].any()
        dv._commit_edit()
        dv.mask_is_right()
        assert dv.doubt_box.isHidden() and dv.adj_list.item(2).icon().isNull() and len(dv._doubts_shown()) == 2
        dv._commit_edit()
        dv.undo()
        dv.adj_list.setCurrentRow(2)
        assert not dv.doubt_box.isHidden()
        name = next(p["name"] for p in C.BUILTIN_PRESETS if p["name"].startswith("Infrared black & white"))
        dv.mask_look_btn.click()
        assert dv.mask_looks.isVisible() and len(dv.mask_looks.looks) == len(dv.looks.looks)
        dv._mask_look_hovered(name)
        wait(lambda: dv._trying is not None)
        assert dv._trying[1]["local"][2]["look"]["name"] == name and not dv._cur_adj().get("look"), "only tried"
        dv._mask_look_hovered("")
        wait(lambda: dv._trying is None)
        dv._commit_edit()
        n = len(dv._undo)
        dv.mask_looks.picked.emit(name)
        assert dv._cur_adj()["look"]["name"] == name and "&&" in dv.mask_look_btn.text() and not dv.show_all_chk.isChecked()
        assert dv.adj_rows["look_amount"].slider.isEnabled() and dv.preset_box.currentText() != name, "the photo keeps its look"
        dv._commit_edit()
        assert len(dv._undo) == n + 1
        dv.undo()
        assert not dv._adjs()[2].get("look")
        dv.redo()
        assert dv._adjs()[2]["look"]["name"] == name
        wait(lambda: dv.canvas.img is not None)
        dv.adj_list.setCurrentRow(0)
        assert dv.mask_look_btn.text() == "Same as the photo" and not dv.mask_look_del.isEnabled()
        names = [x.text() for x in dv._preset_menu().actions()]
        assert names[0] == "Deep blue sky" and "More presets" in names
        dv.use_mask_preset("Deep blue sky")
        assert dv.adj_rows["color"].value() == 75 and dv._cur_adj()["exposure"] == -0.45
        dv._adj_slider("color", 0.0, False)
        dv._adj_slider("color_hue", 120.0, False)
        assert dv._cur_adj()["color"] == 50, "a colour picked at strength 0 shows"
        dv.use_mask_preset("Deep blue sky")
        dv.copy_settings()
        load(fs[1])
        dv.paste_settings()
        wait(lambda: dv._adjs() and not SM.waiting(dv.params))
        assert [s["shapes"][0]["kind"] for s in dv._adjs()] == ["clearsky", "clouds", "ground"] and dv._adjs()[2]["look"]["name"] == name
        assert SM.doubtful(dv._adjs()[2]) and "Check Ground" in w.status_text(), "said on the other photo too"
        dv.adj_list.setCurrentRow(2)
        dv.clear_mask_look()
        assert not dv._cur_adj()["look"]
    finally:
        P.find_parts, MD.Pack.ready, MD.RUNNER = real
        dv.flush_settings()
        w.server.close()
        w.close()
        w.deleteLater()
        app.processEvents()


@check("Develop: smart mask buttons, picking an object, pasting to another photo, undo (needs Qt)")
def _():
    try:
        from PySide6 import QtCore, QtTest, QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    import ir_smart as S
    from unveil import models as MD, smart_masks as SM
    from unveil.app import MainWindow
    Qt = QtCore.Qt
    real = S.find_sky, S.find_subject, S.look_at, S.find_object, MD.Pack.ready, MD.gives_scores
    MD.gives_scores = lambda: False                        # the sky by itself, as on a phone
    here, asked, hold = [], [], [False]

    def find(share):
        def f(x, *a):
            here.append(threading.current_thread() is threading.main_thread())
            while hold[0]:
                time.sleep(0.005)
            m = np.zeros(x.shape[:2], np.float32)
            m[:int(share * x.shape[0])] = 1
            return m
        return f

    def obj(x, seen, run, box, points, *_):
        asked.append((box, [tuple(p) for p in points]))
        return find(0.2 + 0.1 * len(points))(x)
    import threading
    S.find_sky, S.find_subject, S.look_at, S.find_object = find(0.4), find(0.0), lambda x, run: 1, obj
    MD.Pack.ready = lambda self: True
    fs = [TMP / f"smart_{i}.png" for i in (1, 2)]
    for i, f in enumerate(fs):
        cv2.imwrite(str(f), scene(600, 400, 180 + i))
    w = MainWindow()
    w.resize(1100, 760)
    w.show()
    w.tabs.setCurrentWidget(w.develop)
    dv, c = w.develop, w.develop.canvas

    def wait(cond, secs=20):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return
            time.sleep(0.01)
        raise AssertionError("timed out")

    def load(f):
        dv.load(str(f))
        wait(lambda: not dv.loading and dv.src is not None and dv.src_info.get("name") == f.name)
    try:
        load(fs[0])
        dv.show_tool("masks")
        press = {b.text(): b for b in dv.findChildren(QtWidgets.QPushButton)}
        press["Sky"].click()
        wait(lambda: dv._adjs())
        a = dv._cur_adj()
        assert a["name"] == "Sky 1" and a["shapes"][0]["mask"] and not any(here), "found outside the window's thread"
        assert dv.show_mask_chk.isChecked() and dv.adj_lbl.text().startswith("Sky.")
        dv._adj_slider("exposure", -1.0, False)
        assert not dv.show_mask_chk.isChecked(), "the red goes at the first change"
        dv._commit_edit()
        n = len(dv._undo)
        press["Subject"].click()                           # nothing found: no adjustment, and it says so
        wait(lambda: "stands out" in w.status_text())
        assert len(dv._adjs()) == 1
        # an object: a box, then a click that adds and one that leaves out
        press["Object"].click()
        assert c.tool is dv.object_tool
        wait(lambda: c.img is not None and c.size_img is not None)

        def at(fx, fy):
            q = c.to_screen(*dv._from_base([(fx * 600 - 0.5, fy * 400 - 0.5)])[0])
            return QtCore.QPoint(round(q[0]), round(q[1]))
        QtTest.QTest.mouseClick(c, Qt.RightButton, Qt.NoModifier, at(0.5, 0.5))
        assert not asked and "Pick the object first" in w.status_text()
        QtTest.QTest.mousePress(c, Qt.LeftButton, Qt.NoModifier, at(0.6, 0.7))
        QtTest.QTest.mouseMove(c, at(0.4, 0.4))
        w.grab()
        QtTest.QTest.mouseRelease(c, Qt.LeftButton, Qt.NoModifier, at(0.2, 0.3))
        wait(lambda: len(dv._adjs()) == 2)
        assert np.allclose(asked[-1][0], [0.2, 0.3, 0.6, 0.7], atol=0.01) and dv._cur_adj()["name"] == "Object 2"
        for btn, x in ((Qt.LeftButton, 0.7), (Qt.RightButton, 0.3)):
            was = dv._cur_adj()["shapes"][0]["mask"]
            QtTest.QTest.mouseClick(c, btn, Qt.NoModifier, at(x, 0.5))
            wait(lambda: dv._cur_adj()["shapes"][0]["mask"] != was)
        sh = dv._cur_adj()["shapes"][0]
        assert len(dv._adjs()) == 2 and [p[2] for p in sh["points"]] == [1, 0] and len(sh["box"]) == 4
        w.grab()
        QtTest.QTest.keyClick(dv, Qt.Key_Escape)
        assert c.tool is None
        dv.toggle_mask_tool()                              # "Edit shapes" goes on with the object
        assert c.tool is dv.object_tool and len(dv.object_points_view()) == 2
        dv._commit_edit()
        assert len(dv._undo) > n
        dv.undo()
        assert c.tool is None
        dv.redo()
        assert len(dv._adjs()) == 2
        # pasted on another photo: its own sky, in the same undo step; what is found for a photo left meanwhile is dropped
        dv.copy_settings()
        load(fs[1])
        assert not dv.show_mask_chk.isChecked()
        S.find_sky = find(0.7)
        hold[0] = True
        dv.paste_settings()
        assert [s["kind"] for s in SM.waiting(dv.params)] == ["sky"]
        dv.selected_adj = 0
        dv._show_adj()
        assert "Being found" in dv.adj_lbl.text()
        n = len(dv._undo)
        hold[0] = False
        wait(lambda: not SM.waiting(dv.params))
        dv._commit_edit()
        assert len(dv._undo) == n, "finding it isn't a step of its own"
        mine = dv.params["local"][0]["shapes"][0]["mask"]
        assert mine != a["shapes"][0]["mask"]
        dv.undo()
        assert not dv._adjs()
        dv.redo()
        assert dv.params["local"][0]["shapes"][0]["mask"] == mine
        hold[0] = True
        press["Sky"].click()
        load(fs[0])
        hold[0] = False
        wait(lambda: not dv._smart_busy)
        app.processEvents()
        assert len(dv._adjs()) == 2 and dv.params["local"][0]["shapes"][0]["mask"] == a["shapes"][0]["mask"]
    finally:
        hold[0] = False
        S.find_sky, S.find_subject, S.look_at, S.find_object, MD.Pack.ready, MD.gives_scores = real
        dv.flush_settings()
        w.server.close()
        w.close()
        w.deleteLater()
        app.processEvents()


# ================================================================ 1.20: noise reduction of RAW files
@check("AI noise reduction: tiles without seams, the photo's own colours, highlights, stopping")
def _ai_noise_tiles():
    import threading
    import ir_denoise as D
    big = cv2.resize(scene(400, 300, 3), (1000, 800), interpolation=cv2.INTER_CUBIC)
    img = (cv2.GaussianBlur(big, (0, 0), 2).astype(np.uint16) * 200 + 3000).astype(np.uint16)
    seen, steps = [], []

    def same(x):
        seen.append((x.shape, x.dtype, float(x.min()), float(x.max())))
        return x
    out = D.reduce_noise(img, same, progress=steps.append)
    assert out.shape == img.shape and out.dtype == np.uint16
    assert np.abs(out.astype(int) - img).max() < 40, np.abs(out.astype(int) - img).max()
    assert len(seen) == 4 and steps[-1] == 1 and sorted(steps) == steps
    assert all(s[0] == (1, 3, D.TILE, D.TILE) and s[1] == np.float32 and 0 <= s[2] and s[3] <= 1 for s in seen)
    # a model that shifts the colours: they come back
    tint = np.array([1.15, 1.0, 0.8], np.float32).reshape(1, 3, 1, 1)
    out = D.reduce_noise(img, lambda x: np.clip(x * tint, 0, 1))
    off = np.abs(out.reshape(-1, 3).mean(0) / img.reshape(-1, 3).mean(0) - 1).max()
    assert off < 0.01, off
    # developed darker (RAW): the model sees it at normal brightness, and what is above white is kept
    ramp = np.repeat(np.linspace(0, 65535, 900, dtype=np.uint16)[None, :, None], 300, 0).repeat(3, 2).copy()
    seen.clear()
    out = D.reduce_noise(ramp, same, headroom=4.0)
    assert seen[0][3] == 1.0 and np.abs(out.astype(int) - ramp).max() < 150, np.abs(out.astype(int) - ramp).max()
    tiny = img[:40, :50]
    assert np.abs(D.reduce_noise(tiny, same).astype(int) - tiny).max() < 40
    stop = threading.Event()
    stop.set()
    for bad, want in ((lambda: D.reduce_noise(img, same, stop=stop), D.Stopped),
                      (lambda: D.reduce_noise(img, lambda x: x * np.nan), RuntimeError)):
        try:
            bad()
        except want:
            continue
        raise AssertionError("went on")


class _FakeNoiseModel:
    """The AI noise reduction without its model: smooths the photo, and can be held up."""

    def __enter__(self):
        import threading
        import types
        from unveil import ai_noise as NR
        self.NR, self.runs, self.go, self.there = NR, 0, threading.Event(), True
        self.go.set()
        self.was = NR.PACK, NR.models.run
        NR.PACK = types.SimpleNamespace(works_here=True, ready=lambda: self.there, missing_bytes=lambda: 0)

        def run(name, inputs, outputs=None):
            self.go.wait(20)
            self.runs += 1
            return [cv2.GaussianBlur(inputs["input"][0].transpose(1, 2, 0), (0, 0), 3).transpose(2, 0, 1)[None]]
        NR.models.run = run
        return self

    def __exit__(self, *_):
        self.go.set()
        self.NR.PACK, self.NR.models.run = self.was
        self.NR._kept.clear()
        for f in self.NR.folder().glob("*"):
            f.unlink()


@check("RAW noise reduction: old edits unchanged, High quality, the AI's result is kept, batch and slideshow")
def _noise_methods():
    import ir_hotpixel_fix as H_
    from unveil import batch as BT
    from unveil import edit_copy as EC
    from unveil import ir_thumbs as IT
    assert C.default_params()["nr_method"] == "standard" and C.merge_params({"nr_lum": 5})["nr_method"] == "standard"
    f = TMP / "noise_a.NEF"
    f.write_bytes(b"noise" * 5000)
    real, clean = H_.RawFrame, C.clean_raw_frame
    H_.RawFrame, C.clean_raw_frame = _fake_raw(6), lambda *a: 0
    with _FakeNoiseModel() as m:
        NR = m.NR
        try:
            hr = C.RAW_HEADROOM
            plain = C.load_photo(f, headroom=hr, denoise=False)[0]
            std, hq = C.load_photo(f, headroom=hr)[0], C.load_photo(f, headroom=hr, denoise="hq")[0]
            assert np.array_equal(std, H_.denoise(plain, 1.0, 1.0)) and np.array_equal(hq, H_.denoise_hq(plain, 1.0, 1.0))
            got, info = NR.load(f, headroom=hr)
            assert np.array_equal(got, std) and info["nr"] == "standard"
            got, info = NR.load(f, headroom=hr, method="nind", wait=False)      # not done yet: High quality
            assert np.array_equal(got, hq) and info["nr"] == "hq" and not m.runs
            ai, info = NR.load(f, headroom=hr, method="nind")
            n = m.runs
            assert n and info["nr"] == "nind" and info["headroom"] == hr and not np.array_equal(ai, hq)
            moved = TMP / "noise_b.NEF"
            f.rename(moved)                                                    # renamed: it is still known
            again, info = NR.load(moved, headroom=hr, method="nind", wait=False)
            assert np.array_equal(again, ai) and m.runs == n and info["name"] == moved.name
            f = moved
            grey, info = NR.load(f, headroom=hr, method="nind", mono=True)
            assert m.runs > n and info["mono"] and (grey[..., 0] == grey[..., 2]).all()
            # saving many photos: the same as Develop shows; without the model it says what to do
            s = {"params": {"nr_method": "nind"}, "raw_wb": "Camera"}
            out = BT.developed(f, s)[0]
            n = m.runs
            assert np.array_equal(BT.developed(f, s)[0], out) and m.runs == n
            assert not np.array_equal(BT.developed(f, {"params": {}, "raw_wb": "Camera"})[0], out)
            for x in NR.folder().glob("*"):
                x.unlink()
            m.there = False
            done, failed = BT.develop_many([(f, s, TMP / "noise_out.png")])
            assert not done and "Settings > AI models" in failed[0][1], failed
            recipe, IT.recipe = IT.recipe, lambda *a: (f, s)
            try:
                assert IT.full_picture(f).dtype == np.uint8                    # a slideshow goes on without it
            finally:
                IT.recipe = recipe
            m.there = True
            # a damaged or missing result is made again; a full disk doesn't lose it
            ai = NR.load(f, headroom=hr, method="nind")[0]
            x = next(NR.folder().glob("*.npy"))
            x.write_bytes(b"rubbish")
            assert np.array_equal(NR.load(f, headroom=hr, method="nind")[0], ai)
            for x in NR.folder().glob("*"):
                x.unlink()
            save, NR.np.save = NR.np.save, lambda *a, **k: (_ for _ in ()).throw(OSError(28, "full"))
            try:
                NR.load(f, headroom=hr, method="nind")
            finally:
                NR.np.save = save
            assert not list(NR.folder().glob("*"))
            assert np.array_equal(NR.load(f, headroom=hr, method="nind", wait=False)[0], ai)
            # only the newest fit
            keep, NR.KEEP_MB = NR.KEEP_MB, 0
            try:
                NR.load(f, headroom=hr, method="nind", mono=True)
                NR.load(f, headroom=hr, method="nind", soft=True)
                assert len(list(NR.folder().glob("*.npy"))) == 1
            finally:
                NR.KEEP_MB = keep
        finally:
            H_.RawFrame, C.clean_raw_frame = real, clean
    new, _left = EC.merge({"params": {}}, {"params": {"nr_method": "hq"}}, ["detail"])
    assert new["params"]["nr_method"] == "hq"


@check("RAW noise reduction in Develop: shown while the AI works, finished, stopped, undone, failed, saving")
def _noise_develop():
    from PySide6 import QtWidgets
    from unveil import develop_noise as DN
    from unveil import develop_store as DS
    from unveil import develop_tab as DV
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    class Main(QtWidgets.QWidget):
        def status_text(self):
            return ""
    f, g = TMP / "noise_dev.NEF", TMP / "noise_dev2.NEF"
    f.write_bytes(b"dev1" * 5000)
    g.write_bytes(b"dev2" * 5000)
    calls = []

    def fake(path, mp=None, raw_wb="as-shot", headroom=1.0, denoise=True, soft_gamut=False, mono=False, **k):
        calls.append(denoise)
        return (scene(300, 200).astype(np.uint16) * 60), {"path": str(path), "name": Path(path).name, "kind": "raw",
                                                          "headroom": headroom, "soft_gamut": soft_gamut, "mono": mono}
    load, C.load_photo = C.load_photo, fake
    ensure, ask = DN.ensure, QtWidgets.QMessageBox.question
    dv = None

    def until(what, secs=20):
        t0 = time.time()
        while not what():
            assert time.time() - t0 < secs, (calls, dv.src_info.get("nr"), dv.noise_state.text())
            app.processEvents()
            time.sleep(0.01)

    def pick(name):
        dv.noise_box.setCurrentText(name)
        dv.noise_box.activated.emit(dv.noise_box.currentIndex())
    with _FakeNoiseModel() as m:
        try:
            dv = DV.DevelopTab(Main())
            shown = lambda: None if dv.loading else dv.src_info.get("nr")          # noqa: E731
            dv.show_tool("adjust")                               # (another test may have left it at Crop)
            dv.load(f)
            until(lambda: shown() == "standard")
            assert calls == [True] and dv.noise_box.currentText() == "Standard" and not dv.noise_state.text()
            pick("High quality")
            until(lambda: shown() == "hq")
            assert calls[1:] == ["hq"]
            dv._commit_edit()
            # no download: the choice stays as it was
            m.there = False
            DN.ensure = lambda *a: False
            pick("AI (NIND)")
            assert dv.params["nr_method"] == "hq" and dv.noise_box.currentText() == "High quality"
            DN.ensure = ensure
            m.there = True
            # High quality is shown while the AI works; then its photo, by itself
            m.go.clear()
            pick("AI (NIND)")
            assert shown() == "hq" and dv._noise_job and "High quality" in dv.noise_state.text() and dv._noise_tasks()
            asked = []
            QtWidgets.QMessageBox.question = lambda *a, **k: asked.append(a[2]) or QtWidgets.QMessageBox.No
            assert not dv._noise_settled("Save") and "isn't finished" in asked[0]
            dv.crop_mode = True                                  # not in the middle of cropping
            m.go.set()
            until(lambda: dv._noise_job is None)
            assert shown() == "hq" and "leave Crop" in dv.noise_state.text()
            dv.crop_mode = False
            until(lambda: shown() == "nind")
            assert dv._noise_settled("Save") and not dv.noise_state.text() and not dv._noise_tasks()
            n = m.runs
            dv._commit_edit()
            dv.undo()
            until(lambda: shown() == "hq")
            assert dv.noise_box.currentText() == "High quality"
            dv.redo()
            until(lambda: shown() == "nind")
            assert m.runs == n                                   # kept, so at once
            dv.apply_preset(next(p["name"] for p in C.BUILTIN_PRESETS if p["name"].startswith("Red/blue swap")))
            assert dv.params["nr_method"] == "nind" and not dv.loading
            # another photo starts with Standard, and stops the AI's work on the one being left
            dv.load(g)
            until(lambda: shown() == "standard")
            m.go.clear()
            pick("AI (NIND)")
            until(lambda: shown() == "hq" and dv._noise_job)
            job = dv._noise_job
            dv.load(f)
            assert job["stop"].is_set() and dv._noise_job is None
            m.go.set()
            until(lambda: shown() == "nind")                     # remembered with the photo's edit
            # the AI can't do it: said once, High quality stays
            dv.load(g)
            run, m.NR.models.run = m.NR.models.run, lambda *a, **k: [np.full((1, 3, 768, 768), np.nan, np.float32)]
            until(lambda: dv._noise_failed is not None)
            assert shown() == "hq" and dv._noise_job is None and "didn't work" in dv.noise_state.text()
            m.NR.models.run = run
            pick("AI (NIND)")
            until(lambda: shown() == "nind")
            dv._reset_keys(["nr_method"])
            until(lambda: shown() == "standard")
        finally:
            C.load_photo, DN.ensure, QtWidgets.QMessageBox.question = load, ensure, ask
            if dv is not None:
                dv.close()
            for p in (f, g):
                DS.forget(p)


@check("Optional models: download, checksum, cancel, damaged file")
def _models_download():
    import hashlib
    import threading
    from unveil import models as MD
    d = TMP / "model_source"
    d.mkdir()
    data = np.random.default_rng(1).bytes(700_000)
    (d / "a.onnx").write_bytes(data)
    good = hashlib.sha256(data).hexdigest()
    url = (d / "a.onnx").as_uri()
    old = MD.runtime_ready
    MD.runtime_ready = lambda: True                       # (nothing is installed by a test)
    try:
        f = MD.File("a.onnx", url, good, len(data))
        pack = MD.Pack("test", "Test", (f,), licence="MIT", credit="Somebody")
        assert not pack.ready() and pack.missing_bytes() == len(data)
        stop = threading.Event()
        stop.set()
        try:
            pack.download(stop=stop)
            raise AssertionError("not cancelled")
        except MD.Stopped:
            pass
        seen = []
        pack.download(lambda n, total: seen.append((n, total)))
        assert pack.ready() and pack.missing_bytes() == 0 and seen[-1] == (len(data), len(data))
        assert "MIT" in (MD.folder() / "test-licence.txt").read_text(encoding="utf-8")
        assert not list(MD.folder().glob("*.part"))
        (MD.folder() / "a.onnx").write_bytes(b"x" * len(data))      # damaged later: found out when it is loaded
        rt, MD._runtime = MD._runtime, lambda: None
        try:
            MD.session("a.onnx")
            raise AssertionError("a damaged model was used")
        except AttributeError:
            raise AssertionError("the runtime was reached before the checksum")
        except RuntimeError as e:
            assert "damaged" in str(e)
        finally:
            MD._runtime = rt
        assert not pack.ready()
        MD.runtime_ready = lambda: False                      # OpenCV runs this one
        cv = MD.Pack("test", "Test", (f,), licence="MIT", runtime=False)
        assert cv.missing_bytes() == len(data)
        cv.download()
        assert cv.ready() and MD.checked("a.onnx") == MD.folder() / "a.onnx"
        assert "ONNX" not in (MD.folder() / "test-licence.txt").read_text(encoding="utf-8")
        assert not pack.ready() and pack.missing_bytes() == MD.RUNTIME_BYTES
        cv.remove()
        MD.runtime_ready = lambda: True
        import zipfile
        with zipfile.ZipFile(d / "a.zip", "w", zipfile.ZIP_DEFLATED) as z:      # a model inside a zip
            z.writestr("m/a.onnx", data)
            z.writestr("../evil.txt", "x")
        zb = (d / "a.zip").read_bytes()
        zf = dict(url=(d / "a.zip").as_uri(), size=len(data), download_size=len(zb),
                  download_sha256=hashlib.sha256(zb).hexdigest())
        zp = MD.Pack("test", "Test", (MD.File("z.onnx", sha256=good, inside="m/a.onnx", **zf),))
        assert zp.missing_bytes() == len(zb)
        zp.download(lambda n, total: seen.append((n, total)))
        assert zp.ready() and seen[-1] == (len(zb), len(zb)) and (MD.folder() / "z.onnx").read_bytes() == data
        zp.remove()
        for inside, sha in (("m/none.onnx", good), ("m/a.onnx", "0" * 64)):
            try:
                MD.Pack("test", "Test", (MD.File("z.onnx", sha256=sha, inside=inside, **zf),)).download()
                raise AssertionError("a wrong file was taken out of the zip")
            except RuntimeError:
                pass
        assert not list(MD.folder().glob("z.onnx*")) and not list(TMP.rglob("evil.txt"))
        bad = MD.Pack("test", "Test", (MD.File("b.onnx", url, "0" * 64, len(data)),))
        try:
            bad.download()
            raise AssertionError("a wrong checksum was accepted")
        except RuntimeError as e:
            assert "one piece" in str(e)
        assert not (MD.folder() / "b.onnx").exists()
        pack.download()
        pack.remove()
        assert not (MD.folder() / "a.onnx").exists()
    finally:
        MD.runtime_ready = old
        MD.PACKS.pop("test", None)


def _drawn_face(spots=(), size=520):
    """A made-up face (nobody's): skin with a little grain, eyes and a mouth, dark spots; and its row as find() gives it."""
    rng = np.random.default_rng(3)
    img = np.full((size, size, 3), (205, 160, 140), np.float32) + cv2.GaussianBlur(rng.normal(0, 6, (size, size, 3)), (0, 0), 1.5)
    for x, y, r in [(200, 210, 14), (320, 210, 14), (245, 285, 5), (275, 285, 5)]:
        cv2.circle(img, (x, y), r, (50, 40, 40), -1, cv2.LINE_AA)
    cv2.ellipse(img, (260, 350), (45, 9), 0, 0, 360, (150, 70, 70), -1, cv2.LINE_AA)
    for x, y, r in spots:
        cv2.circle(img, (x, y), r, (130, 85, 75), -1, cv2.LINE_AA)
    img = np.clip(cv2.GaussianBlur(img, (0, 0), 1), 0, 255).astype(np.uint8)
    return img, np.array([110, 90, 300, 340, 200, 210, 320, 210, 260, 280, 215, 350, 305, 350, 0.95], np.float32)


@check("faces: blemishes on the skin, not the eyes, nose or mouth, also in infrared colours and on a leaning head")
def _():
    import ir_faces as FA
    spots = [(165, 290, 5), (345, 300, 6), (255, 140, 5)]
    img, face = _drawn_face(spots)
    clean = _drawn_face()[0]

    def same(got, want):
        return len(got) == len(want) and all(any(abs(x - a) < 3 and abs(y - b) < 3 and c <= r < 3 * c + 4 for x, y, r in got)
                                             for a, b, c in want)
    assert FA.blemishes(clean, face) == []
    assert same(FA.blemishes(img, face), spots), FA.blemishes(img, face)
    for other in (img.astype(np.uint16) * 257, img.astype(np.float32) / 255, img[..., ::-1].copy(),
                  (img * np.array([1.0, 0.3, 0.35])).astype(np.uint8)):          # (red all over, as from an infrared camera)
        assert same(FA.blemishes(other, face), spots), (other.dtype, FA.blemishes(other, face))
    # twice as large: the same spots
    big = face.copy()
    big[:14] *= 2
    got = FA.blemishes(cv2.resize(img, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC), big)
    assert same([(x / 2, y / 2, r / 2) for x, y, r in got], spots), got
    # the head leans: the points turn, the box stays upright
    m = cv2.getRotationMatrix2D((260, 260), 25, 1)
    turn = lambda x, y: tuple(m @ (x, y, 1))
    lean = face.copy()
    lean[4:14] = np.concatenate([turn(*p) for p in face[4:14].reshape(5, 2)])
    cx, cy = turn(260, 260)
    lean[:2] = cx - 150, cy - 170
    got = FA.blemishes(cv2.warpAffine(img, m, (520, 520), borderMode=cv2.BORDER_REPLICATE), lean)
    assert same(got, [(*turn(x, y), r) for x, y, r in spots]), got
    assert len(FA.avoid(face)) == 4
    # too small, and hanging over the edge of the photo
    small = face.copy()
    small[:14] *= 0.25
    assert FA.blemishes(cv2.resize(img, (130, 130), interpolation=cv2.INTER_AREA), small) == []
    FA.blemishes(img[200:, 150:], face - np.array([150, 200, 0, 0] + [150, 200] * 5 + [0], np.float32))
    # a photo without a face
    assert FA.available() and FA.find(np.full((300, 400, 3), 120, np.uint8)) == [] and FA.find(np.zeros((8, 8, 3), np.uint8)) == []


@check("faces: groups of one person each, however many faces")
def _():
    import ir_faces as FA
    rng = np.random.default_rng(5)
    who = rng.normal(size=(12, 128))
    who /= np.linalg.norm(who, axis=1, keepdims=True)
    ids = rng.integers(0, 10, 400)
    ids[:2] = 10, 11                                             # two who are seen once
    v = who[ids] + rng.normal(size=(400, 128)) * 0.06
    v = (v / np.linalg.norm(v, axis=1, keepdims=True)).astype(np.float32)
    was = FA.MOST_AT_ONCE
    try:
        for FA.MOST_AT_ONCE in (was, 250):                       # all at once, and the later ones joining
            g = FA.group(v)
            assert sorted(i for x in g for i in x) == list(range(400)) and len(g) == 12, len(g)
            assert all(len(set(ids[x])) == 1 for x in g) and [len(x) for x in g] == sorted(map(len, g), reverse=True)
    finally:
        FA.MOST_AT_ONCE = was
    assert FA.group([]) == [] and FA.group(v[:1]) == [[0]]
    assert FA.likeness(v[ids == 1], v[ids == 1]) > FA.SAME_GROUP > FA.SAME_PERSON > FA.likeness(v[ids == 1], v[ids == 2])


@check("Develop: Find blemishes heals them as ordinary spots, one step to undo, nothing for another photo (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    import ir_faces as FA
    from unveil import develop_store as DS, edit_history as EH
    from unveil.app import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def wait(ok, what):
        t = time.time()
        while time.time() - t < 30 and not ok():
            app.processEvents()
            time.sleep(0.01)
        app.processEvents()
        assert ok(), what
    spots = [(165, 290, 5), (345, 300, 6), (255, 140, 5)]
    img, face = _drawn_face(spots)
    a, b = TMP / "blem_a.png", TMP / "blem_b.png"
    cv2.imwrite(str(a), img[..., ::-1])
    cv2.imwrite(str(b), scene(300, 200))
    find, faces = FA.find, [face]
    FA.find = lambda rgb: [f * np.array([rgb.shape[1] / 520] * 14 + [1], np.float32) for f in faces]
    w = MainWindow()
    said = []
    try:
        dv = w.develop
        dv.status.connect(said.append)
        dv.find_blemishes()
        assert "Open a photo" in said[-1]
        dv.load(a)
        wait(lambda: dv.base is not None and not dv.loading and not dv.provisional, "the photo didn't open")
        dv.blem_btn.click()
        assert not dv.blem_btn.isEnabled()
        wait(dv.blem_btn.isEnabled, "no answer")
        got = dv.params["spots"]
        assert len(got) == 3 and all(s["kind"] == "heal" for s in got) and "Healed 3 spots on 1 face" in said[-1], (got, said[-1])
        k, (W, H_) = dv._ref_scale()[1], dv._base_wh()
        for s in got:
            x, y = s["x"] * k + W / 2, s["y"] * k + H_ / 2
            assert any(abs(x - p) < 3 and abs(y - q) < 3 for p, q, _r in spots), (x, y)
            # healed from other skin, not from a spot, an eye or the mouth
            sx, sy, r = s["sx"] * k + W / 2, s["sy"] * k + H_ / 2, s["r"] * k
            assert all(np.hypot(sx - p, sy - q) >= r for p, q, _r in spots + FA.avoid(face)), (sx, sy)
        assert EH._spots([], got) == "3 spots removed"
        dv.blem_btn.click()                                      # once more: they are there already
        wait(dv.blem_btn.isEnabled, "no answer")
        assert len(dv.params["spots"]) == 3 and "no more blemishes" in said[-1], said[-1]
        dv.undo_spot()
        assert not dv.params["spots"]
        faces[:] = []
        dv.blem_btn.click()
        wait(dv.blem_btn.isEnabled, "no answer")
        assert "No face found" in said[-1] and not dv.params["spots"]
        faces[:] = [face]
        dv.blem_btn.click()                                      # another photo is opened meanwhile
        dv.load(b)
        wait(lambda: dv.src_info.get("path") == str(b) and dv.base is not None and not dv.loading and not dv.provisional and dv.blem_btn.isEnabled(),
             "the other photo didn't open")
        t = time.time()
        while time.time() - t < 0.5:
            app.processEvents()
        assert not dv.params.get("spots"), "the spots went to the other photo"
        FA.find = lambda rgb: 1 / 0
        dv.blem_btn.click()
        wait(dv.blem_btn.isEnabled, "no answer after an error")
        assert "failed" in said[-1]
    finally:
        FA.find = find
        w._close_confirmed = True
        w.close()
        DS.forget(a)
        DS.forget(b)


def _person(n, seed=0):
    """A made-up description of person n's face, a little different for every seed."""
    v = np.random.default_rng(n).normal(size=128)
    v = v / np.linalg.norm(v) + np.random.default_rng(1000 * n + seed).normal(size=128) * 0.03
    return (v / np.linalg.norm(v)).astype(np.float32)


@check("people: names, suggestions, Not them, Undo, photos read again or renamed, a damaged file")
def _():
    import sqlite3
    from unveil import people as PP
    d = TMP / "people"
    d.mkdir()
    pic = cv2.imencode(".jpg", np.full((8, 8, 3), 90, np.uint8))[1].tobytes()
    f = [d / f"{i}.jpg" for i in range(6)]
    for p in f:
        p.write_bytes(b"x")
    st = PP.PeopleStore(d / "people.db")
    face = lambda n, seed, x=0.1: (x, 0.1, 0.2, 0.3, _person(n, seed), pic)
    assert st.unread(f + [d / "gone.jpg"]) == f
    for i, who in enumerate([(1, 2), (1,), (1,), (2,), (3,), ()]):
        st.put(f[i], st.stamp(f[i]), [face(n, i, 0.1 + 0.5 * j) for j, n in enumerate(who)])
    assert st.unread(f) == [] and st.counts() == (6, 6) and st.picture(1).shape == (8, 8, 3) and st.picture(99) is None
    g = st.groups()
    assert [len(x) for x, _l in g] == [3, 2, 1] and all(like is None for _x, like in g), g
    ones, twos = g[0][0], g[1][0]
    for bad in ("", "  "):
        try:
            st.give_name(ones, bad)
            raise AssertionError("no name was accepted")
        except ValueError:
            pass
    # a name for some; the rest of that person is suggested, never named by itself
    p = st.give_name(ones[:2], " Anna ")
    assert st.people() == [(p, "Anna", ones[:2])] and st.find("anna") == p
    assert dict((tuple(x), like) for x, like in st.groups())[(ones[2],)] == p
    assert st.names_in([f[0]]) == ["Anna"] and st.names_in([f[2]]) == [] and st.names_in([None, f[0], f[1]]) == ["Anna"]
    before, names = st.state([ones[2]]), st.names()
    st.not_them([ones[2]], p)
    assert dict((tuple(x), like) for x, like in st.groups())[(ones[2],)] is None, "suggested again"
    st.put_back(before)
    assert dict((tuple(x), like) for x, like in st.groups())[(ones[2],)] == p
    # one name for two groups puts them together; Undo parts them again
    q = st.give_name(twos, "Bo")
    before, names = st.state(ones[:2]), st.names()
    st.rename_person(p, "BO")
    assert [(i, n, len(x)) for i, n, x in st.people()] == [(q, "Bo", 4)] and st.names_in([f[0]]) == ["Bo"]
    now = st.names()
    st.put_back(before, {i: n for i, n in names.items() if now.get(i) != n})
    assert st.people() == [(p, "Anna", ones[:2]), (q, "Bo", twos)]
    st.rename_person(q, "Bodil")
    st.not_them(twos, q)                                         # nobody left: the name goes too
    assert [n for _i, n, _x in st.people()] == ["Anna"] and st.find("Bodil") is None
    # not a person: gone from the groups, also after the photo is read again
    three = st.groups()[-1][0]
    st.hide(three)
    assert st.counts() == (6, 5) and all(x != three for x, _l in st.groups())
    st.put(f[4], "new", [face(3, 9)])
    assert st.counts() == (6, 5)
    # the photo changed: the face in the same place keeps its name, a new one has none
    st.put(f[0], "new", [face(2, 7, 0.62), face(1, 7, 0.12), face(4, 7, 0.4)])
    assert st.names_in([f[0]]) == ["Anna"] and f[0] in st.unread(f)
    at = {x: n for x, n in st._all("SELECT round(x, 2), people.name FROM faces LEFT JOIN people ON person = people.id WHERE photo = ?",
                                   (PP.key(f[0]),))}
    assert at == {0.62: None, 0.12: "Anna", 0.4: None}, at
    # two photos swap their names, and one takes the name of a photo that is gone
    st.renamed({f[0]: f[4], f[4]: f[0], f[3]: f[5]})
    assert st.names_in([f[4]]) == ["Anna"] and st.names_in([f[0]]) == [] and st.counts()[0] == 5
    ids = next(x for _i, n, x in st.people() if n == "Anna")
    assert set(st.photos_of(ids).values()) == {str(f[4]), str(f[1])}
    st.close()
    st = PP.PeopleStore(d / "people.db")                         # it was all saved
    assert st.names_in([f[4]]) == ["Anna"]
    st.forget_all()
    assert st.counts() == (0, 0) and not st.people() and st.groups() == [] and pic not in (d / "people.db").read_bytes()
    st.close()
    (d / "people.db").write_bytes(b"not a database" * 300)
    st = PP.PeopleStore(d / "people.db")
    assert st.counts() == (0, 0) and list(d.glob("*.bad*"))
    st.close()
    sqlite3.connect(d / "people.db").close()


@check("people: off until agreed, the window from download to search, album, Undo and delete (needs Qt)")
def _():
    try:
        from PySide6 import QtCore, QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    import ir_faces as FA
    from unveil import albums as AL, models as MD, people as PP, rename as RN
    from unveil.app import MainWindow
    from unveil.people_window import DATA, PeopleDialog
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def wait(ok, what):
        t = time.time()
        while time.time() - t < 30 and not ok():
            app.processEvents()
            time.sleep(0.01)
        app.processEvents()
        assert ok(), what
    d = TMP / "people_lib"
    d.mkdir()
    for name, grey in (("a1", 60), ("a2", 62), ("a3", 64), ("b1", 160), ("b2", 162), ("none", 250)):
        cv2.imwrite(str(d / f"{name}.jpg"), np.full((200, 300, 3), grey, np.uint8))
    (d / "broken.jpg").write_bytes(b"\xff\xd8nothing")

    class Pack:                                                  # stands in for the download
        licence, link, here, asked = "Apache 2.0", "https://example.org", False, 0
        ready = lambda self: self.here
        missing_bytes = lambda self: 0 if self.here else 38696353

        def download(self, progress=None, stop=None):
            self.asked += 1
            if self.asked == 1:
                raise RuntimeError("No internet, for the test.")
            progress(5, 10)
            self.here = True

        def remove(self):
            self.here = False

    class Recogniser:                                            # tells the made-up people apart by their grey
        def __init__(self, path):
            pass

        def describe(self, rgb, face):
            return _person(int(rgb.mean() > 100) + 1, int(rgb.mean()))
    were = PP.PACK, FA.Recogniser, FA.find, MD.checked
    pack = PP.PACK = Pack()
    FA.Recogniser, MD.checked = Recogniser, lambda name: name
    FA.find = lambda rgb: [np.array([90, 50, 60, 80] + [100, 70] * 5 + [0.9], np.float32)] if rgb.mean() < 220 else []
    PP._STORE = None
    db = core.data_dir() / "people.db"
    w = MainWindow()
    lib = w.library
    win = []

    def dialog():
        """The window as show_people() opens it, without waiting for it to close."""
        ex, PeopleDialog.exec = PeopleDialog.exec, lambda self: (self.show(), win.append(self))
        dl, PeopleDialog.deleteLater = PeopleDialog.deleteLater, lambda self: None
        try:
            lib.people_btn.click()
        finally:
            PeopleDialog.exec, PeopleDialog.deleteLater = ex, dl
        return win[-1]
    rows = lambda p: [p.list.item(i).text().replace("\n", ", ") for i in range(p.list.count())]
    try:
        w.show()
        w.tabs.setCurrentWidget(lib)
        lib.add_root(d)
        lib.open_folder(d)
        wait(lambda: len(getattr(lib, "entries", [])) == 7, "the folder wasn't read")
        assert not db.exists() and not PP.known(), "something was stored before it was turned on"
        p = dialog()
        assert p.pages.currentIndex() == 0 and "39 MB" in p.on_btn.text() and not pack.asked and not db.exists()
        p.on_btn.click()                                         # the first try fails, and says so
        wait(lambda: not p.downloading, "the download never ended")
        assert "No internet" in p.size_lbl.text() and p.on_btn.isEnabled() and not PP.is_on()
        p.on_btn.click()
        wait(lambda: p.pages.currentIndex() == 1 and p.scan_btn.isEnabled(), "it didn't turn on")
        assert PP.is_on() and "7 photos in people_lib not looked at" in p.scan_lbl.text(), p.scan_lbl.text()
        p.scan_btn.click()
        assert any("Looking for faces" in t for t, _s in lib.busy_tasks())
        wait(lambda: not lib.people.left and p.list.count() == 2, "the faces weren't found")
        assert rows(p) == ["No name yet, 3 faces", "No name yet, 2 faces"], rows(p)
        assert "5 faces in 6 photos" in p.scan_lbl.text() and "1 couldn't be read" in p.scan_lbl.text(), p.scan_lbl.text()
        # a name; the next group is then ready for its own
        assert not p.name_btn.isEnabled()
        p.name.setText("Anna")
        p.name_btn.click()
        wait(lambda: rows(p) == ["Anna, 3 faces", "No name yet, 2 faces"], rows(p))
        assert p.list.currentRow() == 1 and p.name.text() == ""
        e = next(e for e in lib.entries if Path(e["path"]).name == "a1.jpg")
        assert e["people"] == ["Anna"]
        # one face isn't Anna; Undo
        p.list.setCurrentRow(0)
        assert not p.not_btn.isEnabled() and p.not_btn.text() == "Not Anna"
        p.grid.item(0).setSelected(True)
        p.not_btn.click()
        wait(lambda: "Anna, 2 faces" in rows(p), rows(p))
        assert e["people"] == [] and not any(r.startswith("Anna?") for r in rows(p)), rows(p)
        p.undo_btn.click()
        wait(lambda: "Anna, 3 faces" in rows(p), rows(p))
        assert e["people"] == ["Anna"] and p.undo_btn.isEnabled()
        # a face taken off without a "not": suggested, and Yes puts it back
        faces = p.list.item(0).data(DATA)[2]
        with PP.store().lock, PP.store().db:
            PP.store().db.execute("UPDATE faces SET person = NULL WHERE id = ?", (faces[0],))
            PP.store()._changed()
        p.fill()
        wait(lambda: "Anna?, 1 face" in rows(p), rows(p))
        p.list.setCurrentRow(rows(p).index("Anna?, 1 face"))
        assert not p.yes_btn.isHidden() and p.yes_btn.text() == "Yes, Anna"
        p.yes_btn.click()
        wait(lambda: "Anna, 3 faces" in rows(p), rows(p))
        # an album, and the search
        p.list.setCurrentRow(0)
        p.album_btn.click()
        assert "Made the album Anna with 3 photos" in p.note.text() and len(AL.store().photos(AL.store().find("Anna"))) == 3
        p.show_btn.click()
        wait(lambda: lib.count_lbl.text().startswith("3 shown"), lib.count_lbl.text())
        assert lib.search.text() and not p.isVisible()
        # renamed: the name stays with the photo, and a folder read again still has it
        assert lib._run_rename([RN.Row((d / "a1.jpg",), ("z1.jpg",))], False) or True
        wait(lambda: not lib.renaming and any(Path(e["path"]).name == "z1.jpg" for e in lib.entries), "not renamed")
        e = next(e for e in lib.entries if Path(e["path"]).name == "z1.jpg")
        assert e["people"] == ["Anna"]
        # off, but kept: the search forgets the names, turning it on brings them back
        p = dialog()
        wait(lambda: p.list.count() == 2, "the people weren't shown again")
        p.turn_off(False)
        assert p.pages.currentIndex() == 0 and p.on_btn.text() == "Turn on" and not any(e["people"] for e in lib.entries)
        p.on_btn.click()
        wait(lambda: "Anna, 3 faces" in rows(p), rows(p))
        p.turn_off(True)
        assert not pack.here and PP.store().counts() == (0, 0) and not any(e["people"] for e in lib.entries)
        assert "39 MB" in p.on_btn.text() and pack.asked == 2
        p.close()
        assert (d / "z1.jpg").exists() and AL.store().find("Anna"), "a photo or an album was touched"
    finally:
        for p in win:
            p.close()
        lib.search.clear()
        w.close()
        PP.PACK, FA.Recogniser, FA.find, MD.checked = were
        PP.turn(False)
        if PP._STORE:
            PP._STORE.close()
        PP._STORE = None
        db.unlink(missing_ok=True)


@check("Optional models: the download window and the list in Settings")
def _models_window():
    import hashlib
    from PySide6 import QtTest, QtWidgets
    from unveil import model_download as MW, models as MD
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    data = b"model" * 1000
    src = TMP / "window_model.onnx"
    src.write_bytes(data)
    f = MD.File("w.onnx", src.as_uri(), hashlib.sha256(data).hexdigest(), len(data))
    pack = MD.Pack("test_window", "Test model", (f,), licence="MIT", credit="Somebody", runtime=False)
    d = lst = None
    try:
        d = MW.ModelDialog(None, pack)
        d.start()
        for _ in range(100):
            QtTest.QTest.qWait(20)
            if d.result() == QtWidgets.QDialog.Accepted:
                break
        assert d.result() == QtWidgets.QDialog.Accepted and pack.ready() and MW.ensure(None, pack)
        lst = MW.ModelList()
        lbl, btn = lst.rows["test_window"]
        assert lbl.text().startswith("Downloaded") and btn.text() == "Remove"
        pack.remove()
        lst.refresh()
        assert lbl.text().startswith("Not downloaded") and btn.text() == "Download..."
        src.unlink()                                      # the source is gone: said in the window, and can be tried again
        d2 = MW.ModelDialog(None, pack)
        d2.start()
        for _ in range(100):
            QtTest.QTest.qWait(20)
            if d2.go.isEnabled():
                break
        assert d2.go.text() == "Try again" and "couldn't be downloaded" in d2.lbl.text(), d2.lbl.text()
        d2.reject()
    finally:
        MD.PACKS.pop("test_window", None)
        for w in (d, lst):
            if w is not None:
                w.deleteLater()
        app.processEvents()


@check("Stopping a download, or closing a window that is still reading, leaves its deletion to the window's thread")
def _models_stop():
    import threading
    import time
    import weakref
    from PySide6 import QtCore, QtTest, QtWidgets
    from unveil import model_download as MW, models as MD, widgets as WG
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    main, freed, ended = threading.current_thread(), [], []

    class Pack:                                           # a download that takes a moment to notice the Stop
        name = label = "test_stop"

        def missing_bytes(self):
            return 1_000_000

        def about(self):
            return "Nobody"

        def download(self, progress, stop):
            for i in range(1000):
                progress(i, 1000)
                if stop.is_set():
                    time.sleep(0.03)
                    ended.append(1)
                    raise MD.Stopped
                time.sleep(0.002)

    def closed(make, parent):
        """Open the window, close it again soon, and forget it, as Unveil does."""
        d = make(parent)
        for x in (d, d.bridge):
            weakref.finalize(x, lambda: freed.append(threading.current_thread() is main))
        QtCore.QTimer.singleShot(20, d.reject)
        d.exec()

    def download(parent):
        d = MW.ModelDialog(parent, Pack())
        d.start()
        return d

    class Reader(QtWidgets.QDialog):                      # only its bridge is used by the thread
        def __init__(self, parent):
            super().__init__(parent)
            self.bridge = bridge = WG.Bridge()

            def work():
                time.sleep(0.05)
                bridge.message.emit("read", None)
                ended.append(1)
            WG.in_background(work, self, "test-read")

    top = QtWidgets.QWidget()
    try:
        for make in (download, Reader):
            for parent in (top, None) * 4:
                closed(make, parent)
        end = time.time() + 20
        while time.time() < end and (len(ended) < 16 or WG._KEPT):
            QtTest.QTest.qWait(20)
        assert len(ended) == 16 and not WG._KEPT, (len(ended), WG._KEPT)
        top.deleteLater()
        top = None
        app.processEvents()
        assert freed and all(freed), f"{freed.count(False)} of {len(freed)} were deleted by the thread"
        assert not WG._let_go.isActive()
    finally:
        if top is not None:
            top.deleteLater()


@check("Optional models: Download all gets what is missing, ONNX Runtime once, and People stays off")
def _models_all():
    import hashlib
    import threading
    from collections import OrderedDict
    from PySide6 import QtTest, QtWidgets
    from unveil import model_download as MW, models as MD, people as PP
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    was = MD.PACKS, MD.runtime_ready, MD._install_runtime, core.load_state().get("people_on")
    MD.PACKS, installed = OrderedDict(), []
    MD.runtime_ready = lambda: bool(installed)
    MD._install_runtime = lambda stop=None: installed.append(1)
    srcs, lst, d = [], None, None
    try:
        for i, runtime in enumerate((True, False, True)):
            data = bytes([65 + i]) * 300_000 * (i + 1)
            srcs.append(TMP / f"all_{i}.onnx")
            srcs[-1].write_bytes(data)
            MD.Pack(f"all{i}", f"Model {i}", (MD.File(f"all_{i}.onnx", srcs[-1].as_uri(), hashlib.sha256(data).hexdigest(),
                                                      len(data)),), licence=f"L{i}", credit="Somebody", runtime=runtime)
        packs, every = list(MD.PACKS.values()), MD.Missing()
        core.save_state({"people_on": False})
        lst = MW.ModelList()
        assert lst.all_btn.isEnabled() and MW.mb(1_800_000 + MD.RUNTIME_BYTES) in lst.all_btn.text(), lst.all_btn.text()
        packs[0].download()                                # one is here already: only the others are fetched
        assert installed == [1] and every.missing_bytes() == 1_500_000 and "L0" not in every.about() and "L2" in every.about()
        installed.clear()
        seen, stop = [], threading.Event()
        try:                                               # stopped after the second: that one stays
            every.download(lambda n, total: (seen.append((n, total)), n >= 600_000 and stop.set()), stop)
            raise AssertionError("not stopped")
        except MD.Stopped:
            pass
        total = 1_500_000 + MD.RUNTIME_BYTES
        assert {t for _n, t in seen} == {total} and [n for n, _t in seen] == sorted(n for n, _t in seen), seen
        assert installed, "the model that was here gets what runs it"
        assert not every.ready()
        d = MW.ModelDialog(None, every)
        d.start()
        for _ in range(200):
            QtTest.QTest.qWait(20)
            if d.result() == QtWidgets.QDialog.Accepted:
                break
        assert d.result() == QtWidgets.QDialog.Accepted and every.ready() and all(p.ready() for p in packs)
        assert installed == [1], "ONNX Runtime was installed more than once"
        lst.refresh()
        assert not lst.all_btn.isEnabled() and lst.all_btn.text() == "All downloaded"
        assert not PP.is_on() and not core.load_state().get("people_on"), "People was turned on by a download"
        packs[1].remove()
        lst.refresh()
        assert lst.all_btn.isEnabled() and every.packs() == [packs[1]]
    finally:
        for p in list(MD.PACKS.values()):
            p.remove()
        MD.PACKS, MD.runtime_ready, MD._install_runtime = was[:3]
        core.save_state({"people_on": was[3]})
        for w in (lst, d):
            if w is not None:
                w.deleteLater()
        app.processEvents()


@check("Optional models: a Python that ONNX Runtime doesn't have yet: said plainly, the rest still comes, Install_Unveil.bat offers another")
def _models_new_python():
    import hashlib
    import importlib.util
    import types
    from collections import OrderedDict
    from unveil import models as MD
    none = ("ERROR: Could not find a version that satisfies the requirement onnxruntime (from versions: none)\n"
            "ERROR: No matching distribution found for onnxruntime\n")
    offline = "WARNING: Retrying (Retry(total=4)) after connection broken by 'NewConnectionError'\n" + none
    ver = f"Python {sys.version_info[0]}.{sys.version_info[1]} "
    assert ver in MD._why_not(none) and ver not in MD._why_not(offline) and "internet" in MD._why_not(offline)
    assert MD._why_not("ERROR: Something odd\n").endswith("Something odd") and "log" in MD._why_not("")
    # one pack can't be used: the other is downloaded all the same, and nothing is fetched for the first
    was = MD.PACKS, MD.runtime_ready, MD._install_runtime
    MD.PACKS, MD.runtime_ready = OrderedDict(), lambda: False

    def fails(stop=None):
        raise RuntimeError(MD._why_not(none))
    MD._install_runtime = fails
    try:
        for i, runtime in enumerate((True, False)):
            data = bytes([75 + i]) * 1000
            src = TMP / f"newpy_{i}.onnx"
            src.write_bytes(data)
            MD.Pack(f"newpy{i}", "Model", (MD.File(f"newpy_{i}.onnx", src.as_uri(), hashlib.sha256(data).hexdigest(), 1000),),
                    runtime=runtime)
        a, b = MD.PACKS.values()
        try:
            MD.Missing().download()
            raise AssertionError("no error")
        except RuntimeError as e:
            assert ver in str(e), e
        assert b.ready() and not MD.have(a.files[0])
    finally:
        for p in MD.PACKS.values():
            p.remove()
        MD.PACKS, MD.runtime_ready, MD._install_runtime = was
    # the setup program
    spec = importlib.util.spec_from_file_location("install_unveil", HERE.parent / "setup" / "install_unveil.py")
    S = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(S)
    said, ran = [], []

    def pip(cmd, **_k):
        text = {"3.13": "", "offline": offline}.get(next((k for k in ("3.13", "offline") if k in cmd[0]), ""), none)
        return types.SimpleNamespace(returncode=1 if text else 0, stdout="", stderr=text)
    S.subprocess = types.SimpleNamespace(run=pip, TimeoutExpired=S.subprocess.TimeoutExpired)
    S.print, S.say = lambda *a: said.append(" ".join(a)), said.append
    assert S.runs_models("py3.13") and S.runs_models("py3.15") is False and S.runs_models("offline") is None
    from unveil import pythons as PY
    env, exe, home, registered = dict(os.environ), sys.executable, TMP / "newpy", PY._registered
    try:
        os.environ.update(LOCALAPPDATA=str(home), ProgramFiles=str(home / "none"), PATH=str(home / "none"))
        PY._registered = lambda _v: []                     # (nor those this computer really has)
        os.environ.pop("UNVEIL_PYTHON_CHOSEN", None)
        sys.executable = "py3.15"
        S.ask = lambda q, default=True: said.append(q) or True
        S.winget = lambda: None
        assert S.better_python() is None and "python.org" in said[-1], "no winget: it says what to do, and goes on"
        there = home / "Python" / "pythoncore-3.13-64" / "python.exe"

        def winget_run(cmd, **_k):
            ran.append(cmd)
            there.parent.mkdir(parents=True)
            there.write_bytes(b"")
        S.winget, S.run = lambda: "winget", winget_run
        assert S.better_python() == there and "Python.Python.3.13" in ran[0]
        assert S.better_python() == there and len(ran) == 1, "one that is here already is used"
        S.ask = lambda q, default=True: False
        assert S.better_python() is None
        sys.executable = "py3.13"
        S.ask = None                                       # nothing to ask
        assert S.better_python() is None
        sys.executable, os.environ["UNVEIL_PYTHON_CHOSEN"] = "py3.15", "1"
        assert S.better_python() is None, "it would start itself again and again"
    finally:
        sys.executable, PY._registered = exe, registered
        os.environ.clear()
        os.environ.update(env)


@check("Program folder: the scripts come from engine, also when old copies are still next to Unveil.pyw")
def _engine_folder():
    import re
    import subprocess
    for f in PROG.glob("engine/ir_*.py"):
        assert Path(sys.modules[f.stem].__file__).resolve() == f.resolve() if f.stem in sys.modules else True, f.stem
    old = TMP / "updated"                                   # a new version unpacked over an old one
    for name in ("unveil", "engine", "updater"):
        shutil.copytree(PROG / name, old / name, ignore=shutil.ignore_patterns("__pycache__"))
    for f in PROG.glob("engine/ir_*.py"):
        (old / f.name).write_text("raise RuntimeError('an old copy was used')\n")
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import unveil.boot, unveil.core, unveil.cleaner_logic, unveil.batch; "
            "from pathlib import Path; "
            "print({Path(m.__file__).parent.name for n, m in sys.modules.items() if n.startswith('ir_')})")
    r = subprocess.run([sys.executable, "-c", code, str(old)], capture_output=True, text=True, timeout=120, cwd=str(old),
                       creationflags=0x08000000 if os.name == "nt" else 0)
    assert r.stdout.strip() == "{'engine'}", r.stdout + r.stderr
    from unveil import models as MD
    import ir_faces
    import ir_smart
    assert ir_faces._detector() is not None and ir_smart._no_memory().shape == (1, 256, 1, 1), "they find Models"
    assert any((d / "blur").is_dir() for d in F.face_model_dirs()) and MD.SHIPPED.is_dir()
    sh = PROG / "install.sh"
    if sh.is_file():
        assert all((PROG / f).is_file() for f in re.findall(r"[\w/]+\.(?:pyw?|npz|png)", sh.read_text().split("for f in ")[1].split("; do")[0]))


@check("Setup window: its parts fit together, what was ticked is what is installed, failures say what to do")
def _setup_window():
    import importlib.util
    import io
    import re
    import subprocess
    import xml.etree.ElementTree as ET
    from contextlib import redirect_stdout
    folder = PROG / "setup"
    if not (folder / "installer.ps1").is_file():
        raise _Skip("no Windows setup in this folder")
    ps, xaml = (folder / "installer.ps1").read_bytes(), (folder / "window.xaml").read_bytes()
    assert ps.isascii() and xaml.isascii(), "Windows PowerShell reads anything else wrongly"
    ps = ps.decode()
    x = "{http://schemas.microsoft.com/winfx/2006/xaml}Name"
    names = {e.get(x) for e in ET.fromstring(xaml).iter() if e.get(x)}
    listed = set(re.findall(r"'(\w+)'", ps[ps.index("$script:names ="):ps.index("$script:marks =")]))
    used = set(re.findall(r"\$(?:u|script:ui)\.(\w+)", ps))
    assert listed <= names and used <= listed, (listed - names, used - listed)
    bat = (PROG / "Install_Unveil.bat").read_bytes()
    assert bat.count(b"\n") == bat.count(b"\r\n") and b"installer.ps1" in bat
    if os.name == "nt":
        r = subprocess.run(["powershell", "-NoProfile", "-Sta", "-ExecutionPolicy", "Bypass", "-File",
                            str(folder / "installer.ps1"), "-Check"], capture_output=True, text=True, errors="replace",
                           timeout=120, creationflags=0x08000000)
        assert r.returncode == 0, r.stdout + r.stderr
    spec = importlib.util.spec_from_file_location("install_unveil", folder / "install_unveil.py")
    S = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(S)
    out, ran, state = io.StringIO(), [], {"pip": 0, "there": set()}

    def follow(cmd, heard=lambda line: False):
        ran.append([str(c) for c in cmd])
        if "--version" in cmd:
            return 0, "pip 25.0 from somewhere"
        if "winget" in cmd[0] and "GIMP" not in " ".join(cmd):
            state["there"].add("ffmpeg")
        if "-r" in cmd:
            for line in ("Downloading pyside6_addons-6.9-cp39-abi3-win_amd64.whl (160 MB)", "Progress 80000000 of 160000000",
                         "Progress 160000000 of 160000000", "Installing collected packages: numpy"):
                heard(line)
            return state["pip"], "ERROR: [WinError 32] The process cannot access the file" if state["pip"] else ""
        return 0, ""
    S.follow, S.winget, S.found = follow, lambda: "winget", lambda kind: kind if kind in state["there"] else None
    S.check_libraries, S.remember_python = lambda: True, lambda: None
    S.subprocess = None                                     # (nothing else may be started)
    S.shortcuts, S.self_check = lambda: S.tell("shortcuts", "done"), lambda: S.tell("check", "done") or True
    S.ask = None                                            # the window has asked already
    S.HERE = TMP / "setup window"
    S.HERE.mkdir()
    old = S.HERE / "Install.bat"
    old.write_text("@echo off\ntitle Something else\n")
    (S.HERE / "engine").mkdir()
    (S.HERE / "engine" / "ir_color.py").write_text("")
    script, mine = S.HERE / "ir_color.py", S.HERE / "ir_mine.py"
    script.write_text("")
    mine.write_text("")
    assert S.leftovers() == [script], "somebody else's files"
    old.write_text("@echo off\ntitle Unveil setup\n")
    for name, inside in S.OLD_BATS.items():
        assert f"'{name}' = '{inside}'" in ps, "the window looks for the same files"
        now = PROG / ("Install_Unveil.bat" if name == "Install.bat" else f"tools/{name}")
        assert inside in now.read_text(), f"{now.name} has changed"

    def go(*ticked):
        out.seek(0)
        out.truncate()
        ran.clear()
        err = sys.stderr
        try:
            with redirect_stdout(out):
                code = S.main(["--window", *ticked])
        finally:
            sys.stderr = err
        return code, [json.loads(x[2:]) for x in out.getvalue().splitlines() if x.startswith("@@")]
    code, told = go("ffmpeg", "gimp")
    end = {t["step"]: t["state"] for t in told}
    pips = [c for c in ran if "install" in c and "pip" in c]
    assert pips[-1][-1] == "isal" and "--only-binary=:all:" in pips[-1] and "isal" not in (PROG / "requirements.txt").read_text()
    assert code == 0 and end == {"libraries": "done", "ffmpeg": "done", "gimp": "note", "shortcuts": "done", "check": "done"}, end
    assert set(end) | {"python", "darktable"} == set(re.findall(r"(\w+) = \d+", ps[ps.index("$script:share ="):].splitlines()[0]))
    how_far = [t["at"] for t in told if t["step"] == "libraries" and t["at"] is not None]
    assert how_far == sorted(how_far) and how_far[-1] == 0.85, how_far
    assert any("80 of 160 MB" in t["text"] for t in told) and old.exists(), "not ticked, so they stay"
    assert go("ffmpeg", "old")[0] == 0 and not old.exists() and not script.exists() and mine.exists() and not any("winget" in c[0] for c in ran), "ffmpeg is there by now"
    state["pip"] = 1
    code, told = go()
    assert code == 1 and told[-1]["state"] == "fail" and "Close Unveil" in told[-1]["text"], told[-1]
    assert "internet" in S.why_not("WARNING: Retrying (Retry(total=4))\nERROR: No matching distribution found for numpy")
    assert "3.13" in S.why_not("ERROR: No matching distribution found for rawpy") and "room" in S.why_not("[Errno 28] No space left")


# ================================================================ 1.20: the three new parts with each other and the rest
@check("together: one downloader for every AI model; a smart mask, RAW noise, healed spots and HDR in one saved photo")
def _together_ai():
    import ir_smart as S
    from unveil import ai_noise as NR, batch as BT, models as MD, people as PP, smart_masks as SM
    packs = [MD.PACKS[k] for k in ("noise", "masks", "faces")]
    assert packs == [NR.PACK, SM.PACK, PP.PACK]
    names = [f.name for p in packs for f in p.files]
    assert len(names) == len(set(names)) and [p.runtime for p in packs] == [True, True, False], "ONNX Runtime once, not for faces"
    f, g = TMP / "tog_ai.NEF", TMP / "tog_ai2.NEF"
    f.write_bytes(b"together" * 5000)
    g.write_bytes(b"another" * 5000)
    calls = []

    def fake(path, mp=None, raw_wb="as-shot", headroom=1.0, denoise=True, soft_gamut=False, mono=False, **k):
        calls.append(denoise)
        return (scene(300, 200).astype(np.uint16) * 60), {"path": str(path), "name": Path(path).name, "kind": "raw",
                                                          "headroom": headroom, "soft_gamut": soft_gamut, "mono": mono}

    def upper_half(x, *_a):
        m = np.zeros(x.shape[:2], np.float32)
        m[:x.shape[0] // 2] = 1
        return m
    load, C.load_photo = C.load_photo, fake
    sky, S.find_sky = S.find_sky, upper_half
    ready, MD.Pack.ready = MD.Pack.ready, lambda self: True
    scores, MD.gives_scores = MD.gives_scores, lambda: False
    with _FakeNoiseModel() as m:
        try:
            p = C.default_params()
            p.update(nr_method="nind", hdr=True, hdr_boost=60.0,
                     spots=[{"x": 0.0, "y": 60.0, "r": 6.0, "kind": "heal", "sx": 40.0, "sy": 60.0}],
                     local=[{"on": True, "name": "Sky 1", "shapes": [SM.new_shape("sky")], "exposure": -1.5}])
            edit = {"params": p, "steps": []}
            plain, _ = BT.developed(f, {"params": dict(p, local=[], spots=[]), "steps": []})
            got, _ = BT.developed(f, edit)
            assert m.runs == calls.count(False) and calls.count(False) == 1, "the AI's result is kept: once for both"
            assert got[:60].mean() < plain[:60].mean() * 0.8 and np.abs(got[-20:] - plain[-20:]).max() < 0.02
            assert SM.waiting(p), "saving doesn't change the edit that was given"
            out = BT.develop_one(f, edit, TMP / "tog_ai.jpg")
            assert b"hdr-gain-map" in out.read_bytes()
            # on another photo: the same choices, and a mask of its own
            p["local"][0]["shapes"][0].update(mask="gone.png", size=[300, 200])
            other = SM.for_another_photo(p)
            assert other["nr_method"] == "nind" and other["hdr"] and SM.waiting(other)
            BT.developed(g, dict(edit, params=other))
            assert calls.count(False) == 2
        finally:
            C.load_photo, S.find_sky, MD.Pack.ready, MD.gives_scores = load, sky, ready, scores


@check("together: the AI's photo waits for a mask or blemishes being found; Stop printing stops the AI (needs Qt)")
def _together_waits():
    import threading
    try:
        from PySide6 import QtGui, QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    import ir_faces as FA
    from PySide6.QtPrintSupport import QPrinter
    from unveil import develop_store as DS, printing as P, smart_masks as SM
    from unveil.app import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    f = TMP / "tog_wait.NEF"
    f.write_bytes(b"waits" * 5000)
    slow = threading.Event()

    def fake(path, mp=None, raw_wb="as-shot", headroom=1.0, denoise=True, soft_gamut=False, mono=False, **k):
        return (scene(300, 200).astype(np.uint16) * 60), {"path": str(path), "name": Path(path).name, "kind": "raw",
                                                          "headroom": headroom, "soft_gamut": soft_gamut, "mono": mono}

    class Finder:
        def __init__(self, img):
            self.size = img.shape[1], img.shape[0]

        def find(self, *_a):
            slow.wait(20)
            return SM.keep(np.eye(self.size[1], self.size[0], dtype=np.float32)), 0.5

        def doubt(self, _kind):
            return {}

    def until(what, why):
        t0 = time.time()
        while not what():
            assert time.time() - t0 < 25, why
            app.processEvents()
            time.sleep(0.01)
    load, C.load_photo = C.load_photo, fake
    finder, SM.Finder = SM.Finder, Finder
    find, FA.find = FA.find, lambda _img: (slow.wait(20), [])[1]
    w = MainWindow()
    with _FakeNoiseModel() as m:
        try:
            dv = w.develop
            dv.show_tool("adjust")
            dv.load(f)
            until(lambda: not dv.loading and dv.base is not None and dv.src_info.get("nr") == "standard", "not opened")

            def pick(name):
                dv.noise_box.setCurrentText(name)
                dv.noise_box.activated.emit(dv.noise_box.currentIndex())
            m.go.clear()
            pick("AI (NIND)")
            until(lambda: dv._noise_job and not dv.loading, "the AI didn't start")
            dv._smart_submit({"for": "adjust", "kind": "sky"})
            m.go.set()
            until(lambda: dv._noise_waits, "it doesn't wait for the mask")
            assert "in a moment" in dv.noise_state.text() and not dv.loading
            slow.set()
            until(lambda: dv.src_info.get("nr") == "nind" and not dv.loading, "never shown")
            assert [a["name"] for a in dv._adjs()] == ["Sky 1"], "the mask was thrown away"
            # the same for blemishes (the AI's photo is kept, so it is ready at once)
            pick("High quality")
            until(lambda: dv.src_info.get("nr") == "hq" and not dv.loading and not dv.provisional, "not High quality")
            slow.clear()
            said = []
            dv.status.connect(said.append)
            dv.find_blemishes()
            pick("AI (NIND)")
            until(lambda: dv._noise_waits, "it doesn't wait for the blemishes")
            slow.set()
            until(lambda: dv.src_info.get("nr") == "nind" and not dv.loading, "never shown")
            assert any("No face found" in s for s in said), said
            # printing: Stop reaches the AI
            for x in m.NR.folder().glob("*"):
                x.unlink()
            m.NR._kept.clear()
            pr = QPrinter(QPrinter.HighResolution)
            pr.setPageSize(QtGui.QPageSize(QtGui.QPageSize.A4))
            m.go.clear()
            n = m.runs
            clean, begun = m.NR.D.reduce_noise, []
            m.NR.D.reduce_noise = lambda *a, **k: (begun.append(k["stop"]), clean(*a, **k))[1]
            try:
                item = P.Item(str(f), (), {"params": dict(C.default_params(), nr_method="nind"), "steps": []})
                w.printing.start(pr, [item], P.load(), (210, 297), str(TMP / "tog_stop.pdf"))
                until(lambda: begun, "the AI didn't start for printing")
                w.printing._stop()
                m.go.set()
                until(lambda: not w.printing.left, "printing went on")
            finally:
                m.NR.D.reduce_noise = clean
            assert begun == [w.printing.stop] and m.runs <= n + 1
            assert "stopped" in w.status_text() and "Left out" not in w.status_text() and not (TMP / "tog_stop.pdf").exists()
        finally:
            slow.set()
            m.go.set()
            C.load_photo, SM.Finder, FA.find = load, finder, find
            w.server.close()
            w.close()
            DS.forget(f)


# ================================================================ 1.21: the Python at start-up, and the self-test out of sight
@check("start-up: a Python the AI features can't run on: asked once, restarted in another, or remembered; others start as usual")
def _python_at_start():
    import types
    from unveil import pythons as PY
    assert [PY.runs_ai(v) for v in ((3, 10), (3, 11), (3, 13), (3, 14), (3, 15))] == [False, True, True, True, False]
    d = TMP / "pychoice"
    kept = PY.sys, PY.others, PY.look, PY.restart, PY.set_up, PY.importlib, os.environ.pop(PY.RESTARTED, None)
    PY.sys = types.SimpleNamespace(version_info=(3, 15, 3))
    PY.importlib = types.SimpleNamespace(util=types.SimpleNamespace(find_spec=lambda _n: None))
    try:
        assert not PY.runs_ai() and PY.called() == "Python 3.15" and PY.remembered(d) == ""
        PY.remember(d, "stay")
        assert PY.remembered(d) == "stay"
        PY.sys.version_info = (3, 16, 0)
        assert PY.remembered(d) == "", "a newer Python: asked again"
        PY.sys.version_info = (3, 15, 3)
        PY.remember(d, "")
        looks = {"a": None, "b": ((3, 15), True), "c": ((3, 14), False), "d": ((3, 13), True)}
        PY.others, PY.look = lambda: list(looks), looks.get
        assert PY.best() == ("d", (3, 13), True), "one with the libraries counts first"
        looks.pop("d")
        assert PY.best() == ("c", (3, 14), False)
        looks.clear()
        assert PY.best() is None
        try:
            from PySide6 import QtWidgets
            from unveil import python_screen as S
        except ImportError:
            return "PySide6 not installed here: without the screen"
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        ready, bare = ("d", (3, 13), True), ("c", (3, 13), False)
        a, b, c, e = (S.PythonScreen(f, can_set_up=u) for f, u in ((ready, True), (bare, True), (None, True), (None, False)))
        assert a.go_btn.text() == "Restart in Python 3.13" and "isn't installed" in c.what.text() and e.go_btn is None
        assert "Set up" in b.go_btn.text() and "aren't installed" in b.what.text()
        said = " ".join(x.text() for x in a.findChildren(QtWidgets.QLabel))
        assert "optional" in said and "don't have to install or use" in said
        a.every.setChecked(True)
        a.reject()
        assert a.choice == S.STAY and not a.always, "closing the screen isn't an answer for good"
        did, asked = [], []
        PY.restart, PY.set_up = (lambda p, args=(): did.append((p, list(args)))), lambda: did.append("set up")

        def answer(what, always=False):
            def ex(self):
                asked.append(self.found)
                self.every.setChecked(always)
                {"stay": self.stay_btn, "go": self.go_btn}[what].click()
            return ex
        real = S.PythonScreen.exec
        try:
            looks["d"] = ((3, 13), True)
            S.PythonScreen.exec = answer("stay")
            assert S.at_start(d, ["x.NEF"]) and not did and PY.remembered(d) == ""
            S.PythonScreen.exec = answer("go", True)
            assert not S.at_start(d, ["x.NEF"]) and did == [("d", ["x.NEF"])] and PY.remembered(d) == "restart"
            n = len(asked)
            assert not S.at_start(d, []) and len(did) == 2 and len(asked) == n, "asked again"
            os.environ[PY.RESTARTED] = "1"
            assert S.at_start(d, []) and len(did) == 2, "it would start itself again and again"
            os.environ.pop(PY.RESTARTED)

            def fails(*_a):
                raise OSError("no")
            PY.restart, warn = fails, QtWidgets.QMessageBox.warning
            QtWidgets.QMessageBox.warning = lambda *a: asked.append(a[2])
            try:
                assert S.at_start(d, []) and "goes on with Python 3.15" in asked[-1] and PY.remembered(d) == ""
            finally:
                QtWidgets.QMessageBox.warning = warn
            S.PythonScreen.exec = answer("stay", True)
            assert S.at_start(d, []) and PY.remembered(d) == "stay"
        finally:
            S.PythonScreen.exec = real
        for w in (a, b, c, e):
            w.deleteLater()
        app.processEvents()
        PY.sys.version_info = (3, 12, 0)
        assert S.at_start(d, []), "nothing to ask"
    finally:
        PY.sys, PY.others, PY.look, PY.restart, PY.set_up, PY.importlib = kept[:6]
        os.environ.pop(PY.RESTARTED, None)
        if kept[6] is not None:
            os.environ[PY.RESTARTED] = kept[6]


@check("No reports to Microsoft: ONNX Runtime is told so before it loads, on the PC and in the Android app")
def _no_reports():
    import importlib.util
    import re
    import subprocess
    root = Path(__file__).resolve().parents[1]
    # nothing but models._runtime() may load it: that is where the reports are switched off
    loads = re.compile(r"^\s*(?:import|from)\s+onnxruntime|(?:import_module|__import__)\(\s*(?:RUNTIME|[\"']onnxruntime)", re.M)
    files = [root / "Unveil.pyw"] + [f for d in ("unveil", "engine", "setup", "tools", "android") for f in (root / d).rglob("*.py")]
    found = [f"{f.relative_to(root).as_posix()}: {len(loads.findall(f.read_text(encoding='utf-8')))}" for f in files
             if loads.search(f.read_text(encoding="utf-8"))]
    assert found == ["unveil/models.py: 1"], found
    # a stand-in that writes down what it was told, and when. In a program of its own: a library loads once.
    d = Path(tempfile.mkdtemp(dir=TMP))
    (d / "fake" / "onnxruntime").mkdir(parents=True)
    (d / "fake" / "onnxruntime" / "__init__.py").write_text(
        "import os\nTOLD = [os.environ.get(k) for k in ('ORT_DISABLE_TELEMETRY', 'ORT_RUNNING_UNIT_TESTS')]\n"
        "def disable_telemetry_events():\n    TOLD.append('off')\n")
    env = {k: v for k, v in os.environ.items() if k not in ("CI", "GITHUB_ACTIONS", "TF_BUILD")}     # (it is quiet by itself there)
    env.update(HOME=str(d), XDG_CACHE_HOME=str(d / "cache"), ORT_DISABLE_TELEMETRY="0", ORT_RUNNING_UNIT_TESTS="0",
               HTTPS_PROXY="http://127.0.0.1:9", https_proxy="http://127.0.0.1:9")      # (nowhere: should this test ever fail)

    def told(first, code):
        r = subprocess.run([sys.executable, "-c", f"import sys; sys.path[:0] = {[*first, str(root)]!r}\n{code}"],
                           capture_output=True, text=True, timeout=120, env=env)
        assert r.returncode == 0, r.stderr[-1500:]
        return r.stdout.strip()
    said = told([str(d / "fake")], "from unveil import models; print(models._runtime().TOLD)")
    assert said == "['1', '1', 'off']", said
    note = "ONNX Runtime isn't here: only looked at with a stand-in"
    # the real one, where it is: nothing is made ready to be sent (the first would keep a number for this
    # computer and its reports in the cache folder, the second register with Windows)
    if importlib.util.find_spec("onnxruntime") is not None:
        real = str(Path(importlib.util.find_spec("onnxruntime").origin).parents[1])
        said = told([], f"sys.path.append({real!r})\nfrom unveil import models; models._runtime()\n"
                        "import os, subprocess, time\n"
                        "for i in range(10 if os.name == 'nt' else 0):\n"          # (now and then Windows can't list them)
                        "    r = subprocess.run(['logman', 'query', 'providers', '-pid', str(os.getpid())], capture_output=True, text=True)\n"
                        "    if '{' in r.stdout: print(r.stdout); break\n"
                        "    time.sleep(1)")
        assert "3A26B1FF-7484-7484-7484-15261F42614D" not in said.upper(), said
        note = "" if os.name != "nt" or "{" in said else "Windows didn't say what is registered with it"
        assert not list((d / "cache").rglob("*")), list((d / "cache").rglob("*"))
    # the Android app: switched off before anything loads, and the part that starts with the app taken out
    app = root / "android" / "app" / "src" / "main"
    if app.is_dir():
        k = (app / "java/unveil/app/UnveilApp.kt").read_text(encoding="utf-8")
        start = k[k.index("fun attachBaseContext"):]
        assert 0 < start.index('Os.setenv("ORT_DISABLE_TELEMETRY", "1", true)') < start.index("super.attachBaseContext")
        assert "setTelemetry(false)" in k and "setTelemetry(true)" not in k
        m = (app / "AndroidManifest.xml").read_text(encoding="utf-8")
        part = next(x for x in re.findall(r"<provider.*?/>", m, re.S) if "ai.onnxruntime.TelemetryInitializer" in x)
        assert 'tools:node="remove"' in part
    return note


@check("Optional models: where they can't run they are switched off, and say why; what was downloaded for another Python isn't used")
def _ai_switched_off():
    from unveil import ai_noise as NR, models as MD, people as _PP, smart_masks as SM  # noqa: F401  (each brings its model)
    d = MD._runtime_dir()
    here = f"cp{sys.version_info[0]}{sys.version_info[1]}"
    known = sys.modules.pop("onnxruntime", None)
    try:
        for tag, ok in ((here, True), ("cp39", False), ("py3", True)):
            shutil.rmtree(d, ignore_errors=True)
            (d / "onnxruntime").mkdir(parents=True)
            (d / "onnxruntime" / "__init__.py").write_text("")
            (d / "onnxruntime-1.0.dist-info").mkdir()
            (d / "onnxruntime-1.0.dist-info" / "WHEEL").write_text(f"Wheel-Version: 1.0\nTag: {tag}-{tag}-win_amd64\n")
            assert MD.runtime_ready() is ok, tag
    finally:
        shutil.rmtree(d, ignore_errors=True)
        if known is not None:
            sys.modules["onnxruntime"] = known
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    from unveil import model_download as MW
    from unveil.app import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    was, MD.supported = MD.supported, lambda: False
    info, said = QtWidgets.QMessageBox.information, []
    QtWidgets.QMessageBox.information = lambda _p, _t, text: said.append(text)
    w = None
    try:
        assert [p.name for p in MD.Missing().packs()] == ["faces"], "People needs no ONNX Runtime"
        assert not MW.ensure(None, NR.PACK) and "Settings > AI models" in said[0]
        for call in (lambda: NR.PACK.download(), lambda: SM.ready_to_render(
                {"local": [{"on": True, "shapes": [SM.new_shape("sky")]}]}, np.zeros((8, 8, 3), np.uint16))):
            try:
                call()
                raise AssertionError("no error")
            except RuntimeError as e:
                assert "don't work with" in str(e), e
        w = MainWindow()
        dv = w.develop
        assert not any(b.isEnabled() for b in dv.smart_btns) and "don't work with" in dv.smart_btns[0].toolTip()
        items = dv.noise_box.model()
        assert [items.item(i).isEnabled() for i in range(3)] == [True, True, False]
        rows = w.settings_tab.model_list.rows
        assert "Off with" in rows["masks"][0].text() and not rows["masks"][1].isEnabled() and rows["faces"][1].isEnabled()
        assert w.settings_tab.python_btn is not None
    finally:
        MD.supported, QtWidgets.QMessageBox.information = was, info
        if w is not None:
            w.server.close()
            w.close()
            w.deleteLater()
        app.processEvents()


@check("self-test out of sight: progress, a second chance for what failed, a crash, and Stop leaves nothing behind")
def _hidden_run():
    import tempfile as T
    import threading
    from unveil import self_test as ST
    d = TMP / "hidden"
    d.mkdir()
    script = d / "fake.py"
    script.write_text("""import json, sys, time
from pathlib import Path
o = lambda n: sys.argv[sys.argv.index(n) + 1]
only = json.loads(Path(o("--only")).read_text()) if "--only" in sys.argv else None
(Path(o("--work")) / "left.txt").write_text("x")
what = o("--what")
res = []
for i, n in enumerate(["good", "busy", "bad"]):
    if only and n not in only: continue
    print(f"[{len(res) + 1}] {n}", flush=True)
    if what == "crash": sys.exit(3)
    if what == "hang": time.sleep(60)
    res.append(("PASS" if n == "good" or only and n == "busy" else "FAIL", n, "why"))
Path(o("--out")).with_suffix(".json").write_text(json.dumps(res))
""", encoding="utf-8")
    tmp, T.tempdir = T.tempdir, str(d)                     # the runs' folders come here
    try:
        def run(what):
            got, steps, ev = [], [], threading.Event()
            r = ST.Run(lambda k, n: steps.append(k), lambda rep: (got.append(rep), ev.set()), script, ["--what", what]).start()
            return r, got, steps, ev
        _r, got, steps, ev = run("mixed")
        assert ev.wait(60), "never finished"
        rep = got[0]
        assert rep.names("FAIL") == ["bad"] and sorted(rep.names("PASS")) == ["busy", "good"] and rep.again == ["busy"], rep.results
        assert not rep.ok and rep.line() == "1 of 3 checks failed." and "passed the second" in rep.text() and steps[:3] == [0, 1, 2]
        _r, got, _s, ev = run("crash")
        assert ev.wait(60) and "code 3" in got[0].problem and not got[0].ok
        r, got, steps, ev = run("hang")
        t0 = time.time()
        while not steps and time.time() - t0 < 30:
            time.sleep(0.05)
        r.stop()
        assert not r.thread.is_alive() and not got and time.time() - t0 < 40
        assert not list(d.glob(ST.WORK + "*")), "a temporary folder was left behind"
    finally:
        T.tempdir = tmp
    # once for each version and Python, and not for ever if it is always cut short
    env = os.environ.pop("UNVEIL_SELF_TEST")
    try:
        now = ST.this_one("9.9")
        assert ST.due(None, "9.9") and ST.due({"for": ST.this_one("9.8"), "line": "x"}, "9.9")
        assert not ST.due({"for": now, "line": "All 3 checks passed.", "tries": 1}, "9.9")
        assert ST.due({"for": now, "tries": 2}, "9.9") and not ST.due({"for": now, "tries": 3}, "9.9")
    finally:
        os.environ["UNVEIL_SELF_TEST"] = env
    assert not ST.due(None, "9.9"), "a window that is being tested would test itself"


@check("self-test in the window: starts by itself once, its pop-up can be hidden or closed, and it says when it's done (needs Qt)")
def _hidden_run_window():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    from unveil import self_test as ST
    from unveil.app import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    runs = []

    class Fake:
        def __init__(self, progress, done, **k):
            self.progress, self.done, self.extra, self.stopped = progress, done, k, False
            runs.append(self)

        def start(self):
            return self

        def stop(self):
            self.stopped = True
    was, ST.Run = ST.Run, Fake
    before = {k: core.load_state().get(k) for k in ("self_test", "photo_test")}
    core.save_state({"self_test": None, "photo_test": None})
    env = os.environ.pop("UNVEIL_SELF_TEST")
    w = MainWindow()
    try:
        w.show()
        p = w.settings_tab.self_test
        assert "high ISO" in p.which.text() and "with its JPEG" in p.which.text()
        p.first_time()
        assert len(runs) == 1 and p.btn.text() == "Stop" and not p.photos_btn.isEnabled() and not w.busy_tasks()
        runs[0].progress(5, 20)
        app.processEvents()
        n = w.test_notice
        assert "5 of 20" in p.lbls["self"].text() and n.bar.value() == 5 and n.bar.maximum() == 20
        assert n.box.isVisible() and not n.chip.isVisible() and not n.box.isAncestorOf(app.focusWidget() or w)
        n.hide_btn.click()                                 # hidden: next to the Settings tab, and it goes on there
        runs[0].progress(10, 20)
        app.processEvents()
        tb = w.tabs.tabBar()
        end = tb.mapTo(w.tabs, tb.tabRect(tb.count() - 1).topRight())
        assert not n.box.isVisible() and n.chip.isVisible() and "50%" in n.chip.text() and 0 < n.chip.x() - end.x() < 30
        n.chip.click()
        assert n.box.isVisible() and not n.chip.isVisible()
        said, w.notifier.finished = [], lambda title, text, secs, warn=False: said.append((title, warn))
        runs[0].done(ST.Report([("PASS", "a", ""), ("FAIL", "b", "why\nmore")]))
        app.processEvents()
        assert n.box.isVisible() and "1 of 2 checks failed" in n.text.text() and not n.bar.isVisible() and not n.chip.isVisible()
        assert said == [("The self-test found a problem", True)] and p.reports["self"].isVisibleTo(p)
        n.report_btn.click()
        assert "why" in p.report.findChild(QtWidgets.QPlainTextEdit).toPlainText() and not n.box.isVisible() and not n.chip.isVisible()
        p.report.close()
        p.first_time()
        assert len(runs) == 1, "it ran twice for the same version"
        p.btn.click()
        assert not n.box.isVisible(), "started in Settings, which shows how far it is"
        n.open()
        n.close_btn.click()                                # closed: quiet until it's done, then next to the Settings tab
        runs[1].progress(1, 2)
        app.processEvents()
        assert not n.box.isVisible() and not n.chip.isVisible()
        runs[1].done(ST.Report([("PASS", "a", "")]))
        app.processEvents()
        assert n.chip.isVisible() and "finished" in n.chip.text() and not n.box.isVisible() and said[-1] == ("Self-test finished", False)
        n.chip.click()
        assert n.box.isVisible() and "All 1 checks passed." in n.text.text()
        n.close_btn.click()
        assert not n.box.isVisible() and not n.chip.isVisible()
        assert p.lbls["self"].text().startswith("All 1 checks passed.")
        p.start("photos", str(TMP))
        assert str(TMP) in runs[2].extra["args"] and w.busy_tasks(), "closing asks first while your photos are being tested"
        p.stop()
        runs[2].done(ST.Report(problem="late"))
        app.processEvents()
        assert "late" not in p.lbls["photos"].text()
        p.start("self")
    finally:
        os.environ["UNVEIL_SELF_TEST"] = env
        ST.Run = was
        w.server.close()
        w.close()
        w.deleteLater()
        core.save_state(before)
        app.processEvents()
    assert runs[3].stopped, "it would go on after Unveil closed"


@check("self-test on your own photos: works on copies, and says what it skipped (needs Qt)")
def _own_photos():
    import threading
    try:
        import PySide6  # noqa: F401
    except ImportError:
        raise _Skip("PySide6 not installed here")
    from unveil import self_test as ST
    d, pics = TMP / "own photos", TMP / "own pictures"
    d.mkdir()
    for i in range(2):
        cv2.imwrite(str(d / f"P{i}.jpg"), scene(500, 340, i))
    before = {p.name: p.read_bytes() for p in d.iterdir()}

    def go():
        got, ev = [], threading.Event()
        ST.Run(lambda k, n: None, lambda r: (got.append(r), ev.set()), ST.PHOTO_SCRIPT,
               ["--photos", str(d), "--pictures", str(pics), "--no-programs"], retry=False).start()
        assert ev.wait(400), "never finished"
        return got[0]
    r = go()
    assert r.ok, r.text()
    assert {p.name: p.read_bytes() for p in d.iterdir()} == before, "the photos were touched"
    assert (pics / "print.pdf").is_file() and any("RAW noise" in n for n in r.names("SKIP")), r.text()
    # a folder with other things in it is never emptied
    note = next(pics.glob("About*"))
    note.unlink()
    r = go()
    assert "other files" in r.text() and (pics / "print.pdf").is_file(), r.text()
    return f"{len(r.results)} checks"


# ================================================================ 1.23: skins
@check("Skins: neutral greys, text that can be read in each of them, and unknown saved ones")
def _():
    from unveil import core, library as LB, review_util as RU, skins as SK
    names = set(SK.UNVEIL)
    worst = 99
    for key, (_name, _about, c) in SK.SKINS.items():
        assert set(c) == names, f"{key}: a colour is missing"
        assert all(len(v) == 7 for v in c.values())
        if key != SK.DEFAULT:
            for n in ("bg", "panel", "strip", "field", "border", "hover", "pressed", "photo", "dark"):
                assert c[n][1:3] == c[n][3:5] == c[n][5:7], f"{key}: {n} isn't a neutral grey"
        for behind in SK.BEHIND:
            full = SK.colours(key, behind)
            pairs = [("photo_text", "photo", 4.5)]
            if not behind:
                pairs += [(t, b, 4.5) for t in ("fg", "soft") for b in ("bg", "panel", "strip", "field", "hover")]
                pairs += [("fg", "pressed", 4.5), ("gold", "pressed", 4.5), ("gold", "panel", 4.5), ("on_accent", "accent", 4.5)]
                pairs += [("muted", b, 4.0) for b in ("bg", "panel", "strip", "field")]
                pairs += [(t, "panel", 3.0) for t in ("ok", "warn", "bad", "accent")] + [("accent", "bg", 3.0)]
                pairs += [(t, "field", 3.0) for t in ("ok", "warn")]
                pairs += [("faint", b, 2.0) for b in ("panel", "strip", "bg")] + [("dark_fg", "dark", 7), ("mark", "dark", 4.5)]
            for t, b, least in pairs:
                got = SK.contrast(full[t], full[b])
                worst = min(worst, got) if least >= 4 else worst
                assert got >= least, f"{key} {behind}: {t} on {b} is hard to read ({got:.1f})"
        for col in [*LB.LABEL_COLORS.values(), *RU.STATUS_COLOR.values()]:
            assert SK.contrast(SK.readable(col, c["bg"]), c["bg"]) >= 3
    assert all(SK.readable(col, SK.UNVEIL["bg"]) == col for col in LB.LABEL_COLORS.values())      # as they always were
    old = dict(core.load_state())
    try:
        SK.choose("middle", "white")
        assert SK.chosen() == ("middle", "white") and SK.colours(*SK.chosen())["photo"] == "#ffffff"
        SK.choose(behind="")
        assert SK.chosen() == ("middle", "") and SK.colours(*SK.chosen())["photo"] == "#777777"
        for bad in ("gone", 7, None, ["black"]):
            core.save_state({"skin": bad, "behind_photo": bad})
            assert SK.chosen() == (SK.DEFAULT, "")
    finally:
        core.save_state({"skin": old.get("skin"), "behind_photo": old.get("behind_photo")})
    return f"{len(SK.SKINS)} skins, weakest text {worst:.1f} : 1"


@check("Skins: no widget keeps the colours of the skin it was made in (source)")
def _():
    import re
    n = 0
    for f in sorted((HERE.parent / "unveil").glob("*.py")):
        text = f.read_text(encoding="utf-8")
        n += text.count("set_style(")
        for m in re.finditer(r"\.setStyleSheet\(", text):
            call = text[m.end():m.end() + 300].split("\n\n")[0]
            if f.name == "boot.py" or "SK.fill(" in call[:60] or call.startswith('f"""'):
                continue
            assert "COLORS[" not in call.split(")\n")[0], f"{f.name}: use widgets.set_style, which follows the skin"
    assert n > 10
    return f"{n} styles"


@check("Skins: the list at the top changes the open window at once, is remembered, and leaves the photo alone (needs Qt)")
def _():
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtGui, QtWidgets
    except ImportError:
        raise _Skip("PySide6 is not installed in this Python")
    from unveil import core, skins as SK, widgets as W
    from unveil.app import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    sheet = app.styleSheet()
    core.save_state({"skin": None, "behind_photo": None})
    W.apply_theme(app)
    w = MainWindow()

    def look(widget, x, y):
        app.processEvents()
        return widget.grab().toImage().pixelColor(x, y).name()
    try:
        w.resize(1100, 760)
        w.show()
        w.tabs.setCurrentWidget(w.develop)
        dv, b = w.develop, w.skin_btn
        assert b.isVisible() and b.mapTo(w, b.rect().bottomRight()).x() < w.width()
        img = QtGui.QImage(60, 40, QtGui.QImage.Format_RGB888)
        img.fill(QtGui.QColor("#123456"))
        cv = dv.canvas
        cv.img, cv.message, cv.img_pos = img, "", W.QtCore.QPoint(100, 100)
        assert look(cv, 5, 5) == SK.UNVEIL["bg"]

        def shots():
            """The colours each widget draws with: Qt keeps them, so one that is left out keeps the old ones."""
            for tab in (w.settings_tab, w.clean, w.combine, w.library, w.develop):
                w.tabs.setCurrentWidget(tab)
                app.processEvents()
            P = QtGui.QPalette
            roles = (P.WindowText, P.ButtonText, P.Text, P.Window, P.Base, P.Button)
            return {x: [x.palette().color(g, r).name() for g in (P.Active, P.Disabled) for r in roles]
                    for tab in (w.settings_tab, w.clean, w.combine, w.library, w.develop)
                    for x in tab.findChildren(QtWidgets.QWidget)}
        whole = {}                                       # each skin put on in one go
        for k in ("white", "unveil"):
            SK.choose(k)
            W.apply_theme(app)
            for x in app.allWidgets():
                W._dress(x)
            W.photo_hub().skinChanged.emit()
            whole[k] = shots()
        w.tabs.setCurrentWidget(dv)
        arrow = lambda: dv.undo_btn.icon().pixmap(20, 20, QtGui.QIcon.Disabled).toImage()
        before, ph = arrow(), w.library.thumbs.placeholder()
        fg = w.library.label_btns["yellow"].styleSheet()
        took = time.time()
        b.skins["white"].trigger()
        took = time.time() - took
        assert look(cv, 5, 5) == SK.SKINS["white"][2]["photo"] and look(cv, 110, 110) == "#123456"
        assert W.COLORS["panel"] == "#f0f0f0" and look(w.tabs, 700, 3) == "#f0f0f0"
        assert app.palette().window().color().name() == SK.SKINS["white"][2]["bg"]
        assert arrow() != before and w.library.thumbs.placeholder() is not ph
        assert w.library.label_btns["yellow"].styleSheet() != fg, "yellow can't be read on white"
        assert SK.SKINS["white"][2]["gold"] in w.pending_close_btn.styleSheet()
        assert b.skins["white"].font().bold() and not b.skins["unveil"].font().bold()
        b.behind["middle"].trigger()
        assert look(cv, 5, 5) == "#777777" and W.COLORS["panel"] == "#f0f0f0" and SK.chosen() == ("white", "middle")
        b.behind[""].trigger()
        for k in SK.SKINS:
            b.skins[k].trigger()
            for tab in (w.library, w.develop, w.settings_tab):
                w.tabs.setCurrentWidget(tab)
                app.processEvents()
                r = W.QtCore.QRect(b.mapTo(w.tabs, W.QtCore.QPoint(0, 0)), b.size())
                assert r.top() >= 0 and r.bottom() <= w.tabs.tabBar().height(), f"{r}: Skin is cut off"
        w.tabs.setCurrentWidget(w.develop)
        n = w.test_notice                                # the self-test's pop-up and its note beside the tabs
        for start, ok in (("white", True), ("middle", False)):
            n.begin(True)
            n.hide()
            n.end(ok, "Some checks were done.")
            b.skins[start].trigger()
            assert SK.SKINS[start][2]["ok" if ok else "warn"] in n.chip.styleSheet() and SK.SKINS[start][2]["panel"] in n.box.styleSheet()
            app.processEvents()
            assert n.chip.isVisible() and n.chip.geometry().right() < w.top_right.x(), "the self-test's note is under the buttons"
            n.stop()
        b.skins[k].trigger()
        core.flush_state()
        assert json.loads(core.state_path().read_text(encoding="utf-8"))["skin"] == k
        # what is hidden gets its colours a moment later, or when it is shown: just as if done all at once
        change = W.skin_change()
        w.tabs.setCurrentWidget(w.library)
        for one, two in (("charcoal", "white"), ("light", "unveil")):
            for wait in (True, False):
                b.skins[one].trigger()
                assert change.left, "everything was done at once"
                b.skins[two].trigger()                   # (while the first is still being finished)
                if wait:
                    change.finish()
                    assert not change.left
                quick = shots()
                change.finish()
                assert all(x.testAttribute(change.MARK) for x in w.develop.findChildren(QtWidgets.QLabel))
                new = set(SK.colours(two).values())
                wrong = [x for x, cols in quick.items() if not new.union(whole[two].get(x, ())).issuperset(cols)]
                assert not wrong, f"{two}: {len(wrong)} widgets keep colours of the skin before, such as {wrong[0]}"
                w.tabs.setCurrentWidget(w.library)
        b.skins["unveil"].trigger()
        assert arrow() == before and w.library.label_btns["yellow"].styleSheet() == fg
        assert {n: W.COLORS[n] for n in SK.UNVEIL} == SK.UNVEIL
    finally:
        core.save_state({"skin": None, "behind_photo": None})
        W.apply_theme(app)
        w.develop.flush_settings()
        w.server.close()
        w.close()
        w.deleteLater()
        app.setStyleSheet(sheet)
        app.processEvents()
    return f"changing took {took:.2f} s"


@check("Open work after a crash: what is kept, two crashes in a row, the last change to an edit, damaged files")
def _open_work_file():
    from unveil import develop_store as DS, open_work as OW
    now, before = OW._now_path(), OW._before_path()
    photo = TMP / "openwork" / "IR_0001.tif"
    photo.parent.mkdir(exist_ok=True)
    photo.write_bytes(b"x")

    def wait(cond):
        t = time.time()
        while time.time() - t < 10 and not cond():
            time.sleep(0.01)
        return cond()
    edit = {"params": dict(C.default_params(), exposure=0.5), "look": "", "steps": []}
    try:
        assert OW.left_over() is None, "nothing was open"
        k = OW.Keeper()
        k.keep({"Clean": {"files": [str(photo), str(photo) + "-gone"]}}, ["Printing 3 more photos"])
        assert wait(now.exists)
        k.end()
        assert not now.exists() and OW.left_over() is None, "closed as it should be"
        k.keep({"Clean": {"files": ["x"]}})
        time.sleep(0.05)
        assert not now.exists(), "written after the end"
        # a crash, and another one before the user has decided
        OW.write({"tabs": {"Clean": {"files": [str(photo), str(photo) + "-gone"], "running": {"mode": "fix", "done": 5, "total": 14}},
                           "Develop": {"path": "old.tif"}, "Somewhere": {"a": 1}}, "running": ["Printing 3 more photos"]})
        work = OW.left_over()
        assert set(work["tabs"]) == {"Clean", "Develop"} and before.exists() and not now.exists()
        assert OW.left_over()["running"] == ["Printing 3 more photos"], "asked again after a start that ended well"
        OW.write({"tabs": {"Develop": {"path": str(photo), "loading": True}}, "running": []})
        work = OW.left_over()
        assert set(work["tabs"]) == {"Clean", "Develop"} and work["tabs"]["Develop"]["path"] == str(photo)
        said = {tab: (text, tick) for tab, text, tick in OW.rows(OW.look(work))}
        assert said["Develop"][1] is False and "just opening" in said["Develop"][0], "opening it may be what went wrong"
        assert said["Clean"] == ("1 file picked, 1 file can't be found now, cleaning had got to 5 of 14", True), said
        gone = OW.look({"tabs": {"Develop": {"path": "nowhere.tif"}}, "running": []})
        assert OW.rows(gone)[0][2] is None
        OW.forget()
        assert OW.left_over() is None
        # the last change to an edit: only if the photo's own settings are older
        for at, saved, want in ((0, None, 0.5), (60, 0.1, 0.5), (-60, 0.1, 0.1)):
            DS.forget(photo)
            if saved is not None:
                DS.put(photo, dict(edit, params=dict(edit["params"], exposure=saved)))
            OW.write({"tabs": {"Develop": {"path": str(photo), "edit": edit, "edit_of": str(photo),
                                           "edit_at": time.time() + at}}, "running": []})
            OW.left_over()
            assert DS.get(photo)["params"]["exposure"] == want, (at, saved)
            assert bool(DS.get(photo).get("recovered")) == (want == 0.5)
        OW.forget()
        # files a power cut or another version left behind
        for text in ("\0" * 300, "[1]", '{"tabs": 3, "running": 5, "when": "x"}', '{"tabs": {"Clean": 4}}'):
            now.write_text(text)
            assert OW.left_over() is None, text[:20]
        OW.write({"tabs": {"Develop": {"path": 5, "edit": 1}, "Clean": {"files": 7}, "Review": {"at": 3}}, "running": []})
        assert OW.left_over()["tabs"]
        OW.rows(OW.left_over())
        long = OW._short("C:\\Users\\Nobody\\" + "Infrared" * 20 + "\\Trip")
        assert len(long) == 58 and long.startswith("C:") and long.endswith("Trip"), "it would be cut off in the window"
        t = time.mktime((2026, 12, 26, 14, 5, 0, 0, 0, -1))
        assert OW.when({"when": t}, t + 60) == "today at 14:05" and OW.when({"when": t}, t + 86400) == "yesterday at 14:05"
        assert OW.when({"when": t}, t + 5 * 86400) == "on 26 December at 14:05" and OW.when({"when": 0}) == ""
    finally:
        DS.forget(photo)
        for f in (now, before, now.with_name(now.name + ".bad")):
            f.unlink(missing_ok=True)


_CRASH = r'''
import os, sys, time
from pathlib import Path
prog, data, photos = sys.argv[1], Path(sys.argv[2]), sys.argv[3:]
sys.path[:0] = [prog, prog + "/engine"]
import ir_hotpixel_fix as H
H.app_data_dir = lambda: data
from unveil import core
core.data_dir = lambda: data
from PySide6 import QtWidgets
app = QtWidgets.QApplication([])
from unveil.app import MainWindow
w = MainWindow()
w.server.close()
w.show()
def wait(cond, what, secs=40):
    t = time.time()
    while not cond():
        app.processEvents()
        time.sleep(0.01)
        if time.time() - t > secs:
            sys.exit("took too long: " + what)
wait(lambda: w.review.recs is not None, "review")
w.open_work.start()
w.clean.add_paths(photos)
w.combine.stack_list.addItems(photos)
w.combine.edits["ir"].setText(photos[0])
w.library.open_folder(Path(photos[0]).parent)
wait(lambda: w.library.grid.count() == 3, "library")
w.library._select_rows([0, 2])
w.library.search.setText("IR")
dv = w.develop
dv.load(photos[1])
wait(lambda: not dv.loading and dv.src is not None, "photo")
dv.sliders["exposure"].set_value(0.7, quiet=False)
dv.flush_settings()
dv.autosave_timer.setInterval(10 ** 6)                 # the crash comes before the next change is saved
dv.sliders["contrast"].set_value(33, quiet=False)
w.open_work.look()
wait(lambda: '"edit"' in (data / "open_work.json").read_text() if (data / "open_work.json").exists() else False, "file")
print("crash", flush=True)
os._exit(9)
'''


@check("Open work after a crash: a killed Unveil's tabs are offered and restored, closing leaves nothing (needs Qt)")
def _open_work_crash():
    import subprocess
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 is not installed in this Python")
    from unveil import develop_store as DS, open_work as OW
    from unveil.app import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def wait(cond, secs=40):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return False
    d = TMP / "crashed"
    d.mkdir(exist_ok=True)
    photos = [d / f"IR_{i}.png" for i in range(3)]
    for i, f in enumerate(photos):
        cv2.imwrite(str(f), cv2.cvtColor(scene(600, 400, 40 + i), cv2.COLOR_RGB2BGR))
    code = TMP / "crash_unveil.py"
    code.write_text(_CRASH, encoding="utf-8")
    was = {k: core.load_state().get(k) for k in ("combine", "library_folder", "library_album")}
    core.flush_state()
    core.save_state({"combine": {}})
    r = subprocess.run([sys.executable, str(code), str(PROG), str(core.data_dir()), *map(str, photos)],
                       capture_output=True, text=True, timeout=150, creationflags=0x08000000 if os.name == "nt" else 0)
    assert r.returncode == 9 and "crash" in r.stdout, r.stdout[-500:] + r.stderr[-1500:]
    assert (core.data_dir() / "open_work.lock").exists(), "the crash left its lock"

    windows = []

    def start():
        w = MainWindow()
        windows.append(w)
        w.server.close()
        w.show()
        app.processEvents()
        w.open_work.start()
        return w
    try:
        w = start()
        assert w.open_work.keeper is not None, "a crashed Unveil counts as running"
        assert wait(lambda: w.open_work.dialog is not None)
        q = w.open_work.dialog
        assert set(q.checks) == {"Develop", "Clean", "Library", "Combine"} and len(q.chosen()) == 4, q.chosen()
        assert w.develop.src is None and not w.clean.files, "nothing happens before the answer"
        q.reject()                                               # ask next time
        assert OW._before_path().exists()
        w.close()
        assert not OW._now_path().exists()
        w = start()
        assert wait(lambda: w.open_work.dialog is not None), "asked again"
        q = w.open_work.dialog
        for c in q.checks.values():
            c.setChecked(False)
        assert not q.go.isEnabled()
        for c in q.checks.values():
            c.setChecked(True)
        q.go.click()
        assert "Restored" in w.status_text() or w.develop.loading
        assert OW._read(OW._now_path())["tabs"]["Develop"]["loading"], "not written down before the photo was opened"
        dv = w.develop
        assert wait(lambda: not dv.loading and dv.src is not None)
        assert Path(dv.src_info["path"]) == photos[1]
        assert dv.params["exposure"] == 0.7 and dv.params["contrast"] == 33, "the change that wasn't saved yet"
        assert dv._committed.what == "Recovered after a crash", dv._committed.what
        dv.undo()
        assert dv.params["exposure"] == 0.7 and dv.params["contrast"] != 33, "undo goes back to what was saved"
        assert [Path(f) for f in w.clean.files] == photos and w.clean.file_list.count() == 3
        assert w.combine._stack_files() == list(map(str, photos)) and w.combine.edits["ir"].text() == str(photos[0])
        assert wait(lambda: len(w.library._selected()) == 2), "selected in the Library"
        assert {Path(e["path"]) for e in w.library._selected()} == {photos[0], photos[2]}
        assert w.library.search.text() == "IR" and w.library.folder == d
        w.open_work.look()
        assert wait(lambda: len(OW._read(OW._now_path())["tabs"]) == 4), "what was restored is kept for a next crash"
        # a second Unveil at the same time (the first didn't answer) leaves it all alone
        other = start()
        assert other.open_work.keeper is None and other.open_work.dialog is None and OW._now_path().exists()
        other.close()
        assert OW._now_path().exists()
        w.close()
        assert not OW._now_path().exists() and not OW._before_path().exists()
        w = start()
        assert not wait(lambda: w.open_work.dialog is not None, 0.5), "it was closed as it should be"
        # cleaning that was cut off says how to go on, and starts nothing
        w.clean.restore_work({"running": {"mode": "fix", "done": 5, "total": 14}})
        assert w.clean.run_lbl.text().startswith("Cleaning had got to 5 of 14 when Unveil stopped. Click Clean")
        assert not w.clean.runner.busy
        # Review: only what differs from what it shows by itself is open work
        assert "Review" not in OW._read(OW._now_path())["tabs"]
        first = w.review.open_work()
        w.review.restore_work(dict(first, folder=str(d), sort="File name"))
        assert w.review.open_work() == dict(first, folder=str(d), sort="File name")
        # only something to know: one button
        from unveil.restore_window import RestoreDialog
        q = RestoreDialog(w, {"tabs": {}, "running": ["Printing 3 more photos"], "when": 0})
        assert q.go.isHidden() and q.no.text() == "OK"
        q.no.click()
        assert q.answer == "forget"
        w.close()
    finally:
        for w in windows:
            w.develop.flush_settings()
            w.open_work.end()
            w.close()
            w.deleteLater()
        for f in photos:
            DS.forget(f)
        for f in (OW._now_path(), OW._before_path()):
            f.unlink(missing_ok=True)
        core.save_state(was)
        app.processEvents()


def _wording():
    """The wording editor's modules (tools/wording), for the tests of it."""
    if sys.version_info < (3, 12):
        raise _Skip("the wording editor needs Python 3.12")
    if not (PROG / "tools" / "wording").is_dir():
        raise _Skip("tools isn't here")
    if str(PROG / "tools" / "wording") not in sys.path:
        sys.path.append(str(PROG / "tools" / "wording"))
    import edit_wording
    import texts
    return edit_wording, texts


@check("wording editor: finds the texts and leaves the rest alone; new wording changes nothing else in the code")
def _wording_texts():
    import re
    _W, T = _wording()
    es = T.find()
    by = {}
    for e in es:
        by.setdefault(e.text, []).append(e)
    assert len(es) > 3000 and len({e.id for e in es}) == len(es) and not any(e.group == "Everything else" and "tab" in e.file for e in es)
    assert by["Pick neutral"][0].kind == "button" and by["Open {files} photos in GIMP at once?"][0].kind == "message"
    # names that edits, settings or the program itself rely on are marked; code, SQL and paths aren't texts
    for name in ("Library", "Reds", "As shot (camera)", "Red/blue swap + auto levels (LifePixel, Kolari)", "Blurriest first"):
        assert all(e.name for e in by[name]), name
    assert not [e.text for e in es if "PRIMARY KEY" in e.text or "IS NULL" in e.text or e.text in ("InstallLocation", "utf-8", "broken data stream")]
    assert all(e.group == "Setup" for e in by["What Unveil needs"]) and "Install" in by
    # every kind of string: in an f-string, with keys, quotes, over several lines, in the setup files
    changed = 0
    for file in ("unveil/app.py", "unveil/library_tab.py", "unveil/people_window.py", "setup/window.xaml", "setup/installer.ps1",
                 "Install_Unveil.bat", "unveil/gimp_plugin_template.txt"):
        want = {}
        for e in es:
            if e.file == file and not e.name:
                b = len(e.text.rstrip())
                want[e.id] = e.text[:b] + ", in quite a few more words than before" + ("" if e.inside or e.style == "bat" else ' and "it\'s" quoted') + e.text[b:]
        src = T.read(PROG, file)
        crlf = "\r\n" in src                                     # (Git on Windows may give every file these)
        new = T.change(file, src, want)                          # (it checks that nothing else is different)
        again = T.find(PROG, {file: new})
        bare = lambda t: re.sub(r"\{[^{}]*\}", "{}", t)          # (a choice's own words name its token)
        assert {bare(e.text) for e in again if e.file == file} >= {bare(t) for t in want.values()}, file
        assert new.count("\r\n") == new.count("\n") * crlf and (not file.startswith("setup/") or new.isascii())
        changed += len(want)
    e = by["Open {files} photos in GIMP at once?"][0]
    assert T.problems(e, "Open {file} photos?")[0] and T.problems(e, "Open } photos?")[0] and "{files}" in T.problems(e, "Open them?")[1]
    assert not any(T.problems(e, "{files} photos: open them all in GIMP?"))
    src = T.change(e.file, T.read(PROG, e.file), {e.id: "Really {files}?\nAll \u201cat once\u201d {files}?"})
    assert "Really {len(files)}?\\nAll" in src and "\u201cat once" in src
    return f"{len(es)} texts, {changed} changed"


@check("wording editor: changes are kept, put into the code and taken out again; other websites can't reach it")
def _wording_changes():
    W, T = _wording()
    import http.client
    import http.server
    import threading
    import types
    root, data = TMP / "wording_program", TMP / "wording_data"
    for f in T.files(PROG):
        if f.startswith(("unveil/app", "unveil/library_tab", "setup/window", "unveil/core")):
            (root / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(PROG / f, root / f)
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    c = W.Changes(data, root)
    find = lambda text, k=0: [e.id for e in c.entries if e.text == text][k]
    assert c.set(find("Reject", 0), "Turn down") == ("", "") and c.set(find("What Unveil needs"), "Needed: a & b <c>") == ("", "")
    assert c.set(find("Open {files} photos in GIMP at once?"), "{nope}")[0] and len(c.edits) == 2
    lib = find("Library")
    c.set(lib, "Photos")                                          # a name: only in the list
    c = W.Changes(data, root)                                     # as after closing it
    assert sorted(x["new"] for x in c.edits.values()) == ["Needed: a & b <c>", "Photos", "Turn down"] and lib in c.seen
    assert {p: p.read_bytes() for p in before} == before
    assert c.put_in() == 2 and len(c.done) == 2 and list(c.edits) == [lib]
    assert "Needed: a &amp; b &lt;c&gt;" in (root / "setup/window.xaml").read_text() and '"Turn down"' in (root / "unveil/library_tab.py").read_text(encoding="utf-8")
    assert any((data / "wording_backup").rglob("window.xaml"))
    assert c.take_out() == 2 and {p: p.read_bytes() for p in before} == before and len(c.edits) == 3
    # in a newer Unveil: the code around a text has moved, one text is gone
    app = root / "unveil/library_tab.py"
    app.write_text("# moved\n" + app.read_text(encoding="utf-8"), encoding="utf-8")
    c.changes.append({"file": "unveil/app.py", "where": "x", "nth": 0, "old": "Long gone", "new": "y"})
    c.read()
    assert len(c.edits) == 3 and [x["old"] for x in c.lost] == ["Long gone"]
    c.path.write_text("{ nonsense")
    c = W.Changes(data, root)
    assert c.problem and not c.changes and any(data.glob("wording_changes.damaged-*"))
    # the page: nobody else may ask
    asked = []
    ed = types.SimpleNamespace(set=lambda q: asked.append(q) or {}, pictures=types.SimpleNamespace(known={}))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), W.handler(ed, lambda: srv.server_address[1]))
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        port = srv.server_address[1]

        def ask(method, path, **heads):
            h = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            h.request(method, path, body=b"{}" if method == "POST" else None, headers={k.replace("_", "-"): v for k, v in heads.items()})
            r = h.getresponse()
            r.read()
            h.close()
            return r.status
        assert ask("GET", "/") == 200 and ask("GET", "/../unveil/core.py") == 404
        assert ask("GET", "/", Host="elsewhere.example") == 403 and ask("POST", "/set") == 403 and not asked
        assert ask("POST", "/set", X_Unveil="wording") == 200 and len(asked) == 1 and ask("POST", "/__init__", X_Unveil="wording") == 404
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(5)


@check("wording editor: the pictures show Unveil with the new wording (needs Qt)")
def _wording_pictures():
    W, _T = _wording()
    try:
        import PySide6  # noqa: F401
    except ImportError:
        raise _Skip("PySide6 not installed here")
    data = TMP / "wording_pictures"
    c = W.Changes(data)
    p = W.Pictures(c, data)
    try:
        e = next(e for e in c.entries if e.text == "Stop developing")
        old = p.show(e.id, [1100, 760])
        assert old.get("rect") and old["screen"] == "library" and not old["cut"], old
        assert not c.set(e.id, "Stop developing every one of these photos at once, however many of them there still are")[0]
        new = p.show(e.id, [1100, 760])
        assert new.get("rect") and new["cut"] and p.known[new["image"][9:-4]] != p.known[old["image"][9:-4]], new
        x, y, w, h = new["rect"]
        assert e.id in p.ask({"click": [x + w / 2, y + h / 2]})["ids"]
        tip = next(e for e in c.entries if e.text == "No white balance change")
        assert "mouse" in p.show(tip.id, [1500, 1000])["said"]
        box = next(e for e in c.entries if e.text == "Open {files} photos in GIMP at once?")
        assert p.show(box.id, [1500, 1000])["title"] == "GIMP"
    finally:
        p.close()
        for k in (p.now, p.spare):
            if k:
                k.p.wait(15)
        p.log.close()


@check("my lenses: numbers from the name, kept with the photo and its cleaned copy, renames, and flat fields without an aperture")
def _():
    from unveil import lenses as LN, library as LB, my_lenses as ML, rename as RN, training as TR
    for name, want in (("Soligor 35mm f/2.8", (35, 35, 2.8, 2.8)), ("Tokina 28-80mm 1:3.5-4.5", (28, 80, 3.5, 4.5)),
                       ("MC Soligor C/D 1:2.8 f=24mm", (24, 24, 2.8, 2.8)), ("Helios 44-2 58mm F2", (58, 58, 2, 2)),
                       ("Takumar 50/1.4", (50, 50, 1.4, 1.4)), ("My old lens", (None,) * 4), ("Canon FD 50 mm 1:1,4", (50, 50, 1.4, 1.4))):
        assert ML.parse(name) == want, (name, ML.parse(name))
    d, s, was = TMP / "mylens", ML.store(), LN._DB
    d.mkdir()
    fs = [d / f"M{i}.png" for i in range(4)]
    for i, f in enumerate(fs):
        _wall(f, 0.1, 0.1, seed=i)
        _shot_with(LN, f, None, "", None)
    made = []
    try:
        assert all(ML.unknown(f) for f in fs), "a photo without a lens isn't noticed"
        for bad in (("", (35, 35)), ("Lens", (0, 0))):
            try:
                s.put(*bad)
                raise AssertionError("a lens without a name or focal length was kept")
            except ValueError:
                pass
        lens, zoom = s.put("Soligor 35mm f/2.8", (35, 35), (2.8, 2.8)), s.put("Old zoom", (80, 28), (3.5, 4.5))
        assert zoom["focal"] == [28, 80]
        try:
            s.put("soligor  35mm f/2.8", (35, 35))
            raise AssertionError("two lenses with one name")
        except ValueError:
            pass
        s.set(fs[:3], lens["id"])
        s.set(fs[3:], zoom["id"], 50, 8)
        m = LN.meta_for(fs[0])
        assert (m["lens"], m["focal"], m["fnumber"]) == ("Soligor 35mm f/2.8", 35, None) and not ML.unknown(fs[0]), m
        assert (LN.meta_for(fs[3])["focal"], LN.meta_for(fs[3])["fnumber"]) == (50, 8)
        assert ML.Store().of(fs[3]) == s.of(fs[3]), "not kept on the disk"
        # its cleaned copy
        out = d / "Cleaned"
        out.mkdir()
        copy = out / "M0_clean.tif"
        copy.write_bytes(b"x")
        (out / H.HISTORY_NAME).write_text(json.dumps({"fp": LB.fingerprint(fs[0]), "output": copy.name}) + "\n", encoding="utf-8")
        assert LN.meta_for(copy)["lens"] == lens["name"], "the cleaned copy lost the lens"
        # flat fields made without an aperture, and another lens's aren't touched
        flat = np.ones((8, 12, 3), np.float32)
        assert "Library" in LN.choose_flat(dict(m, lens="", lens_by_hand=None), "720")[2] or not LN.flats()
        made.append(LN.keep_flat("mine no f", flat, m, "720", fs[:3], (400, 600))["name"])
        assert LN.choose_flat(m, "720")[0][0][0] == "mine no f"
        assert not LN.choose_flat(dict(m, fnumber=8.0), "720")[0] and not LN.choose_flat(LN.meta_for(fs[3]), "720")[0]
        made.append(LN.keep_flat("mine f8", flat, dict(m, fnumber=8.0), "720", fs[:3], (400, 600))["name"])
        assert LN.choose_flat(m, "720")[0][0][0] == "mine no f" and LN.choose_flat(dict(m, fnumber=8.0), "720")[0][0][0] == "mine f8"
        assert TR._best_flat(m, "720")[0] == "mine no f" and "wasn't recorded" in TR.words(
            {"lens": [(TR._group(m, "720"), ["a"] * 8)], "hot": [], "cap": []})
        assert len(ML.learned(lens)[0]) == 2 and not ML.learned(zoom)[0]
        # another name for the lens keeps what it learned
        lens = s.put("Soligor 35mm, my copy", (35, 35), (2.8, 2.8), id_=lens["id"])
        assert LN.choose_flat(LN.meta_for(fs[0]), "720")[0][0][0] == "mine no f", "a new name lost the flat fields"
        # a renamed photo keeps its lens
        new = d / "N0.png"
        os.rename(fs[0], new)
        s.renamed({str(fs[0]): str(new)})
        assert s.of(new)["lens"] == lens["id"] and s.of(fs[0]) is None and str(new) in s.taken_with(lens["id"])
        s.delete(zoom["id"])
        assert s.of(fs[3]) is None
    finally:
        for n in made:
            LN.delete_flat(n)
        for x in list(s.lenses):
            s.delete(x["id"])


@check("my lenses: the search finds the lens or says how close others are, and the chosen profile corrects without a database")
def _():
    import io
    import zipfile
    from unveil import lenses as LN, models as MD, my_lenses as ML
    lens = lambda maker, model, mm, k: (f"<lens><maker>{maker}</maker><model>{model}</model><mount>M42</mount><cropfactor>1</cropfactor>"  # noqa: E731
                                        f'<calibration><distortion model="poly3" focal="{mm}" k1="{k}"/></calibration></lens>')
    xml = ("<lensdatabase><camera><maker>Canon</maker><model>Canon EOS R6m2</model><mount>M42</mount><cropfactor>1</cropfactor></camera>"
           + lens("Soligor", "MC Soligor C/D Wide-Auto 1:2.8 f=24mm", 24, -0.02) + lens("Chinon", "Auto Chinon 1:2.8 f=35mm", 35, -0.03)
           + lens("Soligor", "Soligor 135mm f/2.8", 135, 0.01) + "</lensdatabase>")
    f = TMP / "lensdb.zip"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("lensfunpy/db_files/slr.xml", xml)
        z.writestr("lensfunpy/other.py", "raise SystemExit")
    real, db, s = (MD.have, MD.path_of), LN.db, ML.store()
    assert ML.DATABASE.name not in MD.PACKS, "the lens database is listed with the AI models"
    photo = TMP / "lensprofile.png"
    _wall(photo)
    _shot_with(LN, photo, None, "", None)
    try:
        MD.have, MD.path_of, LN.db = (lambda _f: True), (lambda _f: f), (lambda: None)
        ML._ONLINE.clear()
        got = ML.search("Soligor 35mm f/2.8", (35, 35), (2.8, 2.8))
        assert [(fit, p["maker"]) for fit, p in got] == [(0, "Chinon")], got
        assert [fit for fit, _p in ML.search("Soligor 24mm f/2.8", (24, 24), (2.8, 2.8))][0] >= 1
        assert ML.search("Soligor 135mm f/2.8", (135, 135), (2.8, 2.8))[0][0] == 2
        assert not ML.search("Soligor 50mm f/1.8", (50, 50), (1.8, 1.8))
        mine = s.put("Soligor 35mm f/2.8", (35, 35), (2.8, 2.8))
        s.set([photo], mine["id"])
        c, why = LN.correction({"lens_on": True}, LN.meta_for(photo))
        assert c is None and "no lens database" in why, why
        s.put(mine["name"], (35, 35), (2.8, 2.8), got[0][1], mine["id"])
        assert ML.Store().get(mine["id"])["profile"] == s.get(mine["id"])["profile"], "the profile changes when it is saved"
        c, why = LN.correction({"lens_on": True}, LN.meta_for(photo))
        assert c is not None and c.dist and "Chinon" in why, why
        assert LN.lens_choices(LN.meta_for(photo))[1][0]["maker"] == "Chinon"
        assert "Soligor" in ML.web_address("Soligor 35mm") and "%2F" in ML.web_address("a f/2")
    finally:
        (MD.have, MD.path_of), LN.db = real, db
        ML._ONLINE.clear()
        for x in list(s.lenses):
            s.delete(x["id"])


@check("my lenses: the Library asks after an import, photos of one lens at a time, and shows it (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise SkipTest("PySide6 not installed")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import lens_window as LW, lenses as LN, library_tab as LT, my_lenses as ML
    from unveil.app import MainWindow
    d, s = TMP / "lensask", ML.store()
    d.mkdir()
    fs = [d / f"Q{i}.png" for i in range(4)]
    for i, f in enumerate(fs):
        _wall(f, seed=i)
        _shot_with(LN, f, None if i < 3 else 8.0, "" if i < 3 else "EF35mm f/1.4L USM", None if i < 3 else 35.0)

    def until(ok, sec=30):
        t = time.time()
        while not ok() and time.time() - t < sec:
            app.processEvents()
            time.sleep(0.01)
        assert ok(), "timed out"
    w, real, asked = MainWindow(), (LW.LensDialog.exec, LT.photo_hub), []
    try:
        lib = w.library
        soligor = s.put("Soligor 35mm f/2.8", (35, 35), (2.8, 2.8))
        zoom = s.put("Old zoom", (28, 80), (3.5, 4.5))

        def answer(dlg):
            asked.append([f.name for f in dlg.files])
            until(lambda: all(dlg.meta))
            assert len(dlg._rows()) == 3, "not all photos are selected at first"
            dlg.box.setCurrentIndex(dlg.box.findData(soligor["id"]))
            dlg._lens_chosen()
            dlg.list.clearSelection()
            dlg.list.topLevelItem(2).setSelected(True)
            assert dlg.box.currentData() == soligor["id"] and not dlg.focal.isEnabled()
            dlg.box.setCurrentIndex(dlg.box.findData(zoom["id"]))
            dlg._lens_chosen()
            assert dlg.focal.isEnabled()
            dlg.focal.setValue(50)
            dlg.stop.setCurrentIndex(dlg.stop.findData(8.0))
            dlg._set("fnumber", 8.0)
            assert "Old zoom, 50 mm" in dlg.list.topLevelItem(2).text(3)
            dlg.accept()
            return QtWidgets.QDialog.Accepted
        LW.LensDialog.exec = answer
        lib._import_opts = (str(d), "720", False)
        lib._import_done(list(fs), 0)
        until(lambda: asked and s.of(fs[0]) is not None)
        assert asked == [["Q0.png", "Q1.png", "Q2.png"]], asked
        assert LN.meta_for(fs[1])["lens"] == "Soligor 35mm f/2.8" and LN.meta_for(fs[2])["focal"] == 50 and LN.meta_for(fs[2])["fnumber"] == 8
        assert LN.meta_for(fs[3])["lens"] == "EF35mm f/1.4L USM"
        until(lambda: len(getattr(lib, "entries", [])) >= 4)
        lib.grid.setCurrentRow(next(i for i, e in enumerate(lib.view) if e["path"].name == "Q1.png"))
        until(lambda: "Soligor" in lib.info.text())
        lib.grid.clearSelection()
        told = []
        lib.status.connect(told.append)
        lib.set_lens()                                           # nothing left to ask
        until(lambda: any("says its lens" in x for x in told) or len(asked) > 1)
        assert len(asked) == 1
        # the list, and learning
        m = LW.MyLensesDialog(lib, w)
        assert m.list.topLevelItemCount() == 2 and m.list.topLevelItem(1).text(3) == "2"
        m.list.setCurrentItem(m.list.topLevelItem(1))
        m.learn()
        assert len(w.clean.learn.files) == 2 and w.tabs.currentWidget() is w.clean
        e = LW.EditLensDialog(lib)
        e.name.setText("Helios 58mm f/2")
        assert e.numbers() == ([58, 58], [2, 2])
        e.accept()
        assert s.named("helios 58mm f/2")
        # a chosen profile fills in the aperture, unless it was typed
        prof = lambda name, **k: {"maker": "X", "model": name, "names": [name], "dist": [], "tca": [], "vig": [], **k}  # noqa: E731
        found = [(0, prof("X 28-80mm f/3.5-4.5")), (0, prof("Plain 28-80mm", vig=[{"aperture": 5.6}, {"aperture": 4.0}])), (0, prof("Nothing"))]
        e = LW.EditLensDialog(lib)
        e.name.setText("My zoom")
        e.focal[0].setValue(28)
        e.focal[1].setValue(80)
        e._show(found)
        for row, want in ((1, [3.5, 4.5]), (2, [4, 4]), (3, [0, 0]), (0, [0, 0]), (1, [3.5, 4.5])):
            e.found.setCurrentRow(row)
            assert e.numbers() == ([28, 80], want), (row, e.numbers())
        e.accept()
        assert s.named("my zoom")["widest"] == [3.5, 4.5]
        e = LW.EditLensDialog(lib)
        e.name.setText("Other zoom")
        e.focal[0].setValue(28)
        e.widest[0].setValue(2.8)
        e._show(found)
        e.found.setCurrentRow(1)
        assert e.numbers()[1] == [2.8, 2.8], "a typed aperture was changed"
        old = s.put("Saved without", (28, 80), (0, 0), found[0][1])
        assert LW.EditLensDialog(lib, old).numbers() == ([28, 80], [3.5, 4.5]), "a saved lens doesn't get its profile's aperture"
    finally:
        LW.LensDialog.exec = real[0]
        for x in list(s.lenses):
            s.delete(x["id"])
        w.close()


@check("clean: the hotspot is stray light: gone from dark things in the middle too, the same on an even wall, black and white stay")
def _():
    from types import SimpleNamespace
    import ir_fixes as FX
    h, w = 400, 600
    y, x = np.mgrid[:h, :w]
    r = np.hypot((x - w / 2 + 0.5) / (w / 2), (y - h / 2 + 0.5) / (w / 2))
    glow = np.exp(-(r / 0.25) ** 2)[..., None] * (0.05, 0.10, 0.20)
    spot = cv2.resize((1 + glow).astype(np.float32), (96, 64), interpolation=cv2.INTER_AREA)
    args = SimpleNamespace(fix_maps={"k": spot})

    def fixed(light, kind=np.uint16):
        top = np.iinfo(kind).max
        img = (C.to_gamma(np.clip(light, 0, 1).astype(np.float32)) * top + 0.5).astype(kind)
        assert FX.take_hotspot(img, {"hotspot": "k"}, args) == FX.SPOT_OFF
        return C.to_linear(img.astype(np.float32) / top)
    wall = np.full((h, w, 3), 0.3)
    middle = r < 0.1
    for kind in (np.uint16, np.uint8):
        assert np.abs(fixed(wall * (1 + glow), kind)[middle] / 0.3 - 1).max() < 0.03, "an even wall isn't even"
    trunks = np.where(((x // 10) % 3 == 0)[..., None], 0.05, 0.4) * np.ones(3)      # dark trunks before a bright sky
    seen = trunks + glow * trunks.mean()
    dark = middle & (trunks[..., 0] < 0.1)
    out = fixed(seen)
    blue = lambda a, m: float(np.log(a[m][:, 2] / a[m][:, 0]).mean())  # noqa: E731
    assert blue(seen, dark) > 0.4 and abs(blue(out, dark)) < 0.06, (blue(seen, dark), blue(out, dark))
    assert abs(blue(out, middle & ~dark)) < 0.06
    far = r > 0.9
    assert np.abs(out[far] - seen[far]).max() < 0.002, "far from the hotspot something changed"
    assert fixed(np.zeros((h, w, 3))).max() == 0
    black = wall * (1 + glow)
    black[190:210, 290:310] = 0.002
    got = fixed(black)[190:210, 290:310]
    assert got.min() > 0.0005, "a black thing lost its detail"
    white = fixed(np.ones((h, w, 3)))
    assert white.min() > 0.999, "white isn't white"


@check("clean: without a flat field that fits, the nearest one is tried, used only where the hotspot shows, and the log says what is missing")
def _():
    import gzip
    import ir_hotspot as HS
    import ir_lens as IL
    from unveil import cleaner_logic as CL, lenses as LN
    d = TMP / "nearflat"
    (d / "in").mkdir(parents=True)
    r = (np.arange(HS.RINGS) + 0.5) / HS.RINGS
    glow = HS._shape(r, 0.3)
    spot = np.exp(HS.spread(np.stack([k * glow for k in (0.08, 0.10, 0.20)], 1), 96, 144))
    plain = np.random.default_rng(3).normal(1, 0.004, (96, 144, 3)) * 0.15
    shots = {"near": (plain * spot, 11.0, 38.0, "Lens A"), "clean": (plain, 11.0, 38.0, "Lens A"), "wide": (plain * spot, 2.0, 35.0, "Lens A"),
             "zoom": (plain * spot, 22.0, 200.0, "Lens A"), "other": (plain * spot, 22.0, 35.0, "Lens B")}
    for n, (light, *_more) in shots.items():
        _small_raw(d / "in" / f"{n}.dng", light)
    meta = lambda p: dict(zip(("fnumber", "focal", "lens"), shots[Path(p).stem.replace("_clean", "")][1:]),  # noqa: E731
                          camera="Near cam", exposure=0.01, iso=100)
    real, cores = LN.meta_for, H.plan_cores
    LN.meta_for, H.plan_cores = meta, lambda *_: (1, 2)
    name = ""
    try:
        name = LN.keep_flat("near f22", IL.flat_of(np.repeat(-0.3 * r[:, None] ** 2, 3, 1) + np.stack([k * glow for k in (0.08, 0.10, 0.20)], 1),
                                                   (420, 640)), dict(meta("zoom"), focal=35.0), "", [], (420, 640))["name"]
        assert not LN.choose_flat(meta("near"), "")[0] and [n for n, _i in LN.nearest_flats(meta("near"), "")] == [name]
        assert not any(LN.nearest_flats(meta(n), "") for n in ("wide", "zoom", "other")) and not LN.nearest_flats(meta("near"), "720")

        def clean(**k):
            run, said = CL.Runner(), []
            run._run(dict(CL.DEFAULTS, input=str(d / "in"), map="", noise="Off", find_training=False, fix_leaks=False, **k), "fix")
            while not run.q.empty():
                kind, what = run.q.get()
                if kind == "log":
                    said.append(what)
            return said
        said = clean(output=str(d / "out"), diagnostics=True)
        clean(output=str(d / "plain"), fix_hotspot=False)
        with gzip.open(next((d / "out").rglob("diagnostics_*.jsonl.gz")), "rt", encoding="utf-8") as fh:
            head, *recs = map(json.loads, fh)
        recs = {Path(x["file"]).stem: x for x in recs if x["record"] == "file"}
        assert head["unveil_version"] == core.VERSION and head["fixes_on"] == {"hotspot": True, "light_leak": False}, head
        assert "of the nearest" in recs["near"]["hotspot_fix"] and recs["near"]["flat_field"] == name and recs["near"]["lens"] == "lens a"
        assert recs["clean"]["hotspot_fix"] is None and recs["clean"]["flat_field"] == name, "tried, but it didn't show"
        assert "none was made with this camera and lens" in recs["other"]["hotspot_left"] and "flat_field" not in recs["other"]
        line = {n: next(x for x in said if x.startswith(f"{n}.dng: repaired")) for n in shots}
        assert "of the nearest flat field" in line["near"] and not any("hotspot" in line[n] for n in line if n != "near"), line
        copy = lambda where, n: next((d / where).rglob(f"{n}_clean.tif"))  # noqa: E731

        def blue(where, n):
            p = HS.profile(HS.light_in(cv2.imread(str(copy(where, n)), -1)[..., ::-1])[0])[0]
            return float(np.ptp((p - np.median(p[24:30], axis=0))[:4].mean(0)))
        assert blue("plain", "near") > 0.08 and blue("out", "near") < 0.03, (blue("plain", "near"), blue("out", "near"))
        assert np.array_equal(cv2.imread(str(copy("plain", "clean")), -1), cv2.imread(str(copy("out", "clean")), -1)), "a photo without it changed"
        assert H.hotspot_is_off(copy("out", "near")) and not H.hotspot_is_off(copy("out", "clean"))
        assert any("2 photos have no flat field that fits" in x for x in said), said
        assert any("2 photos left as they are. Near cam, Lens A, no filter tag" in x and "35 mm f/2 (1)" in x and "200 mm f/22 (1)" in x
                   for x in said) and any("Lens B" in x and "none was made with this camera and lens" in x for x in said), said
    finally:
        LN.meta_for, H.plan_cores = real, cores
        LN.delete_flat(name)


@check("learning a lens: zoom positions near each other count together; a lens set by hand and the same one by its numbers are one")
def _():
    from unveil import hotspots as HT, lenses as LN, my_lenses as ML, training as TR
    assert HT.zooms([18, 20, 21, 24, 28, 35, 200, 0, 18]) == {0: 0, 18: 19.4, 20: 19.4, 21: 19.4, 24: 26, 28: 26, 35: 35, 200: 200}
    every = HT.zooms(range(18, 201))
    assert all(abs(np.log(a / b)) < 0.1 for a, b in every.items() if a), "a flat field wouldn't fit the photos it is from"
    shot = lambda i, mm: {"path": f"z{i}", "tag": "720", "problem": "", "rough": 0, "shape": (400, 600), "slopes": None,  # noqa: E731
                          "meta": {"camera": "Cam", "lens": "Zoom", "focal": mm, "fnumber": 8.0}}
    real, HT._learn = HT._learn, lambda good, _m: (None, f"{len(good)} photos")
    try:
        gs = HT.groups([shot(i, mm) for i, mm in enumerate((18, 20, 20, 21, 50))], learn=True)
        assert [(g["focal"], len(g["rows"][0]["paths"])) for g in gs] == [(19.4, 4), (50, 1)] and "18-21 mm" in gs[0]["title"], gs
        assert gs[0]["rows"][0]["meta"]["focal"] == 19.4
    finally:
        HT._learn = real
    d, before = TMP / "zoomready", TR._read()
    d.mkdir()
    try:
        waiting = {}
        for i, mm in enumerate((100, 105, 100, 105, 110, 100, 100, 110)):
            (d / f"{i}.cr3").write_bytes(b"x")
            waiting[str(d / f"{i}.cr3")] = ["Cam", "zoom", mm, "720", 8.0]
        TR._write(dict(before, lens=waiting))
        assert [(g[2], len(ps)) for g, ps in TR.ready()["lens"]] == [(105, 8)], TR.ready()
    finally:
        TR._write(before)
    s = ML.store()
    nikon = {"camera": "NIKON D90", "lens": None, "lens_range": (18.0, 200.0, 3.5, 5.6)}
    assert LN.lens_id(nikon) == "18-200-3.5-5.6"
    x = s.put("AF-S Nikkor 18-200mm", (18, 200))
    try:
        assert LN.lens_id(nikon) == LN.lens_id({"lens": "AF-S Nikkor 18-200mm"}) == "af-s nikkor 18-200mm"
        s.put("Other 18-200mm", (18, 200), (3.5, 6.3))
        assert LN.lens_id(nikon) == "af-s nikkor 18-200mm", "a lens with other numbers"
        s.put("Second 18-200mm", (18, 200), (3.5, 5.6))
        assert LN.lens_id(nikon) == "18-200-3.5-5.6", "two could be it"
    finally:
        for x in list(s.lenses):
            s.delete(x["id"])


@check("my lenses: flat fields learned under the camera's own name for a lens still count once the lens is set by hand")
def _():
    from unveil import lenses as LN, my_lenses as ML
    d, s, flat, made = TMP / "samelens", ML.store(), np.ones((8, 12, 3), np.float32), []
    d.mkdir()
    fs = [d / f"S{i}.cr3" for i in range(3)]
    canon = {"camera": "Same cam", "lens": "EF35mm f/1.4L USM", "lens_range": (35.0, 35.0, 0.0, 0.0), "focal": 35.0}
    for f, m in zip(fs, (dict(canon, fnumber=11.0), dict(canon, fnumber=11.0), dict(canon, lens="EF50mm f/1.8 II", fnumber=11.0))):
        f.write_bytes(str(f).encode())
        LN._META[(str(f), f.stat().st_mtime)] = m
    try:
        made.append(LN.keep_flat("under the camera's name", flat, dict(canon, fnumber=11.0), "720", fs[:2], (400, 600))["name"])
        assert LN.choose_flat(LN.meta_for(fs[0]), "720")[0]
        lens = s.put("EF 35mm f/1.4", (35, 35), (1.4, 22))
        assert lens["widest"] == [1.4, 1.4], "the whole aperture ring as the widest aperture"
        s.set([fs[0], fs[2]], lens["id"])
        m = LN.meta_for(fs[0])
        assert m["lens"] == "EF 35mm f/1.4" and LN.choose_flat(m, "720")[0], "setting the lens by hand lost its flat fields"
        assert [i["name"] for i in ML.learned(lens)[0]] == made
        made.append(LN.keep_flat("under my name", flat, dict(m, fnumber=22.0), "720", fs[:1], (400, 600))["name"])
        assert LN.choose_flat(dict(LN.meta_for(fs[1]), fnumber=22.0), "720")[0], "a photo that wasn't set doesn't get them"
        assert LN.meta_for(fs[2])["lens"] == "EF 35mm f/1.4" and ML.Store().get(lens["id"])["recorded"] == ["ef35mm f/1.4l usm"], \
            "another lens's name was taken for this one"
        assert LN.lens_id({"lens": "EF50mm f/1.8 II"}) == "ef50mm f/1.8 ii"
        two = s.put("EF 35mm, second copy", (35, 35), (1.4, 1.4))                 # which of two can't be told
        s.set([fs[1]], two["id"])
        LN.meta_for(fs[1])
        assert LN.lens_id(canon) == "ef35mm f/1.4l usm"
    finally:
        for n in made:
            LN.delete_flat(n)
        for x in list(s.lenses):
            s.delete(x["id"])


@check("library view: which lenses and filters are shown or hidden, the numbers on the buttons, and every order")
def _():
    from unveil import keywords as KW, lenses as LN, library_view as LV, my_lenses as ML
    row = lambda n, tag, lens, taken="", rating=0: {  # noqa: E731
        "path": Path(f"/x/{n}.jpg"), "twin": None, "tag": tag, "lens": lens.lower(), "lens_name": lens, "taken": taken, "rating": rating}
    es = [row("a", "720", "Big 100mm", "2026:01:03 10:00:00", 2), row("b", "", "Big 50mm", "2026:01:01 10:00:00", -1),
          row("c", "590", "", "", 5), row("d", "720", "Big 50mm", "2026:01:02 10:00:00")]
    names = lambda got: "".join(e["path"].stem for e in got)  # noqa: E731
    order = lambda *a: names(LV.arrange(es, *a))  # noqa: E731
    assert order(LV.OWN) == "abcd" and order(LV.OWN, True) == "dcba" and order(LV.NAME, True) == "dcba"
    assert order(LV.TAKEN) == "bdac" and order(LV.TAKEN, True) == "adbc", "without a date comes last, both ways"
    assert order(LV.FILTER) == "cdab" and order(LV.FILTER, True) == "dacb", "by lens within a filter; not tagged last"
    assert order(LV.LENS) == "dbac" and order(LV.LENS, True) == "adbc", "50mm before 100mm; by filter within a lens"
    assert order(LV.RATING) == "cadb" and order(LV.RATING, True) == "bdac" and names(es) == "abcd"
    assert [k for k, _n in LV.sorts(True)][:2] == [LV.OWN, LV.NAME] and LV.NAME not in dict(LV.sorts(False))
    c, shown = LV.Choice(), lambda: names(e for e in es if c.allows(e))
    assert shown() == "abcd" and c.saved() is None and not c
    c.on["filter"] = {"720"}
    assert shown() == "ad"
    assert LV.toggles(es, c, "lens", {}) == [("big 50mm", 1), ("big 100mm", 1), ("", 0)]
    assert LV.toggles(es, c, "filter", {}) == [("590", 1), ("720", 2), ("", 1)], "a filter's own buttons aren't counted down"
    c.on["lens"], c.hide["lens"] = {"big 100mm"}, True
    assert shown() == "d"
    c.hide["filter"] = True
    assert shown() == "bc"
    new = LV.Choice()
    new.restore(json.loads(json.dumps(c.saved())))
    assert new.on == c.on and new.hide == c.hide
    for bad in (None, [], {"lens": 3, "filter": {"on": ["nonsense", 4]}}):
        new.restore(bad)
        assert not new
    c.clear()
    c.on["lens"], c.hide["lens"] = {""}, False
    assert shown() == "c"
    c.hide["lens"] = True
    assert not c.allows({"tag": ""}), "a photo whose lens isn't read yet"
    # what is read from a photo
    d = TMP / "about"
    d.mkdir()
    s, meta = ML.store(), {"camera": "Cam", "lens": None, "lens_range": None, "taken": None}
    fs = [d / f"A{i}.nef" for i in range(4)]
    for f, m in zip(fs, ({"lens_range": (18.0, 200.0, 3.5, 5.6), "taken": "2026:12:04 10:50:02", "fnumber": 5.63, "iso": 400,
                                                            "focal": 35.0}, {"lens": "Unknown lens", "iso": "odd"},
                         {"lens_range": (0.0,) * 4, "taken": "0000:00:00 00:00:00"}, {"lens": "  EF  50mm f/1.8 II "})):
        f.write_bytes(str(f).encode())
        os.utime(f, (1.7e9, 1.7e9))
        LN._META[(str(f), f.stat().st_mtime)] = dict(meta, **m)
    try:
        a = [LV.about(f) for f in fs]
        assert a[0] == {"lens": "18-200-3.5-5.6", "lens_name": "18-200 mm, f/3.5-5.6", "taken": "2026:12:04 10:50:02",
                        "camera": "Cam", "aperture": 5.6, "focal": 35, "iso": 400}, a[0]
        assert a[1]["iso"] == 0
        assert not a[1]["lens"] and not a[2]["lens"] and a[2]["taken"] == time.strftime("%Y:%m:%d %H:%M:%S", time.localtime(1.7e9))
        assert a[3]["lens_name"] == "EF 50mm f/1.8 II" and LV.about(fs[1], fs[3])["lens"] == a[3]["lens"], "its JPEG says it"
        assert LV.day(a[0]["taken"]) == "2026-12-04 10:50"
        s.set([fs[2]], s.put("Soligor 35mm", (35, 35), (2.8, 2.8))["id"])
        s.put("My Zoom", (18, 200), (3.5, 5.6))
        assert LV.about(fs[2])["lens_name"] == "Soligor 35mm" and LV.about(fs[0]) == dict(a[0], lens="my zoom", lens_name="My Zoom")
    finally:
        for x in list(s.lenses):
            s.delete(x["id"])
    e = dict(es[0], keywords=[])
    assert KW.matches(e, KW.terms("100MM 720")) and not KW.matches(e, KW.terms("50mm"))
    e.update(lens="x", lens_name="Soligor")
    assert KW.matches(e, KW.terms("soligor")), "searched in what it was before"


@check("library view: headings, a second order, dates, and buttons for camera, stars, label and exposure")
def _():
    from unveil import library_view as LV
    row = lambda n, tag, taken, rating, labels, f, iso, cam="Cam": {  # noqa: E731
        "path": Path(f"/x/{n}.jpg"), "twin": None, "tag": tag, "lens": "l", "lens_name": "L", "taken": taken, "rating": rating,
        "labels": labels, "aperture": f, "iso": iso, "focal": 35, "camera": cam}
    es = [row("a", "720", "2026:01:03 10:00:00", 2, ["red", "blue"], 8, 100), row("b", "", "2026:01:03 09:00:00", 5, [], 11, 400),
          row("c", "590", "2025:12:31 10:00:00", 2, ["blue"], 2.8, 6400, ""), row("d", "720", "", -1, [], 0, 0)]
    names = lambda got: "".join(e["path"].stem for e in got)  # noqa: E731
    order = lambda *a: names(LV.arrange(es, *a))  # noqa: E731
    assert order(LV.TAKEN) == "cbad" and order(LV.TAKEN, False, LV.NAME) == "cabd", "by name within a day"
    assert order(LV.TAKEN, False, LV.RATING, "year") == "cbad" and order(LV.RATING, False, LV.TAKEN) == "bcad"
    assert order(LV.APERTURE) == "cabd" and order(LV.ISO, True) == "cbad" and order(LV.LABEL) == "acbd" and order(LV.CAMERA) == "abdc"
    heads = lambda by, *a: LV.headings(LV.arrange(es, by, False, "", *a), by, *a)  # noqa: E731
    assert heads(LV.NAME) == [] and heads(LV.OWN) == [] and LV.headings([], LV.TAKEN) == []
    assert heads(LV.TAKEN) == [(0, "Wednesday 31 December 2025"), (1, "Saturday 3 January 2026"), (3, "No date")]
    assert heads(LV.TAKEN, "month")[1] == (1, "January 2026") and heads(LV.TAKEN, "year")[0] == (0, "2025")
    assert heads(LV.RATING) == [(0, "★★★★★"), (1, "★★"), (3, "Rejected")] and heads(LV.ISO)[-1] == (3, "Not recorded")
    assert heads(LV.APERTURE)[0] == (0, "f/2.8") and heads(LV.FOCAL) == [(0, "21 to 35 mm")] and heads(LV.LABEL)[0] == (0, "Red")
    assert LV.headings([{"path": Path("q"), "tag": ""}], LV.LENS) == [(0, "Not read yet")] and LV.day_name("2026:02:31") == "31 February 2026"
    c, shown = LV.Choice(), lambda: names(e for e in es if c.allows(e))
    assert LV.toggles(es, c, "label", {}) == [("red", 1), ("blue", 2), ("", 2)]
    assert LV.toggles(es, c, "rating", {}) == [("5", 1), ("2", 2), ("-1", 1)]
    assert LV.toggles(es, c, "aperture", {}) == [("2.8", 1), ("8", 1), ("11", 1), ("", 1)], "11 after 8"
    assert LV.words("iso", LV.toggles(es, c, "iso", {})[-2][0])[0] == "ISO 3201 to 12800"
    c.on["label"] = {"blue"}
    assert shown() == "ac"
    c.hide["label"] = True
    assert shown() == "bd"
    c.date = "2026:01"
    assert shown() == "b" and len(c) == 2 and c.reads()
    assert LV.dates(es, c) == {"2026": 1, "2026:01": 1, "2026:01:03": 1}, "the dates follow the buttons, not the date"
    c.off = True
    assert shown() == "abcd"
    new = LV.Choice()
    new.restore(json.loads(json.dumps(c.saved())))
    assert new.off and new.date == "2026:01" and new.on == c.on
    new.restore({"date": "2026:1", "off": True, "iso": {"on": ["99"]}, "rating": {"on": ["x", "3"]}})
    assert not new.date and new.on["rating"] == {"3"} and not new.on["iso"] and new.off
    c.clear()
    assert shown() == "abcd" and c.saved() is None and not c.off
    assert list(LV.dates(es, c))[:3] == ["2026", "2026:01", "2026:01:03"]


@check("library grid: headings, sizes, the mouse and keys, stars on photos, going on after a rating, and 20,000 photos")
def _():
    try:
        from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    except ImportError as e:
        raise _Skip(f"not installed here: {e}")
    QTest, Qt = QtTest.QTest, QtCore.Qt
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import core, lenses as LN, library as LB, library_grid as LG, review_util as RU
    from unveil.app import MainWindow
    d = TMP / "biggrid"
    d.mkdir()
    fs = [d / f"{i:02}.jpg" for i in range(12)]
    for i, f in enumerate(fs):
        cv2.imwrite(str(f), scene(900, 600, 300 + i))
        LN._META[(str(f), f.stat().st_mtime)] = {"camera": "Cam", "taken": f"2026:01:0{1 + i // 5} 10:00:{i:02}", "iso": 100 * (i + 1)}
    w = MainWindow()

    def wait(done, what=""):
        t0 = time.time()
        while not done() and time.time() - t0 < 30:
            app.processEvents()
            time.sleep(0.01)
        assert done(), what
    try:
        lib, g = w.library, w.library.grid
        w.resize(1500, 1000)
        w.show()
        w.tabs.setCurrentWidget(lib)
        lib.show_box.setCurrentIndex(0)
        lib.resize_photos(200)
        lib.open_folder(d)
        wait(lambda: len(getattr(lib, "entries", [])) == 12 and all("lens" in e for e in lib.entries), "read")
        lib.sort_by("taken")
        app.processEvents()
        assert [r for r, _t in g.heads] == [0, 5, 10]
        spot = lambda i: g.visualItemRect(g.item(i))  # noqa: E731
        picked = lambda: [i for i in range(g.count()) if g.item(i).isSelected()]  # noqa: E731
        vp, cols = g.viewport(), g._cols
        assert 3 <= cols < 5 and spot(5).top() > spot(4).bottom() + LG.HEAD - 2 and spot(5).left() == spot(0).left(), cols
        assert all(g.indexAt(spot(i).center()).row() == i for i in range(12))
        assert not any(spot(i).intersects(spot(j)) for i in range(12) for j in range(i))
        assert vp.width() - spot(cols - 1).right() < 40, "the photos fill the width"
        # clicking, also from one heading to the next and back
        click = lambda i, mod=Qt.NoModifier: QTest.mouseClick(vp, Qt.LeftButton, mod, spot(i).center())  # noqa: E731
        click(cols - 1)
        click(5, Qt.ShiftModifier)
        assert picked() == list(range(cols - 1, 6)), picked()
        click(0, Qt.ShiftModifier)
        assert picked() == list(range(cols)), picked()
        click(6, Qt.ControlModifier)
        assert picked() == [*range(cols), 6]
        QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, QtCore.QPoint(60, spot(5).top() - 15))
        assert picked() == [5, 6, 7, 8, 9], "a heading selects its photos"
        QTest.mouseClick(vp, Qt.LeftButton, Qt.ControlModifier, QtCore.QPoint(60, spot(0).top() - 15))
        assert picked() == list(range(10))
        # the arrow keys
        g.setFocus()
        click(4)
        QTest.keyClick(g, Qt.Key_Right)
        assert picked() == [5]
        QTest.keyClick(g, Qt.Key_Up)
        assert picked() == [4 // cols * cols], picked()
        QTest.keyClick(g, Qt.Key_Down)
        QTest.keyClick(g, Qt.Key_Left, Qt.ShiftModifier)
        assert picked() == [4, 5]
        QTest.keyClick(g, Qt.Key_End)
        assert picked() == [11] and vp.rect().contains(spot(11).center())
        QTest.keyClick(g, Qt.Key_PageUp)
        QTest.keyClick(g, Qt.Key_Home)
        assert picked() == [0] and g.verticalScrollBar().value() == 0
        QTest.keyClick(g, Qt.Key_A, Qt.ControlModifier)
        assert len(picked()) == 12
        # a rubber band from an empty place
        a, b = QtCore.QPoint(vp.width() - 2, spot(0).top() + 5), spot(1).center()
        QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, a)
        for at in (a - QtCore.QPoint(30, 0), b, b + QtCore.QPoint(1, 1)):
            QtWidgets.QApplication.sendEvent(vp, QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(at), vp.mapToGlobal(
                QtCore.QPointF(at)), Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, b)
        assert picked() == list(range(1, cols)), picked()
        # stars on a photo: for itself, or for all that are selected
        star = lambda i, n: QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, QtCore.QPoint(  # noqa: E731
            spot(i).left() + 8 + LG.STAR * n - 7, spot(i).bottom() - 12))
        ratings = lambda: [e["rating"] for e in lib.view]  # noqa: E731
        star(7, 4)
        assert ratings()[7] == 4 and sum(ratings()) == 4 and picked() == list(range(1, cols)), ratings()
        assert LB.read_sidecar(lib.view[7]["path"])[0] == 4
        star(7, 4)
        assert not any(ratings())
        star(1, 2)
        assert ratings()[:cols] == [0] + [2] * (cols - 1)
        # going on to the next photo
        lib.set_look("next", True)
        click(5)
        QTest.keyClick(g, Qt.Key_3)
        assert ratings()[5] == 3 and picked() == [6]
        lib.bottom.reject.click()
        assert ratings()[6] == -1 and picked() == [7] and not lib.bottom.reject.isChecked()
        lib.set_look("next", False)
        lib.bottom.labels["red"].click()
        assert lib.view[7]["labels"] == ["red"] and lib.bottom.labels["red"].isChecked() and picked() == [7]
        # larger and smaller: sharper pictures, and the photo stays in sight
        for want in (1, 3):
            side = {1: 120, 3: 400}[want]
            lib.resize_photos(side)
            wait(lambda: lib._picture(7) is not None and lib._picture(7).width() == RU.TW * want, f"{side}")
            assert vp.rect().contains(spot(7).center()) and spot(7).width() >= side and lib.bottom.slider.value() == side
        cols = g._cols
        QTest.keyClick(g, Qt.Key_Minus)
        assert g._cols == cols + 1
        QTest.keyClick(g, Qt.Key_Plus)
        assert g._cols == cols
        wait(lambda: core.load_state().get("library_size") == g.side, "the size is remembered")
        g.grab()
        # a date, the headings, and the sides
        lib.dates._click(lib.dates.items["2026:01:02"], 0)
        assert len(lib.view) == 5 and lib.dates.all_btn.isVisibleTo(lib) and "2026:01:01" in lib.dates.items
        kept = json.loads(json.dumps(lib.open_work()))
        lib.lens_bar.switch()
        assert len(lib.view) == 12 and "off for now" in lib.count_lbl.text()
        lib.lens_bar.switch()
        lib.dates._click(lib.dates.items["2026:01:02"], 0)
        assert len(lib.view) == 12 and lib.open_work() is None and kept["choice"]["date"] == "2026:01:02"
        lib.lens_bar.show_row("iso", True)
        lib.show_lens_bar(True)
        assert [b.text() for b in lib.lens_bar.buttons["iso"].values()] == ["Up to ISO 200  2", "ISO 201 to 800  6", "ISO 801 to 3200  4"]
        lib.lens_bar.buttons["iso"]["0"].click()
        assert len(lib.view) == 2
        lib.lens_bar.show_row("iso", False)
        assert len(lib.view) == 12, "a choice that nobody can see"
        lib.set_look("heads", False)
        assert not g.heads and spot(0).top() < 20
        assert [a.text() for a in lib.bottom.menu().actions()][0] == "Headings between groups" and lib.lens_bar.menu().actions()
        wide = g.width()
        lib.show_side("left")
        lib.show_side("right")
        wait(lambda: g.width() > wide + 400, "the sides")
        lib.show_side("left")
        lib.show_side("right")
        # a great many
        lib.set_look("heads", True)
        lib.resize_photos(110)
        base = lib.entries[0]
        lib.entries = [dict(base, path=Path(f"/none/{i}.jpg"), taken=f"2026:{i % 12 + 1:02}:{i % 28 + 1:02} 10:00:00") for i in range(20000)]
        lib.want_timer.stop()
        lib.refresh()
        assert len(g.heads) > 80
        t0 = time.time()
        for i in range(20):
            g.verticalScrollBar().setValue(g.verticalScrollBar().maximum() * i // 20)
            g.viewport().grab()
        g.doItemsLayout()
        lib.want_timer.stop()
        assert time.time() - t0 < 6, f"{time.time() - t0:.1f} s"
    finally:
        core.save_state({"library_sort": "", "library_look": {}, "library_size": LG.USUAL, "library_filter_rows": [], "library_lens_bar": False,
                         "library_left_open": True, "library_right_open": True})
        w.server.close()
        w.close()
        w.deleteLater()


@check("library: one large photo and culling - the arrow keys, ratings, zoom, filters, and only the selected photos")
def _():
    try:
        from PySide6 import QtCore, QtTest, QtWidgets
    except ImportError as e:
        raise _Skip(f"not installed here: {e}")
    QTest, Qt = QtTest.QTest, QtCore.Qt
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import core, culling as CU, widgets as UW
    from unveil.app import MainWindow
    assert [CU.window_at(*a) for a in ((0, 0, 3, 9), (2, 0, 3, 9), (3, 0, 3, 9), (4, 4, 3, 9), (8, 4, 3, 9), (1, 0, 3, 2), (5, 7, 3, 9))] \
        == [0, 0, 1, 4, 6, 0, 5]
    assert CU.columns(3, 1500, 500) == 3 and CU.columns(3, 850, 700) == 2 and CU.columns(2, 400, 800) == 1 and CU.columns(0, 9, 9) == 1
    d = TMP / "culling"
    d.mkdir()
    for i in range(8):
        cv2.imwrite(str(d / f"{i}.jpg"), scene(2400, 1600, 500 + i))
    w = MainWindow()

    def wait(done, what=""):
        t0 = time.time()
        while not done() and time.time() - t0 < 30:
            app.processEvents()
            time.sleep(0.01)
        assert done(), what
    try:
        lib, page = w.library, w.library.look_page
        w.resize(1100, 760)
        w.show()
        w.tabs.setCurrentWidget(lib)
        lib.show_box.setCurrentIndex(0)
        lib.show_view("one")
        assert not lib.looking(), "without photos"
        lib.open_folder(d)
        wait(lambda: len(getattr(lib, "entries", [])) == 8, "read")
        lib.sort_by("")
        page.set_many(3)
        names = lambda: "".join(c.entry["path"].stem for c in page.cards)  # noqa: E731
        now = lambda: "".join(e["path"].stem for e in lib._selected())  # noqa: E731
        loaded = lambda: all(c.pane.small is not None for c in page.cards)  # noqa: E731
        key = lambda k: QTest.keyClick(page, k)  # noqa: E731
        lib.select_photo(lib.view[2])
        QTest.keyClick(lib.grid, Qt.Key_X)
        assert lib.looking() and names() == "234" and now() == "2" and page.active is page.cards[0] and lib.bottom.views["few"].isChecked()
        wait(loaded, "loaded")
        kept = page.cards[1]
        key(Qt.Key_Right)
        key(Qt.Key_Right)
        assert names() == "234" and now() == "4", "the frame moves first"
        key(Qt.Key_Right)
        assert names() == "345" and now() == "5" and page.cards[0] is kept, "then the photos, and those that stay aren't loaded again"
        assert "2" in "".join(Path(p).stem for p in page.ahead), "kept for going back"
        QTest.mouseClick(page.cards[0].pane, Qt.LeftButton)
        assert now() == "3" and names() == "345"
        # ratings: with the keys, the bar and the stars below a photo
        key(Qt.Key_4)
        assert lib.view[3]["rating"] == 4 and page.cards[0].stars[3].property("on") and not page.cards[0].stars[4].property("on")
        page.cards[1].stars[1].click()
        assert now() == "4" and lib.view[4]["rating"] == 2
        lib.set_look("next", True)
        lib.bottom.stars[4].click()
        assert lib.view[4]["rating"] == 5 and now() == "5"
        lib.set_look("next", False)
        # zoom: linked, and it goes along to the next photo
        wait(loaded, "before zooming")
        key(Qt.Key_Z)
        a, b = page.active.pane, page.cards[0].pane
        assert a.zoom == 1 and b.zoom == 1
        a.ox, a.oy = 1500, 700
        a.viewChanged.emit(False)
        assert abs(b.ox - 1500) < 2
        at = a.centre()
        key(Qt.Key_E)
        assert page.one and names() == "5" and page.active.pane is a and a.zoom == 1
        key(Qt.Key_Right)
        wait(lambda: page.active.pane.size_img, "the next one")
        app.processEvents()
        assert names() == "6" and page.active.pane.zoom == 1 and abs(page.active.pane.centre()[1] - at[1]) < 0.1, page.active.pane.centre()
        key(Qt.Key_Minus)
        assert page.active.pane.zoom == 0.8
        key(Qt.Key_Z)
        assert page.active.pane.fit_mode
        key(Qt.Key_End)
        key(Qt.Key_Right)
        assert now() == "7"
        key(Qt.Key_Home)
        assert now() == "0"
        # edited elsewhere while another tab is in front
        card = page.active
        wait(loaded, "0")
        w.tabs.setCurrentWidget(w.settings_tab)
        assert not page.workers
        UW.photo_hub().looksChanged.emit([str(d / "0.jpg")])
        w.tabs.setCurrentWidget(lib)
        wait(lambda: card.loaded == card.version == 1, "made again")
        # the filters: another photo when this one goes, the grid when none is left
        lib.search.setText("3")
        lib.refresh()
        assert names() == "3" and now() == "3"
        lib.search.setText("nothing like it")
        lib.refresh()
        assert not lib.looking() and lib.bottom.views["grid"].isChecked()
        lib.search.setText("")
        lib.refresh()
        # only the selected ones
        lib._select_rows([1, 4, 6, 7])
        lib.show_view("few")
        assert names() == "146" and "of 4 selected" in page.note.text() and now() == "1"
        old = lib.entries
        lib.load_folder()
        wait(lambda: lib.entries is not old, "again")
        assert names() == "146" and page.cards[0].entry is lib.view[1]
        key(Qt.Key_PageDown)
        assert now() == "7" and names() == "467"
        lib.show_map(True)
        assert lib.mapped() and lib.map_btn.isChecked() and not lib.bottom.views["few"].isChecked()
        lib.show_view("one")
        assert not lib.map_btn.isChecked() and names() == "7"
        key(Qt.Key_Escape)
        assert not lib.looking() and now() == "7"
        lib.show_view("one")
        other = TMP / "culling2"
        other.mkdir()
        cv2.imwrite(str(other / "x.jpg"), scene(300, 200, 1))
        lib.open_folder(other)
        wait(lambda: len(lib.view) == 1, "another folder")
        assert not lib.looking(), "another folder starts with its thumbnails"
        assert lib.bottom.height() < 60, "the bar takes one line in a small window"
    finally:
        core.save_state({"library_look": {}, "library_culling": 3})
        w.server.close()
        w.close()
        w.deleteLater()


@check("every name the program uses exists (a button whose code misses one does nothing)")
def _():
    import builtins
    import symtable
    missing, n = [], 0
    for f in sorted([*(PROG / "unveil").glob("*.py"), *(PROG / "engine").glob("*.py")]):
        top = symtable.symtable(f.read_text(encoding="utf-8"), str(f), "exec")
        have = {x.get_name() for x in top.get_symbols() if x.is_assigned() or x.is_imported() or x.is_namespace()} \
            | set(dir(builtins)) | {"__file__", "__path__"}
        todo = [top]
        used = set()
        while todo:
            t = todo.pop()
            todo += t.get_children()
            for x in t.get_symbols():
                if x.is_declared_global() and x.is_assigned():
                    have.add(x.get_name())
                if x.is_global() and x.is_referenced() or t is top and x.is_referenced():
                    used.add((x.get_name(), t.get_name(), t.get_lineno()))
        n += 1
        missing += [f"{f.name}: {name} in {where}, line {line}" for name, where, line in used if name not in have]
    assert n > 50 and not missing, missing


@check("library: Import from card opens its window, and copies the photos that are new (needs Qt)")
def _():
    try:
        from PySide6 import QtCore, QtWidgets
    except ImportError as e:
        raise _Skip(f"not installed here: {e}")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import core, library as LB
    from unveil.app import MainWindow
    card, dest = TMP / "card" / "DCIM", TMP / "card_into"
    (card / "100NCD90").mkdir(parents=True)
    dest.mkdir()
    for i in range(2):
        cv2.imwrite(str(card / "100NCD90" / f"C{i}.jpg"), scene(300, 200, 40 + i))
    old = LB.card_folders, QtWidgets.QMessageBox.question
    before = core.load_state().get("import_dest")
    LB.card_folders = lambda: [card / "100NCD90"]
    QtWidgets.QMessageBox.question = lambda *_a, **_k: QtWidgets.QMessageBox.Yes
    w = MainWindow()
    seen = []

    def answer():
        d = app.activeModalWidget()
        if d is None:
            return
        seen.append(d.windowTitle())
        edit = next(e for e in d.findChildren(QtWidgets.QLineEdit) if e.isEnabled())
        edit.setText(str(dest))
        next(c for c in d.findChildren(QtWidgets.QCheckBox) if "Clean queue" in c.text()).setChecked(False)
        d.accept()
    try:
        w.show()
        w.tabs.setCurrentWidget(w.library)
        QtCore.QTimer.singleShot(200, answer)
        next(b for b in w.library.findChildren(QtWidgets.QPushButton) if b.text().startswith("Import from card")).click()
        assert seen == ["Import from memory card"], seen
        t0 = time.time()
        while len(list(dest.rglob("C*.jpg"))) < 2 or w.library.importing:
            app.processEvents()
            time.sleep(0.01)
            assert time.time() - t0 < 30, "not copied"
    finally:
        LB.card_folders, QtWidgets.QMessageBox.question = old
        core.save_state({"import_dest": before})
        w.server.close()
        w.close()
        w.deleteLater()


@check("library window: lens and filter buttons, sorting, and both with the search, albums and after a crash")
def _():
    try:
        from PySide6 import QtCore, QtTest, QtWidgets
    except ImportError as e:
        raise _Skip(f"not installed here: {e}")
    QTest = QtTest.QTest
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import albums as AL, core, lenses as LN, library as LB, my_lenses as ML
    from unveil.app import MainWindow
    d = TMP / "lensbar"
    d.mkdir()
    fs = [d / f"{n}.jpg" for n in "abcdef"]
    lens = ["Wide 20mm", "Tele 200mm", "", "Wide 20mm", "Tele 200mm", "Wide 20mm"]
    for i, f in enumerate(fs):
        cv2.imwrite(str(f), scene(300, 200, 700 + i))
        LN._META[(str(f), f.stat().st_mtime)] = {"camera": "Cam", "lens": lens[i], "taken": f"2026:01:0{9 - i} 10:00:00"}
    LB.tags().set([fs[0], fs[1]], "720")
    LB.tags().set([fs[3], fs[4]], "590")
    w = MainWindow()

    def wait(done, what=""):
        t0 = time.time()
        while not done() and time.time() - t0 < 30:
            app.processEvents()
            time.sleep(0.01)
        assert done(), what
    try:
        lib = w.library
        bar_ = lib.lens_bar
        w.resize(1100, 760)
        w.show()
        w.tabs.setCurrentWidget(lib)
        w.activateWindow()
        lib.show_box.setCurrentIndex(0)
        lib.sort_by("")
        shown = lambda: "".join(e["path"].stem for e in lib.view)  # noqa: E731
        read = lambda: len(getattr(lib, "entries", [])) == 6 and all("lens" in e for e in lib.entries)  # noqa: E731
        lib.open_folder(d)
        wait(read, "read")
        lib.show_lens_bar(False)
        QTest.keyClick(lib, QtCore.Qt.Key_F, QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier)
        assert bar_.isVisible() and lib.lens_btn.isChecked()
        flt, lns = bar_.buttons["filter"], bar_.buttons["lens"]
        assert [b.text() for b in flt.values()] == ["590nm  2", "720nm  2", "Not tagged  2"], [b.text() for b in flt.values()]
        assert [b.text() for b in lns.values()] == ["Tele 200mm  2", "Wide 20mm  3", "No lens recorded  1"]
        app.processEvents()
        assert all(bar_.rect().contains(b.mapTo(bar_, b.rect().bottomRight())) for b in (*flt.values(), *lns.values())), "out of sight"
        same = lns["wide 20mm"]
        QTest.mouseClick(same, QtCore.Qt.LeftButton)
        assert shown() == "adf" and flt["720"].text() == "720nm  1" and lib.lens_btn.text() == "Lens and filter (1)"
        assert bar_.buttons["lens"]["wide 20mm"] is same, "the button that was clicked was made again"
        flt["720"].click()
        flt["590"].click()
        assert shown() == "ad"
        bar_.modes["filter"].setCurrentIndex(1)
        bar_.modes["filter"].activated.emit(1)
        assert shown() == "f" and flt["720"].font().strikeOut() and not flt[""].font().strikeOut()
        flt[""].click()
        assert not lib.view and "lens and filter buttons" in lib.count_lbl.text(), lib.count_lbl.text()
        bar_.clears["filter"].click()
        assert shown() == "adf" and not bar_.clears["filter"].isVisible()
        bar_.modes["filter"].setCurrentIndex(0)
        bar_.modes["filter"].activated.emit(0)
        lib.search.setText("720")                                 # together with the search
        lib.refresh()
        assert shown() == "a"
        kept = lib.open_work()
        # the order
        lib.search.setText("")
        bar_.clears["lens"].click()
        assert shown() == "abcdef" and lib.open_work() is None
        lib.sort_box.setCurrentIndex(lib.sort_box.findData("taken"))
        lib.sort_box.activated.emit(lib.sort_box.currentIndex())
        assert shown() == "fedcba" and lib.grid.heads[0] == (0, "Sunday 4 January 2026") and len(lib.grid.heads) == 6
        lib.sort_btn.click()
        assert shown() == "abcdef" and core.load_state()["library_sort"] == "taken" and core.load_state()["library_sort_backwards"]
        lib._select_rows([1])
        lib.sort_by("lens")
        assert shown() == "ebdafc" and [e["path"].stem for e in lib._selected()] == ["b"]
        assert lib.grid.heads == [(0, "Tele 200mm"), (2, "Wide 20mm"), (5, "No lens recorded")]
        lib.sort_by("filter")
        assert shown() == "edbafc", shown()
        # opening it again: in order at once, and what is chosen stays chosen
        flt["720"].click()
        old = lib.entries
        lib.load_folder()
        wait(lambda: lib.entries is not old, "again")
        assert all("lens" in e for e in lib.entries) and shown() == "ba", shown()
        # tagging leaves the photos where they are, and the numbers follow
        lib._select_rows([0])
        lib.set_tag("590")
        assert shown() == "ba" and bar_.buttons["filter"]["590"].text() == "590nm  3"
        # a lens set by hand
        s = ML.store()
        s.set([fs[2]], s.put("Soligor 35mm", (35, 35))["id"])
        lib._on_message("lenses_set", [str(fs[2])])
        wait(lambda: "soligor 35mm" in bar_.buttons["lens"], "the lens that was set")
        assert "" not in bar_.buttons["lens"]
        lib.find_keyword("soligor")
        assert shown() == "c" and not bar_.choice, "a search for a keyword looks through all photos"
        lib.search.setText("")
        # an album in its own order, or by name
        id_ = AL.store().create("lens bar", [str(fs[i]) for i in (3, 0, 5)])
        lib.sort_by("")
        lib.open_album(id_)
        wait(lambda: len(lib.entries) == 3 and shown() == "daf", "album")
        assert lib.sort_box.currentText() == "Album order"
        lib.sort_by("name")
        assert shown() == "adf"
        lib.open_folder(d)
        wait(lambda: read() and shown() == "abcdef", "folder")
        assert lib.sort_box.currentText() == "Name"
        # after a crash
        lib.show_lens_bar(False)
        lib.restore_work(json.loads(json.dumps(kept)))
        old = lib.entries
        wait(lambda: lib.entries is not old and read(), "restored")
        wait(lambda: shown() == "a", "restored: " + shown())
        assert bar_.isVisible() and bar_.buttons["lens"]["wide 20mm"].isChecked()
        lib.restore_work({"folder": str(d), "show": "Filter: Super Color 590nm"})        # kept by an older Unveil
        old = lib.entries
        wait(lambda: lib.entries is not old and shown() == "bde", "older: " + shown())
    finally:
        for x in list(ML.store().lenses):
            ML.store().delete(x["id"])
        core.save_state({"library_sort": "", "library_sort_backwards": False, "library_lens_bar": False})
        w.server.close()
        w.close()
        w.deleteLater()


@check("smart albums: rules kept and compared, in words, names, a full disk and a damaged file")
def _():
    from unveil import albums as AL, library_tab as LT, smart_albums as SA
    assert len(SA.SHOW) == len(LT.SHOW) - 1 and LT.SHOW[-1].startswith("Similar"), "the Show list and its keys"
    f, was = TMP / "smart_logic.json", AL._STORE
    AL._STORE = AL.AlbumStore(TMP / "smart_logic_albums.json")
    try:
        s = SA.SmartStore(f)
        rules = {"where": "", "show": "stars3", "search": "  tree   lake ", "names": {"wide": "Wide 20mm", "gone": "x"},
                 "choice": {"filter": {"on": ["720", "nonsense"]}, "lens": {"on": ["wide"], "hide": True}, "date": "2026:12", "off": True}}
        a = s.create(" Winter  trees ", rules)
        assert s.name(a) == "Winter trees" and s.rules(a)["search"] == "tree lake" and s.rules(a)["names"] == {"wide": "Wide 20mm"}
        assert s.rules(a)["choice"]["off"] is False and s.rules(a)["choice"]["filter"]["on"] == ["720"]
        words = SA.in_words(s.rules(a), LT.SHOW)
        assert words == ["Rated 3+ stars", "Filter: 720nm", "Lens, all except: Wide 20mm", "Taken: December 2026", "Search: tree lake"], words
        assert SA.same(rules, s.rules(a)) and not SA.same(rules, dict(rules, show="")) and SA.same({}, {"choice": {}})
        AL.store().create("Best")
        for bad in ("", "WINTER trees", "best"):
            try:
                s.create(bad, {})
                assert False, f"{bad!r} was allowed"
            except ValueError:
                pass
        s.change(a, "winter Trees", {"search": "x"})
        assert SA.SmartStore(f).all() == [(a, "winter Trees")] and SA.SmartStore(f).rules(a)["search"] == "x"
        real = SA.write_json

        def full(*_a, **_k):
            raise OSError(28, "No space left on device")
        SA.write_json = full
        try:
            for change in (lambda: s.create("n", {}), lambda: s.delete(a), lambda: s.change(a, "n")):
                try:
                    change()
                    assert False, "a failed save wasn't reported"
                except OSError:
                    pass
        finally:
            SA.write_json = real
        assert s.all() == [(a, "winter Trees")]
        s.delete(a)
        assert not s.all() and not SA.SmartStore(f).all()
        f.write_text(json.dumps({"albums": [1, {"id": "x", "name": "no"}, {"id": "smart-1", "name": 3, "rules": [2]},
                                            {"id": "smart-2", "name": "b", "rules": {"show": 5, "search": None, "choice": "?", "names": 1}}]}))
        s = SA.SmartStore(f)
        assert s.all() == [("smart-2", "b"), ("smart-1", "Smart album")] and SA.same(s.rules("smart-1"), {}) and SA.same(s.rules("smart-2"), {})
    finally:
        AL._STORE = was


@check("stacks: made, merged, taken apart, renamed, bursts by time, and where they are shown")
def _():
    from unveil import albums as AL, rename as RN, stacks as ST
    f = TMP / "stacks_logic.json"
    p = lambda *n: [str(TMP / "stk" / x) for x in n]  # noqa: E731
    s = ST.StackStore(f)
    assert s.make([p("a.NEF", "a.jpg")]) == [] and not f.exists(), "a RAW and its JPEG are one photo"
    a, b = s.make([p("a.NEF", "a.jpg", "b.jpg", "b.jpg"), p("c.jpg", "d.jpg", "e.jpg")])
    k = lambda x: AL.key(p(x)[0])  # noqa: E731
    assert s.files(a) == p("a.NEF", "a.jpg", "b.jpg") and s.place(k("a.jpg"), k("a.NEF")) == (a, 0) and s.place(k("zz.jpg")) is None
    c, = s.make([p("b.jpg", "c.jpg")])                            # they leave the stacks they were in
    assert s.files(a) == [] and s.files(b) == p("d.jpg", "e.jpg") and s.files(c) == p("b.jpg", "c.jpg"), "one photo left is no stack"
    s.put_on_top(p("e.jpg"))
    assert s.files(b) == p("e.jpg", "d.jpg")
    was, ST._STORE = ST._STORE, s
    try:
        RN.follow({p("e.jpg")[0]: p("d.jpg")[0], p("d.jpg")[0]: p("e.jpg")[0], p("b.jpg")[0]: p("new.jpg")[0]})     # two swapped names
    finally:
        ST._STORE = was
    assert s.files(b) == p("d.jpg", "e.jpg") and s.files(c) == p("new.jpg", "c.jpg") and ST.StackStore(f).files(c) == s.files(c)
    kept = s.kept()
    s.take_out(p("c.jpg"))
    assert len(s) == 1 and s.of(p("new.jpg")[0]) is None
    s.put_back(kept)
    assert ST.StackStore(f).files(c) == p("new.jpg", "c.jpg")
    f.write_text(json.dumps({"stacks": [1, {"id": "x"}, {"id": "y", "photos": ["a", "b", 3]}, {"id": "z", "photos": ["b", "c"]}]}))
    s = ST.StackStore(f)
    assert s.files("y") == ["a", "b"] and s.files("z") == [], "a photo is in one stack only"
    # bursts: by folder and camera, over midnight, and nothing for photos that don't say when they were taken
    t = lambda x: "2026:12:31 " + x  # noqa: E731
    photos = [("a", t("10:00:00"), 1), ("c", t("10:00:03"), 1), ("b", t("10:00:02"), 1), ("other", t("10:00:01"), 2), ("late", t("10:00:10"), 1),
              ("m", t("23:59:59"), 1), ("n", "2027:01:01 00:00:00", 1), ("x", "", 1), ("y", "", 1), ("z", "2026:99:99 10:00:00", 1)]
    assert ST.bursts(photos) == [["a", "b", "c"], ["m", "n"]] and ST.bursts(photos, 10)[0] == ["a", "b", "c", "late"] and ST.bursts([]) == []
    # shown: at the top photo's place, in the stack's own order
    es = {x: {"n": x} for x in "abcdef"}
    where = {"b": ("s", 1), "d": ("s", 0), "f": ("s", 2), "e": ("t", 0)}

    def see(some, open_=()):
        rows, hidden, starts, _tops = ST.fold([es[x] for x in some], lambda e: where.get(e["n"]), open_)
        return "".join(e["n"] for e in rows), hidden, starts
    assert see("abcdef") == ("acde", 2, [0, 1, 2, 3]) and es["d"]["stack"] == {"id": "s", "n": 3, "at": 0, "open": False} and es["e"]["stack"] is None
    assert see("abcdef", {"s"}) == ("acdbfe", 0, [0, 1, 2, 5]) and es["f"]["stack"]["at"] == 2
    assert see("abcf") == ("abc", 1, [0, 1, 2]), "the top one is filtered out"
    assert see("abc") == ("abc", 0, [0, 1, 2]) and es["b"]["stack"] is None


@check("library window: smart albums fill themselves and give the filters back; stacks by mouse, keys and menu (needs Qt)")
def _():
    try:
        from PySide6 import QtCore, QtTest, QtWidgets
    except ImportError as e:
        raise _Skip(f"not installed here: {e}")
    QTest, Qt = QtTest.QTest, QtCore.Qt
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import albums as AL, core, lenses as LN, library as LB, library_tab as LT, smart_albums as SA, stacks as ST
    from unveil.app import MainWindow
    d = TMP / "smartlib"
    for sub in ("one", "two"):
        (d / sub).mkdir(parents=True)
    fs = [d / ("one" if i < 4 else "two") / f"{n}.jpg" for i, n in enumerate("abcdef")]
    when = ["10:00:00", "10:00:01", "10:00:02", "11:00:00", "10:00:00", "10:00:01"]
    for f, t in zip(fs, when):
        cv2.imwrite(str(f), scene(300, 200, 900 + len(t) + ord(f.stem)))
        LN._META[(str(f), f.stat().st_mtime)] = {"camera": "Cam", "lens": "Wide 20mm", "taken": f"2026:01:05 {t}"}
    LB.tags().set([fs[0], fs[4]], "720")
    AL._STORE = SA._STORE = ST._STORE = None
    question, real = QtWidgets.QMessageBox.question, LT.SmartDialog.exec
    QtWidgets.QMessageBox.question = staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Yes)
    w, typed = MainWindow(), []

    def fill_in(dialog):
        name, where = typed.pop(0)
        dialog.name.setText(name)
        dialog.where.setCurrentIndex(dialog.where.findData(where))
        dialog.accept()
        return dialog.result()
    LT.SmartDialog.exec = fill_in

    def wait(done, what=""):
        t0 = time.time()
        while not done() and time.time() - t0 < 30:
            app.processEvents()
            time.sleep(0.01)
        assert done(), what
    try:
        lib = w.library
        bar_ = lib.lens_bar
        w.resize(1100, 760)
        w.show()
        w.tabs.setCurrentWidget(lib)
        lib.show_box.setCurrentIndex(0)
        lib.search.clear()
        lib.sort_by("")
        lib.set_roots([str(d)])
        shown = lambda: "".join(e["path"].stem for e in lib.view)  # noqa: E731
        opened = lambda n: lambda: len(getattr(lib, "entries", [])) == n and all("lens" in e for e in lib.entries) and "Reading" not in lib.count_lbl.text()  # noqa: E731,E501
        row = lambda name: next((it for it in map(lib.albums.tree.topLevelItem, range(lib.albums.tree.topLevelItemCount())) if it.text(0) == name), None)  # noqa: E731,E501
        lib.open_folder(d / "one")
        wait(opened(4), "read")
        lib.show_lens_bar(True)
        assert not bar_.save_btn.isVisibleTo(bar_)
        bar_.buttons["filter"]["720"].click()
        assert shown() == "a" and bar_.save_btn.isVisibleTo(bar_) and not bar_.keep_btn.isVisibleTo(bar_)
        # made from the buttons; it looks in every folder
        typed[:] = [("Deep red", "")]
        bar_.save_btn.click()
        wait(opened(6), "smart album")
        red = SA.store().find("deep red")
        assert shown() == "ae" and lib.smart() == red and lib.folder is None and row("Deep red").text(1) == "2" and not lib._changed()
        assert not lib.unalbum_btn.isEnabled() and lib.sort_box.itemText(0) == "Name" and lib.open_work() is None
        # a photo that is tagged joins at the next look
        LB.tags().set([fs[1]], "720")
        lib._refresh_now()
        wait(lambda: shown() == "abe", "joined: " + shown())
        assert row("Deep red").text(1) == "3"
        # other filters: offered to be saved, or forgotten when it is clicked again
        lib.search.setText("two")
        lib.refresh()
        assert shown() == "e" and "own filters" in lib.count_lbl.text() and bar_.keep_btn.isVisibleTo(bar_), (shown(), lib.count_lbl.text())
        assert lib.open_work()["album"] == red
        lib.open_album(red)
        wait(lambda: shown() == "abe", "its own filters")
        assert not lib.search.text() and not bar_.keep_btn.isVisibleTo(bar_)
        bar_.buttons["filter"][""].click()
        bar_.keep_btn.click()
        assert SA.store().rules(red)["choice"]["filter"]["on"] == ["", "720"] and not lib._changed() and row("Deep red").text(1) == "6"
        bar_.buttons["filter"][""].click()
        bar_.keep_btn.click()
        # one folder only, by its menu
        typed[:] = [("Deep red two", str(d / "two"))]
        lib.folder = d / "two"                                      # (what the window offers besides the whole Library)
        try:
            lib.change_smart(red)
        finally:
            lib.folder = None
        wait(opened(2), "one folder")
        assert shown() == "e" and row("Deep red two")
        # nothing can be put in, or taken out by hand
        lib._select_rows([0])
        lib.remove_from_album()
        assert SA.store().has(red) and shown() == "e"
        into = QtWidgets.QMenu(lib)
        assert "Deep red two" not in [a.text() for a in lib._fill_album_menu(into).actions()]
        # the folder is shown as it was before
        lib.open_folder(d / "one")
        wait(opened(4), "folder")
        assert shown() == "ab" and lib.lens_btn.text() == "Lens and filter (1)", shown()      # (b has the tag now)
        bar_.clears["filter"].click()
        lib.albums._menu(lib.albums.tree.visualItemRect(row("Deep red two")).center())
        next(a for a in lib.albums.menu.actions() if a.text().startswith("Use its filters")).trigger()
        lib.albums.menu.close()
        assert shown() == "ab" and lib.folder == d / "one"
        bar_.clears["filter"].click()
        # a folder that isn't there is said
        SA.store().change(red, rules={"where": str(d / "gone")})
        lib.open_album(red)
        wait(lambda: lib.entries == [] and "can't be found" in lib.count_lbl.text(), lib.count_lbl.text())
        # it opens again after a restart, and is deleted without touching a photo
        SA.store().change(red, rules={"search": "two"})
        SA._STORE = None
        w2 = MainWindow()
        try:
            w2.library.set_roots([str(d)])
            w2.library.open_album(red)
            wait(lambda: "".join(e["path"].stem for e in w2.library.view) == "ef", "restart")
        finally:
            w2.server.close()
            w2.close()
            w2.deleteLater()
        lib.open_album(red)
        wait(lambda: shown() == "ef", "search by folder")
        lib.delete_album(red)
        assert row("Deep red two") is None and not lib.entries and not lib.search.text() and all(f.is_file() for f in fs)

        # ---- stacks
        lib.open_folder(d / "one")
        wait(opened(4), "folder again")
        lib.stack_bursts()
        wait(lambda: not lib.bursting, "bursts")
        assert shown() == "ad" and "2 more in closed stacks" in lib.count_lbl.text() and "1 stack of 3" in lib.stack_lbl.text()
        g, vp = lib.grid, lib.grid.viewport()
        click = lambda r: QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, g._badge(g.visualRect(g.model().index(r, 0)), lib.view[r]).center())  # noqa: E731,E501
        click(0)
        assert shown() == "abcd" and [e["path"].stem for e in lib._selected()] == ["a"]
        # the top one is rated only; another one goes on top
        lib._select_rows([2])
        lib.stack_top()
        assert shown() == "cabd" and [e["path"].stem for e in lib._selected()] == ["c"]
        w.activateWindow()
        g.setFocus()
        app.processEvents()
        QTest.keyClick(g, Qt.Key_S)
        assert shown() == "cd" and [e["path"].stem for e in lib._selected()] == ["c"]
        lib.rate(4)
        assert LB.read_sidecar(fs[2])[0] == 4 and not LB.read_sidecar(fs[0])[0]
        # by rating the stack is where its top photo is, under one heading
        lib.sort_by("rating")
        QTest.keyClick(g, Qt.Key_S, Qt.ShiftModifier)
        assert shown() == "cabd" and [r for r, _t in g.heads] == [0, 3], g.heads
        lib.sort_by("")
        # off in the View menu, and on again
        lib.set_look("stacks", False)
        assert shown() == "abcd" and not any(e["stack"] for e in lib.view)
        lib.set_look("stacks", True)
        # one leaves, all are selected, apart, and back
        lib._select_rows([2])
        lib.unstack()
        assert ST.store().of(fs[1]) is None and len(ST.store()) == 1 and shown() == "bcad" and lib.view[1]["stack"]["n"] == 2
        lib.toggle_stacks()
        lib._select_rows([next(i for i, e in enumerate(lib.view) if e["stack"])])
        lib.select_stack()
        assert {e["path"].stem for e in lib._selected()} == {"a", "c"}
        lib.unstack()
        assert not len(ST.store()) and shown() == "abcd"
        lib.undo_stacks()
        lib.undo_stacks()
        assert ST.store().files(ST.store().of(fs[0])) == [str(fs[i]) for i in (2, 0, 1)]
        # a closed stack joins a new one with all its photos; the large photo goes past it in one step
        lib.open_stacks.clear()
        lib.refresh()
        lib.grid.selectAll()
        QTest.keyClick(g, Qt.Key_G, Qt.ControlModifier)
        assert len(lib.view) == 1 and lib.view[0]["stack"]["n"] == 4
        lib.show_view("one")
        lib.toggle_selected_stacks()
        assert len(lib.look_page.photos) == 4
        lib.show_view("grid")
        # renamed photos stay in it, and the order to undo by old names is gone
        new = fs[0].with_name("z.jpg")
        fs[0].rename(new)
        from unveil import rename as RN
        RN.follow({str(fs[0]): str(new)})
        lib._renamed({str(fs[0]): str(new)})
        assert ST.store().of(new) and not lib._stack_undo
        wait(lambda: "Reading" not in lib.count_lbl.text() and any(e["path"] == new and e["stack"] for e in lib.view), "renamed")
        # a set of similar photos
        lib.sim_groups = [[{"path": new}, {"path": fs[3]}]]
        lib.stack_similar()
        assert ST.store().files(ST.store().of(new)) == [str(new), str(fs[3])]
    finally:
        QtWidgets.QMessageBox.question, LT.SmartDialog.exec = question, real
        core.save_state({"library_album": "", "library_lens_bar": False, "library_sort": "", "library_look": dict(LT.LOOK)})
        ST.store().put_back({})
        AL._STORE = SA._STORE = ST._STORE = None
        w.server.close()
        w.close()
        w.deleteLater()
        app.processEvents()


@check("filmstrip: follows the Library's order, filters and albums, else the folder; decodes the next photo; size, hiding")
def _():
    try:
        from PySide6 import QtCore, QtTest, QtWidgets
    except ImportError as e:
        raise _Skip(f"not installed here: {e}")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import albums as AL, core, filmstrip as FS, library as LB
    from unveil.app import MainWindow
    d, other = TMP / "film", TMP / "film2"
    fs = [d / f"{n}.jpg" for n in "abcde"]
    for i, f in enumerate([*fs, other / "x.jpg", other / "y.jpg"]):
        f.parent.mkdir(exist_ok=True)
        cv2.imwrite(str(f), scene(300, 200, 800 + i))
    LB.tags().set(fs[:3], "720")
    LB.write_sidecar(fs[2], rating=4)
    LB.write_sidecar(other / "y.jpg", rating=-1)
    w = MainWindow()

    def wait(done, what=""):
        t0 = time.time()
        while not done() and time.time() - t0 < 30:
            app.processEvents()
            time.sleep(0.01)
        assert done(), what
    try:
        lib, dv, film = w.library, w.develop, w.develop.film
        w.resize(1100, 760)
        w.show()
        shown = lambda: "".join(Path(e["path"]).stem for e in film.entries())  # noqa: E731
        opened = lambda f: wait(lambda: not dv.loading and dv.src is not None and dv.src_info["path"] == str(f), f"open {f}")  # noqa: E731
        lib.show_box.setCurrentIndex(0)
        lib.sort_by("")
        lib.open_folder(d)
        wait(lambda: len(getattr(lib, "entries", [])) == 5 and "lens" in lib.entries[-1], "read")
        lib.sort_by("rating")
        ahead = []
        dv.prefetch = lambda p: ahead.append(Path(p).stem)
        w.open_in_develop(str(fs[0]))
        opened(fs[0])
        assert shown() == "cabde" and film._index() == 1, shown()
        assert film.title.text() == "film, by rating" and film.count.text() == "2 of 5"
        assert [e["rating"] for e in film.entries()][0] == 4 and film.entries()[0]["tag"] == "720"
        wait(lambda: ahead == ["b"], "the next one")
        dv.setFocus()
        QtTest.QTest.keyClick(dv, QtCore.Qt.Key_Left)
        opened(fs[2])
        wait(lambda: ahead[1:] == ["a"], "the way back, but nothing is before the first")
        assert not film.prev_btn.isEnabled() and film.next_btn.isEnabled()
        wait(lambda: all(e["path"] in film.thumbs for e in film.entries()), "pictures")
        assert not film.list.grab().toImage().isNull()
        # the Library shows less, then the open photo isn't among them
        lib.lens_bar.choice.on["filter"] = {"720"}
        lib.refresh()
        wait(lambda: shown() == "cab", "filtered")
        assert "3 of 5 photos shown in the Library" in film.title.text() and film._index() == 0
        lib.lens_bar.choice.hide["filter"] = True
        lib.refresh()
        wait(lambda: shown() == "de", "without it")
        assert film._index() == -1 and film.count.text() == "2 photos" and film.next_btn.isEnabled()
        film.step(1)
        opened(fs[3])
        lib.lens_bar.choice.clear()
        lib.lens_bar.choice.hide["filter"] = False
        lib.sort_by("")
        # an edit and a tag show at once
        wait(lambda: shown() == "abcde", "all")
        dv._slider_moved("hue", 20, False)
        dv.flush_settings()
        wait(lambda: film.entries()[3]["edited"], "edited")
        lib._select_rows([4])
        lib.set_tag("590")
        wait(lambda: film.entries()[4]["tag"] == "590", "tagged")
        # an album, in its own order
        lib.open_album(AL.store().create("film", [str(fs[4]), str(fs[3])]))
        wait(lambda: shown() == "ed", "album")
        assert film.title.text() == "film"
        # a photo from elsewhere: its folder, with the stars that are read after it
        dv.load(other / "x.jpg")
        opened(other / "x.jpg")
        wait(lambda: shown() == "xy" and film.entries()[1]["rating"] == -1, "folder")
        lib.refresh()
        app.processEvents()
        QtTest.QTest.qWait(250)
        assert shown() == "xy", "the Library's album took its place"
        # size and hiding
        film._drag(500)
        film._keep_height()
        assert film.list.height() == FS.HIGHEST and core.load_state()["filmstrip_height"] == FS.HIGHEST
        film._drag(-500)
        film._keep_height()
        assert film.list.height() == FS.LOWEST
        dv.setFocus()
        QtTest.QTest.keyClick(dv, QtCore.Qt.Key_F6)
        wait(lambda: film.height() < 40, "smaller")
        assert film.row.isHidden() and core.load_state()["filmstrip_open"] is False
        film.toggle()
        assert not film.row.isHidden()
        # thousands of photos
        many = [dict(film.entries()[0], path=f"/m/{i}.jpg", key=f"/m/{i}.jpg") for i in range(20000)]
        t0 = time.time()
        film._fill(many, "many")
        film.current = film.list.current = "/m/19999.jpg"
        film._show_current()
        film._want_visible()
        assert time.time() - t0 < 1.5, f"{time.time() - t0:.1f} s for 20000 photos"
        assert "/m/19999.jpg" in film.loader.pending and "/m/5.jpg" not in film.loader.pending
    finally:
        core.save_state({"library_sort": "", "filmstrip_height": FS.USUAL, "filmstrip_open": True})
        w.server.close()
        w.close()
        w.deleteLater()


@check("Edit files: from the PC to the phone and back, nothing lost, and what can't be done is said")
def _():
    import zipfile
    from unveil import develop_store as DS, edit_copy as EC, edit_file as EF, edit_history as EH, library as LB, smart_masks as SM
    P = _phone_app()
    d = TMP / "editfile"
    d.mkdir()
    src = _phone_raw(d / "4E2A0001.dng", 11)
    there = d / "on the phone" / "IMG-7.dng"                          # the same photo under another name
    there.parent.mkdir()
    shutil.copy(src, there)
    data = SM.S.encode(np.tile(np.linspace(0, 1, 620, dtype=np.float32), (400, 1)))
    mask = SM.take(hashlib.sha256(data).hexdigest()[:20], data)
    own_wb = LB.filter_wb().add("Test camera", "590", [2.5, 1.0, 1.7])
    try:
        pc = EC.fresh(src, "590")
        pc.update(look="My look: Evening", raw_wb=own_wb, engine="Darktable", highlights="Rebuild", action_label="Faux",
                  steps=[{"op": "invert", "enabled": False, "supported": True}])
        pc["params"].update(hue=40, exposure=0.5, nr_method="nind", lens_on=True, teq=[0.5] + [0.0] * 6, hdr=True, crop=[0.1, 0.1, 0.9, 0.8],
                            spots=[{"x": 50, "y": 60, "r": 9, "sx": 90, "sy": 60, "kind": "heal"}], spots_ref=[620, 400],
                            local=[{"name": "Sky 1", "on": True, "invert": False, "opacity": 80, "mask_blur": 0, "exposure": -1.0,
                                    "glitter": 3, "shapes": [{"type": "smart", "kind": "clouds", "mask": mask, "size": [620, 400]}]}])
        # a setting this Unveil doesn't know, from a newer one
        pc["kept"] = {"params": {"sparkle": 7}}
        DS.put(src, pc)
        box = d / "to phone.unveil"
        EF.write(box, EF.from_pc([(src, "590", DS.get(src))]), "pc")
        with zipfile.ZipFile(box) as z:
            assert sorted(z.namelist()) == ["edits.json", f"masks/{mask}.png"]
            text = z.read("edits.json").decode()
            assert str(d) not in text and "brightness" not in text, "no folders, and only what isn't as usual"
        # the phone has neither the mask nor the white balance
        (SM.folder() / f"{mask}.png").unlink()
        SM.S._masks.clear()
        gains = core.RAW_WB_CHOICES.pop(own_wb)
        LB._FILTER_WB.saved = []
        phone = P.Phone(d / "app")
        got = json.loads(phone.take_edits(str(box)))
        assert "id" not in got and got["file"]["count"] == 1 and not got["file"]["mine"] and not got["file"]["replaced"]
        said = got["file"]["cant"]
        for word in ("Darktable", "AI noise", "lens correction", "HDR", "newer Unveil"):
            assert word in said, (word, said)
        assert got["file"]["fixed"] == "tone equalizer"
        st = json.loads(phone.open(there, "IMG-7.dng"))
        e = phone.edit
        assert st["edited"] and st["filter"] == "590" and st["white_balance"] == own_wb and st["cleaning"] == "High quality"
        assert core.RAW_WB_CHOICES[own_wb] == gains and (SM.folder() / f"{mask}.png").read_bytes() == data
        assert e["params"]["hue"] == 40 and len(st["spots"]) == 1 and st["masks"][0]["smart"] == [dict(kind="clouds", at=0, missing=False, points=[])]
        assert phone.preview() and "sparkle" not in e["params"]
        # changed on the phone, and back: the PC gets the change and has all its own things still
        phone.slide("contrast", 20)
        phone.close()
        phone.open(there, "IMG-7.dng")
        back = d / "back.unveil"
        assert json.loads(phone.write_edits(str(back)))["count"] == 1
        b = EF.read(back)
        found = EF.find_photos(b.edits, [d / "nothing.dng", src])
        assert [(Path(f), sure) for _e, f, sure in found] == [(src, True)]
        res = EF.give(b, [(e, f) for e, f, _s in found])
        assert not res["failed"] and len(res["done"]) == 1, res
        want = json.loads(json.dumps(pc))
        want["params"]["contrast"] = 20
        now = EC._core(DS.get(src))
        assert EH.same_edit(now, want), {k: (now.get(k), want.get(k)) for k in {*now, *want} if now.get(k) != want.get(k)}
        assert LB.tags().get(src) == "590"
        assert EF.differs(b.edits[0]["edit"], False, "9.9")[0] == ["settings of a newer Unveil (9.9)"]
        # the edit before is in the photo's history, and Undo brings it back; a second time there is nothing to do
        h = EH.read(src)
        assert [s.what for s in h["steps"]] == ["Edit so far", "Edit from the phone"] and EH.same_edit(h["steps"][0], pc)
        assert EF.give(b, [(b.edits[0], src)])["same"] == 1
        back_, kept = EC.take_back(res["done"])
        assert not kept and EH.same_edit(EC._core(DS.get(src)), pc)
        # cleaning switched off on the phone: the PC says so, and it is still off when it comes back
        phone.clean("Off")
        phone.write_edits(str(back))
        b = EF.read(back)
        assert any("no cleaning" in w for w in EF.differs(b.edits[0]["edit"], False)[0])
        s = EF.for_pc(b, b.edits[0], src)
        assert s["kept"]["top"]["cleaning"] == "Off" and EF.cleaning_of(dict(s, params=dict(s["params"], nr_method="standard"))) == "Off"
        phone.clean("Standard")
        # the photo is open and gets an edit: one step to undo
        EF.write(box, EF.from_pc([(src, "", dict(pc, params=dict(pc["params"], hue=-25)))]), "pc")
        n = len(phone.history)
        got = json.loads(phone.take_edits(str(box)))
        assert got["file"]["mine"] and got["values"]["hue"] == -25 and len(phone.history) == n + 1
        assert json.loads(phone.step(-1))["values"]["hue"] == 40
        # an edit made on the phone that is replaced while its photo is closed can still be undone there
        phone.close()
        got = json.loads(phone.take_edits(str(box)))
        assert got["file"]["replaced"] == 1
        st = json.loads(phone.open(there))
        assert st["values"]["hue"] == -25 and st["undo"] and json.loads(phone.step(-1))["values"]["hue"] == 40
        # for another photo: it waits for that one, unless it is wanted here
        other = _phone_raw(d / "4E2A0002.dng", 12)
        json.loads(phone.open(other))
        got = json.loads(phone.take_edits(str(box)))
        assert "id" not in got and not got["file"]["mine"] and not phone._changed()
        got = json.loads(phone.take_edits(str(box), True))
        assert got["file"]["mine"] and got["values"]["hue"] == -25
        # all of the phone's edits in one file; a photo without changes isn't in it
        phone.close()
        phone.open(_phone_raw(d / "4E2A0003.dng", 13))
        phone.slide("hue", 10)
        phone.reset()
        phone.close()
        assert json.loads(phone.write_edits(str(back), True))["count"] == 2
        # the name alone isn't enough to be sure
        same_name = d / "elsewhere" / "4E2A0002.dng"
        same_name.parent.mkdir()
        same_name.write_bytes(b"another photo")
        b = EF.read(back)
        e = next(x for x in b.edits if x["photo"]["name"] == "4E2A0002.dng")
        assert EF.find_photos([e], [same_name]) == [(e, str(same_name), False)]
        assert EF.find_photos([e], [same_name], lambda: [other]) == [(e, str(other), True)]
    finally:
        DS.forget(src)
        LB.tags().set([src], "")
        LB._FILTER_WB = None
        (core.data_dir() / "filter_wb.json").unlink(missing_ok=True)
        core.RAW_WB_CHOICES.pop(own_wb, None)


@check("Edit files: damaged, changed and newer files are refused or left out, and can't write anywhere else")
def _():
    import zipfile
    from unveil import edit_file as EF, smart_masks as SM
    f = TMP / "bad.unveil"
    good = {"photo": {"id": "a" * 32, "name": "a.cr3", "size": 5}, "edit": {"params": {"hue": 5}, "steps": []}, "when": ""}

    def made(edits, kind=1, more=()):
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("edits.json", json.dumps({"unveil_edits": kind, "version": "1.51.0", "from": "phone", "edits": edits}))
            for name, data in more:
                z.writestr(name, data)
        return f

    def refused(word):
        try:
            EF.read(f)
        except ValueError as e:
            assert word in str(e), e
        else:
            raise AssertionError(f"not refused: {word}")
    f.write_bytes(b"hello")
    refused("isn't an edit file")
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("letter.txt", "hello")
    refused("isn't an edit file")
    made([good], 2)
    refused("newer Unveil")
    made([])
    refused("no edit")
    def bad(**k):
        e = json.loads(json.dumps(good))
        for a, v in k.items():
            (e["photo"] if a in ("id", "name") else e["edit"]).update({a: v})
        return e
    wrong = [bad(id="../../../evil"), bad(params={"hue": "red"}), bad(params={"hue": float("nan")}), bad(params={"local": [{"shapes": [{}]}]}),
             bad(params=None), bad(steps={}), bad(raw_wb_gains="1,2"), {"photo": {}}, 5]
    data = SM.S.encode(np.ones((40, 60), np.float32))
    name = hashlib.sha256(data).hexdigest()[:20]
    made(wrong + [good], more=[(f"masks/{name}.png", data), (f"masks/{'b' * 20}.png", data), ("../out.png", data), ("masks/../../x.png", data)])
    box = EF.read(f)
    assert box.bad == len(wrong) and len(box.edits) == 1 and list(box.masks) == [name], (box.bad, list(box.masks))
    # a file that couldn't be written completely leaves the old one
    before, real = f.read_bytes(), zipfile.ZipFile.writestr
    zipfile.ZipFile.writestr = lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
    try:
        EF.write(f, [good], "pc")
        raise AssertionError("no error")
    except OSError:
        pass
    finally:
        zipfile.ZipFile.writestr = real
    assert f.read_bytes() == before and not f.with_name(f.name + ".tmp").exists()


@check("Library and Develop: save an edit file, open one from the phone, questions, undo (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import core, develop_store as DS, edit_file as EF, library as LB
    from unveil.app import MainWindow

    def wait(cond, secs=30):
        t = time.time()
        while time.time() - t < secs:
            app.processEvents()
            if cond():
                return
            time.sleep(0.01)
        raise AssertionError("timed out")
    d = TMP / "editfileui"
    d.mkdir()
    files = [d / f"DSC_{1900 + i}.png" for i in range(3)]
    for i, f in enumerate(files):
        cv2.imwrite(str(f), cv2.cvtColor(scene(300, 200, 190 + i), cv2.COLOR_RGB2BGR))
    box = d / "mine.unveil"
    w = MainWindow()
    lib, dv, work = w.library, w.develop, w.library.edit_files
    asked, told, answers = [], [], []
    FD, MB = QtWidgets.QFileDialog, QtWidgets.QMessageBox
    real = FD.getSaveFileName, FD.getOpenFileName, MB.information
    FD.getSaveFileName = staticmethod(lambda *a, **k: (asked.append(a[2]), (str(box)[:-7], ""))[1])
    FD.getOpenFileName = staticmethod(lambda *a, **k: (str(box), ""))
    MB.information = staticmethod(lambda _p, _t, text: told.append(text))
    work._ask = lambda title, text, yes, no="": (asked.append(text), answers.pop(0))[1]
    idle = lambda: not work.busy and not dv.loading
    try:
        w.show()
        lib.open_folder(d)
        wait(lambda: len(getattr(lib, "entries", [])) == 3)

        def select(*names):
            lib.grid.clearSelection()
            for i in range(lib.grid.count()):
                it = lib.grid.item(i)
                it.setSelected(Path(lib._entry(it)["path"]) in names)
        select(files[0])
        work.save_selected()
        assert not asked and not box.exists(), "nothing to save yet"
        for i in (0, 1):
            dv.load(files[i])
            wait(lambda: not dv.loading and dv.src is not None and str(dv._settings_path) == str(files[i]))
            dv._slider_moved("hue", 30 + i, False)
            dv._commit_edit()
        select(*files)
        work.save_selected()
        wait(idle)
        assert asked[-1].endswith("Edits of 2 photos.unveil") and len(EF.read(box).edits) == 2
        # as it would come back from the phone: both changed, and one of a photo that isn't here
        edits = EF.read(box).edits
        for e in edits:
            e["edit"]["params"]["contrast"] = 15
        gone = json.loads(json.dumps(edits[0]))
        gone["photo"] = {"id": "c" * 32, "name": "DSC_7777.NEF", "size": 9}
        EF.write(box, edits + [gone], "phone")
        # the open photo isn't asked about: there it is a step to undo
        answers[:] = [False]
        w.tabs.setCurrentWidget(dv)
        work.open()
        wait(idle)
        assert files[0].name in asked[-1] and files[1].name not in asked[-1], asked
        assert dv.params["contrast"] == 15 and DS.get(files[1])["params"]["contrast"] == 15 and DS.get(files[0])["params"]["contrast"] == 0
        assert "DSC_7777.NEF" in told[-1] and "1 photo got its edit" in told[-1], told
        dv.undo()
        assert dv.params["contrast"] == 0 and dv.params["hue"] == 31
        dv.redo()
        dv.flush_settings()
        answers[:] = [True]
        work.open()
        wait(idle)
        assert DS.get(files[0])["params"]["contrast"] == 15
        assert lib.unpaste_btn.text() == "Undo edit file" and not lib.unpaste_btn.isHidden()
        lib.undo_paste()
        assert DS.get(files[0])["params"]["contrast"] == 0 and DS.get(files[0])["params"]["hue"] == 30
        # made for another photo: only after asking
        EF.write(box, [gone], "phone")
        answers[:] = [None]
        was = dv._snapshot()
        work.open()
        wait(idle)
        assert "DSC_7777.NEF" in asked[-1] and DS.same(was, dv._snapshot())
        gone["edit"]["params"]["hue"] = -40
        gone["edit"]["params"]["sparkle"] = 1
        gone["edit"]["filter"] = "590"
        EF.write(box, [gone], "phone")
        answers[:] = [True]
        work.open()
        wait(idle)
        assert dv.params["hue"] == -40 and "newer Unveil" in told[-1], told[-1]
        assert dv.filter_box.currentData() == "590" and LB.tags().get(files[1]) == "590"
        # what has no use here stays with the edit, also when it is changed here, and goes out again
        dv._slider_moved("hue", -41, False)
        dv.flush_settings()
        assert DS.get(files[1])["kept"] == {"params": {"sparkle": 1}}
        work.save_open()
        wait(idle)
        assert EF.read(box).edits[0]["edit"]["params"]["sparkle"] == 1 and asked[-1].endswith("DSC_1901.unveil")
        # another photo starts without it
        dv.load(files[2])
        wait(lambda: not dv.loading and str(dv._settings_path) == str(files[2]))
        assert dv.kept is None
        # no edit file
        box.write_bytes(b"hello")
        work.open(box)
        wait(idle)
        assert "isn't an edit file" in dv.toast.text.text().replace("This", "this"), dv.toast.text.text()
    finally:
        FD.getSaveFileName, FD.getOpenFileName, MB.information = (staticmethod(x) for x in real)
        for f in files:
            DS.forget(f)
        LB.tags().set(files, "")
        w.server.close()
        w.deleteLater()
        app.processEvents()


@check("Android signing key: the locked key opens with its password only, and another key is refused")
def _():
    script, d = HERE.parent / "android" / "signing" / "key.sh", TMP / "signing"
    if os.name == "nt" or not script.is_file() or not all(map(shutil.which, ("bash", "openssl", "keytool"))):
        raise _Skip("needs the android folder, bash, openssl and keytool")
    d.mkdir()
    subprocess.run(["keytool", "-genkeypair", "-keystore", "key", "-storepass", "android", "-keypass", "android", "-alias",
                    "androiddebugkey", "-dname", "CN=test", "-keyalg", "RSA", "-keysize", "2048"], cwd=d, check=True, capture_output=True)
    shown = subprocess.run(["keytool", "-exportcert", "-keystore", "key", "-storepass", "android", "-alias", "androiddebugkey"],
                           cwd=d, check=True, capture_output=True).stdout
    long = "a1B2" * 10

    def run(*a, password=long, ours=hashlib.sha256(shown).hexdigest()):
        r = subprocess.run(["bash", str(script), *a], cwd=d, capture_output=True, text=True,
                           env=dict(os.environ, UNVEIL_KEY_PASSWORD=password, UNVEIL_KEY_SHA256=ours))
        assert long not in r.stdout + r.stderr
        return r.returncode == 0
    assert not run("lock", "key", "locked", password="short") and not run("lock", "key", "locked", ours="0" * 64)
    assert run("lock", "key", "locked") and run("unlock", "locked", "again", password=long + "\n")
    assert (d / "again").read_bytes() == (d / "key").read_bytes() != (d / "locked").read_bytes()
    for password in ("", long[:-1]):
        assert not run("unlock", "locked", "wrong", password=password) and not (d / "wrong").exists()
    assert not run("unlock", "locked", "wrong", ours="0" * 64) and not (d / "wrong").exists()


class _GitHub:
    """A GitHub of our own for the updater, with small made-up versions of Unveil, and a program folder to change."""
    MAP = b"the map that came with it"

    def __init__(self, where):
        import contextlib
        import http.server
        import io
        import threading
        import zipfile
        from updater import versions as V
        self.V, self.where, self.branches, self.trees, self.main, self.releases, self.asked = V, where, {}, {}, [], [], []
        self.limit, self.spoil = False, lambda b: b
        me = self

        class Answer(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_GET(self):
                me.asked.append(self.path)
                code, body = (403, b"") if me.limit else me.answer(self.path)
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                with contextlib.suppress(OSError):
                    self.wfile.write(body)
        self.io, self.zipfile = io, zipfile
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answer)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.real = {k: getattr(V, k) for k in ("HERE", "API", "RAW", "ZIP", "start", "_move")}
        V.API = V.RAW = V.ZIP = f"http://127.0.0.1:{self.server.server_port}"
        V.HERE, V.start = where / "Unveil folder", lambda args=(): None
        self.data = where / "data"
        self.data.mkdir(parents=True)

    def add(self, sha, version, news, more=None, without=()):
        """A commit. news: [(version, headline)]."""
        t = {"Unveil.pyw": f"# {version}", "unveil/__init__.py": "", "unveil/core.py": f'VERSION = "{version}"\n', "unveil/boot.py": "",
             "unveil/app.py": "from . import core\n", "unveil/commit.txt": "$Format$", "engine/ir_a.py": version, "setup/install_unveil.py": version,
             "README.txt": "Unveil\n\n" + "".join(f"New in {v}\n  {h}\n  - More about {v}\n\n" for v, h in news),
             "requirements.txt": "numpy>=1.2\n", "updater/versions.py": version, "updater/__init__.py": "", "Change_version.bat": version,
             "hotpixels_D90.npz": self.MAP, "Models/a.onnx": "model", **(more or {})}
        self.trees[sha * 40] = {k: v if isinstance(v, bytes) else v.encode() for k, v in t.items() if not k.startswith(tuple(without) or "?")}

    def zipped(self, sha):
        b = self.io.BytesIO()
        with self.zipfile.ZipFile(b, "w", self.zipfile.ZIP_DEFLATED) as z:
            for k, v in self.trees[sha].items():
                z.writestr("Unveil-x/" + k, v)
            z.comment = (sha if len(sha) == 40 else "d" * 40).encode()
        return self.spoil(b.getvalue())

    def answer(self, path):
        p = path.split("?")[0].split("/", 3)[3]
        as_json = lambda d: (200, json.dumps(d).encode())
        if "/repos/" in path:
            p = p.split("/", 1)[1]
            if p == "branches":
                return as_json([{"name": n, "commit": {"sha": s * 40}} for n, s in self.branches.items()])
            if p == "commits":
                return as_json([{"sha": s * 40} for s in self.main])
            if p == "releases":
                return as_json([{"tag_name": t, "published_at": "2026-12-25T00:00:00Z"} for t in self.releases])
            if p.startswith("commits/"):
                return as_json({"commit": {"committer": {"date": "2027-01-01T10:00:00Z"}}})
            if p.startswith("git/trees/"):
                t = self.trees.get(p.split("/")[-1])
                return as_json({"tree": [{"path": k, "type": "blob", "sha": hashlib.sha1(b"blob %d\0" % len(v) + v).hexdigest()}
                                         for k, v in t.items()]}) if t else (404, b"")
        sha, _, f = p.partition("/")
        if sha == "zip":
            return (200, self.zipped(f)) if f in self.trees else (404, b"")
        got = self.trees.get(sha, {}).get(f)
        return (200, got) if got is not None else (404, b"")

    def unpack(self, sha):
        """What someone has who unpacked a zip of this commit."""
        shutil.rmtree(self.V.HERE, ignore_errors=True)
        for k, v in self.trees[sha * 40].items():
            f = self.V.HERE / k
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(v if k != "unveil/commit.txt" else f"{sha * 40} 2026-12-30T10:00:00+00:00\n".encode())

    def here(self):
        """{path: content} of the program folder, without what the updater keeps."""
        h = self.V.HERE
        return {p: (h / p).read_bytes() for p in self.V._files(h) if not p.startswith("updates/") and "__pycache__" not in p}

    def usual(self):
        old, new = [("1.9", "Old things")], [("1.10", "New things"), ("1.9", "Old things")]
        self.add("a", "1.9.0", old, {"Gone.txt": "not in later ones", "Edited.txt": "as it came"})
        self.add("b", "1.10.0", new, {"New.txt": "new"})
        self.add("c", "1.12.0", [("1.12", "Smart albums"), *old])
        self.add("d", "1.8.0", [("1.8", "First")], without=("updater", "Change_version", "engine"))
        self.add("e", "1.9.0", old)
        self.main, self.branches = ["b", "a"], {"main": "b", "claude/x1": "c", "claude/done": "a", "claude/nothing-new": "e"}
        self.releases = ["R1"]
        self.trees["R1"] = self.trees["d" * 40]
        self.unpack("a")
        return self

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        for k, v in self.real.items():
            setattr(self.V, k, v)


@check("Updates: which versions there are, which one this is, and whether there is a newer one")
def _():
    g = _GitHub(TMP / "up1").usual()
    V = g.V
    try:
        assert V.installed()["kind"] == "" and V.update_for(V.known(g.data)) is None
        got = V.look(g.data)
        assert [(v.kind, v.ref, v.version, v.name) for v in got] == [
            ("stable", "main", "1.10.0", ""), ("feature", "claude/x1", "1.12.0", "Smart albums"), ("release", "R1", "1.8.0", "")], got
        assert [v.updater for v in got] == [True, True, False] and V.known(g.data) == got
        assert V.installed()["kind"] == "stable" and V.update_for(got).version == "1.10.0" and V.title() == ""
        n = len(g.asked)
        V.look(g.data)
        assert len(g.asked) - n == 2, "what can't have changed is asked again"
        # a higher number can lack what a lower one has
        assert [x[0] for x in V.not_in(got[0].news, got[1].news)] == ["1.10"]
        g.unpack("c")
        V.look(g.data)
        now = V.installed()
        assert (now["kind"], now["name"]) == ("feature", "Smart albums") and V.update_for(got) is None and "Smart albums" in V.title()
        g.add("f", "1.11.0", [("1.11", "Both"), ("1.12", "Smart albums"), ("1.10", "New things"), ("1.9", "Old things")])
        g.main, g.branches["main"] = ["f", "c", "b", "a"], "f"            # the feature is finished
        g.branches["preview"] = "b"
        got = V.look(g.data)
        assert [v.kind for v in got] == ["stable", "release"] or [v.kind for v in got] == ["stable", "preview", "release"], got
        assert V.update_for(got).kind == "stable"
        g.add("9", "1.13.0", [("1.13", "Next"), ("1.11", "Both")])
        g.branches["preview"] = "9"
        assert [v.kind for v in V.look(g.data)] == ["stable", "preview", "release"]
        g.limit = True
        try:
            V.look(g.data)
            raise AssertionError("no error")
        except RuntimeError as e:
            assert "only so many" in str(e)
        assert len(V.known(g.data)) == 3, "what was known is lost when GitHub doesn't answer"
        readme = (PROG / "README.txt")
        if readme.is_file():
            from unveil import core
            top = V.news(readme.read_text(encoding="utf-8"))
            assert core.VERSION.startswith(top[0][0]) and len(top[0][1]) > 10 and top[0][2], top[0]
    finally:
        g.close()


@check("Updates: changing and going back keep your own files, and a change that is cut off anywhere is undone")
def _():
    g = _GitHub(TMP / "up2").usual()
    V = g.V
    try:
        mine = {"setup/python_path.txt": b"my python", "hotpixels_D90.npz": b"trained by me", "Actions/mine.atn": b"mine", "notes.txt": b"mine",
                "Edited.txt": b"changed by me"}
        for k, b in mine.items():
            f = V.HERE / k
            f.parent.mkdir(exist_ok=True)
            f.write_bytes(b)
        (g.data / "develop").mkdir()
        (g.data / "logs").mkdir()
        edit, log = g.data / "develop" / "1.json", g.data / "logs" / "unveil.log"
        edit.write_text("as it was")
        log.write_text("old lines")
        start = g.here()
        stable, feature, old = V.look(g.data)
        V.get(stable)
        known = dict(start, **{"unveil/installed.json": g.here()["unveil/installed.json"]})
        assert g.here() == known, "getting it changed something already"
        V.change(g.data)
        now = g.here()
        assert V.installed()["version"] == "1.10.0" and V.installed()["kind"] == "stable" and now["New.txt"] == b"new"
        assert all(now[k] == b for k, b in mine.items()), now.keys()
        assert "Gone.txt" not in now and log.read_text() == "old lines" and edit.read_text() == "as it was"
        assert V.before()["version"] == "1.9.0" and len(V.copies(g.data)) == 1
        V.undo()
        assert g.here() == known and V.before() is None
        # cut off after every single rename
        V.get(stable)
        ready = (V.HERE / "updates" / "ready.json").read_bytes()
        n = len(V._plan(V.HERE / "updates" / "new", json.loads(ready)["base"]))
        assert n > 12

        class PowerCut(BaseException):
            pass
        for k in range(n):
            left = [k]

            def move(a, b):
                if left[0] == 0:
                    raise PowerCut
                left[0] -= 1
                g.real["_move"](a, b)
            V._move = move
            try:
                V.change(g.data)
                raise AssertionError("not cut off")
            except PowerCut:
                pass
            assert V.cut_off()
            left[0] = k // 2                                  # and so is putting it back
            try:
                V.undo()
            except PowerCut:
                pass
            V._move = g.real["_move"]
            if V.cut_off():
                V.undo()
            assert g.here() == known and not V.cut_off(), k
            (V.HERE / "updates" / "ready.json").write_bytes(ready)
        # a file that another program holds on to
        V._move = lambda a, b: (_ for _ in ()).throw(PermissionError(13, "in use")) if a.name == "setup" else g.real["_move"](a, b)
        try:
            V.change(g.data)
            raise AssertionError("no error")
        except RuntimeError as e:
            assert "in use" in str(e)
        V._move = g.real["_move"]
        assert g.here() == known
        assert len(V.copies(g.data)) == V.KEEP_LAST, V.copies(g.data)
        # to one that can't change versions itself: the way back stays
        V.get(old)
        assert V.carry_out(("change",), g.data) == ""
        now = g.here()
        assert V.installed()["version"] == "1.8.0" and "updater/versions.py" in now and "Change_version.bat" in now and "engine/ir_a.py" not in now
        assert V.installed()["ref"] == "R1", V.installed()
        assert V.update_for(V.known(g.data)) is None and now["setup/python_path.txt"] == b"my python"
        V.get(feature)
        # it doesn't start: the one before comes back
        tries = []

        def start(args=()):
            tries.append(V.installed()["version"])
            if len(tries) == 1:
                raise OSError("it stopped at once")
        V.start = start
        said = V.carry_out(("change",), g.data)
        assert tries == ["1.12.0", "1.8.0"] and "one before back" in said and V.installed()["version"] == "1.8.0"
        # a map that wasn't trained is replaced by a newer one
        g.unpack("a")
        g.trees["b" * 40]["hotpixels_D90.npz"] = b"a better map"
        V.get(stable)
        V.change(g.data)
        assert g.here()["hotpixels_D90.npz"] == b"a better map"
        # a git folder is left alone
        (V.HERE / ".git").mkdir()
        try:
            V.get(feature)
            raise AssertionError("no error")
        except RuntimeError as e:
            assert "git" in str(e)
    finally:
        g.close()


@check("Updates: a damaged, strange or broken download changes nothing, and stopping it neither")
def _():
    import io
    import threading
    import zipfile
    g = _GitHub(TMP / "up3").usual()
    V = g.V
    try:
        stable, feature, _old = V.look(g.data)
        start = g.here()

        def refused(v, why, stop=None):
            try:
                V.get(v, stop=stop)
            except (RuntimeError, V.Stopped) as e:
                assert why in str(e), e
            else:
                raise AssertionError("it was taken")
            try:
                V.change(g.data)
                raise AssertionError("changed to it")
            except RuntimeError:
                pass
            assert g.here() == start and not (V.HERE / "updates" / "new.zip").exists()
        g.spoil = lambda b: b[:len(b) // 2]
        refused(stable, "one piece")
        g.spoil = lambda b: b.replace(b"b" * 40, b"c" * 40)
        refused(stable, "one piece")

        def outside(b):
            f = io.BytesIO(b)
            with zipfile.ZipFile(f, "a") as z:
                z.writestr("Unveil-x/../../outside.txt", "x")
            return f.getvalue()
        g.spoil = outside
        refused(stable, "don't belong")
        assert not list(g.where.rglob("outside.txt"))
        g.spoil = lambda b: b
        g.trees["c" * 40]["unveil/app.py"] = b"import a_module_that_is_not_there\n"
        refused(feature, "doesn't start on this computer")
        g.trees["c" * 40]["requirements.txt"] = b"numpy>=999\n"
        refused(feature, "newer libraries (numpy 999)")
        stop = threading.Event()
        stop.set()
        refused(stable, "", stop)
        del g.trees["c" * 40]
        refused(feature, "isn't on GitHub any more")
    finally:
        g.close()


@check("Updates: settings and edits are copied before a change, and can be put back")
def _():
    import zipfile
    from updater import versions as V
    from ir_datadir import app_data_dir
    assert V.data_folder() == app_data_dir()
    d = TMP / "up4"
    for k, t in {"settings.json": "1", "develop/a.json": "edit", "models/big.onnx": "m", "logs/x.log": "l", "thumbs/t.jpg": "t",
                 "develop/masks/m.png": "p", "albums.json": "albums", "updates.json": "{}"}.items():
        (d / k).parent.mkdir(parents=True, exist_ok=True)
        (d / k).write_text(t)
    os.utime(d / "develop" / "a.json", (1e9, 1e9))
    c = V.keep_settings(d, "1.9.0")
    with zipfile.ZipFile(c) as z:
        assert set(z.namelist()) == {"settings.json", "develop/a.json", "albums.json", "updates.json"}, z.namelist()
    with zipfile.ZipFile(c, "a") as z:
        z.writestr("../outside.txt", "x")
    (d / "develop" / "a.json").write_text("changed by an older version")
    (d / "develop" / "b.json").write_text("made since")
    (d / "updates.json").write_text('{"auto": false}')
    (d / "logs" / "x.log").write_text("more")
    V.settings_back(d, c)
    assert (d / "develop" / "a.json").read_text() == "edit" and abs((d / "develop" / "a.json").stat().st_mtime - 1e9) < 3
    assert (d / "develop" / "b.json").read_text() == "made since" and not V._read(d / "updates.json")["auto"]
    assert (d / "logs" / "x.log").read_text() == "more" and not (TMP / "outside.txt").exists()
    with zipfile.ZipFile(V.copies(d)[0]) as z:
        assert len(V.copies(d)) == 2 and z.read("develop/a.json") == b"changed by an older version"


@check("Updates in Settings: checking, choosing, changing and going back, and the window without Unveil (needs Qt)")
def _():
    try:
        from PySide6 import QtCore, QtWidgets
    except ImportError:
        raise _Skip("PySide6 isn't installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import boot
    from unveil.app import MainWindow
    from updater import change_version as CV, panel as P
    import inspect
    name = inspect.getsource(inspect.getmodule(boot)).split("def _server_name")[1].split("def ")[0]
    assert all(x in name for x in ('"Unveil-"', '"[^A-Za-z0-9_.-]"', "getuser()")) and CV.server_name().startswith("Unveil-")
    g = _GitHub(TMP / "up5").usual()
    V = g.V
    w = None
    try:
        w = MainWindow()
        w.show()
        p = w.settings_tab.versions
        p.folder = g.data
        p.refresh()
        closed = []
        w.close = lambda: closed.append(w.start_next)
        asked, answer = [], [True]
        p._ask = lambda title, text, yes: asked.append(text) or answer[0]

        def wait():
            end = time.time() + 60
            while p.thread is not None and time.time() < end:
                app.processEvents()
                time.sleep(0.01)
            assert p.thread is None
        assert p.tree.isHidden() and "Not checked" in p.said.text()
        p.look_btn.click()
        wait()
        rows = [[p.tree.topLevelItem(i).text(c) for c in (0, 1, 4)] for i in range(p.tree.topLevelItemCount())]
        assert rows == [["Stable", "1.10.0", "Newer"], ["Preview", "", ""], ["Feature", "1.12.0", ""], ["Released", "1.8.0", ""]], rows
        assert p.go_btn.text() == "Update to 1.10.0" and "New things" in p.about.toPlainText()
        assert not w.update_btn.isHidden() and "1.10.0" in w.update_btn.text()
        w.update_btn.click()
        assert w.tabs.currentWidget() is w.settings_tab and w.settings_tab.updates.is_open()
        p.tree.setCurrentItem(p.tree.topLevelItem(3))
        assert p.go_btn.text() == "Change to 1.8.0..." and "Old things (1.9)" in p.about.toPlainText() and "To come back" in p.about.toPlainText()
        answer[0] = False
        p.go_btn.click()
        assert p.thread is None and "doesn't have 1 thing " in asked[-1] and "To come back" in asked[-1]
        answer[0] = True
        p.tree.setCurrentItem(p.tree.topLevelItem(0))
        p.go_btn.click()
        assert p.busy() and not p.stop_btn.isHidden() and w.settings_tab.busy_tasks()
        p.stop_btn.click()
        wait()
        assert not closed and "Nothing was changed" in p.said.text() and p.go_btn.isEnabled()
        p.go_btn.click()
        wait()
        assert closed == [("change",)] and V.installed()["version"] == "1.9.0", (closed, p.said.text())
        boot.change_version(w.start_next, g.data)
        p.refresh()
        assert V.installed()["version"] == "1.10.0" and "You have Unveil 1.10.0, stable" in p.now_lbl.text()
        assert p.go_btn.text() == "In use" and not p.go_btn.isEnabled() and not p.back_btn.isHidden() and not p.copy_btn.isHidden()
        p.back_btn.click()
        assert closed[-1] == ("undo",)
        boot.change_version(w.start_next, g.data)
        assert V.installed()["version"] == "1.9.0"
        g.limit = True
        p.look()
        wait()
        assert "only so many" in p.said.text() and p.look_btn.isEnabled()
        g.limit = False
        # by itself: only once a day, and only if wanted
        looked = []
        p.look = lambda: looked.append(1)
        once = _AT_START
        once(p)
        assert not looked
        V.setting(g.data, checked=time.time() - 25 * 3600)
        once(p)
        assert len(looked) == 1
        p.auto.setChecked(False)
        once(p)
        assert len(looked) == 1 and V.setting(g.data)["auto"] is False
        # Change_version.bat's window
        old = V.data_folder
        V.data_folder, CV.running = lambda: g.data, lambda: False
        try:
            c = CV.Window()
            c.show()
            c._change(("settings", str(V.copies(g.data)[0])))
            assert c.result() == QtWidgets.QDialog.Accepted
            c.deleteLater()
        finally:
            V.data_folder = old
    finally:
        g.close()
        if w is not None:
            del w.close
            w.start_next = None
            w.server.close()
            w.deleteLater()


_STOP = r'''
import gzip, json, sys
from pathlib import Path
prog, data, d = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
sys.path[:0] = [prog, prog + "/engine"]
import ir_hotpixel_fix as H
H.app_data_dir = lambda: data
from unveil import cleaner_logic as CL

def run(when, out):
    r, got = CL.Runner(), []
    def hear(x):
        got.append(x)
        if when(x):
            r.stop.set()
    r.q.put = hear
    r._run(dict(CL.DEFAULTS, input=str(d / "in"), output=str(d / out), map="", skip_existing=False, find_training=False,
                diagnostics=True), "fix")
    made = sorted(p.name for p in (d / out).rglob("*.png"))
    known = {Path(e["output"]).name for e in H.History(d / out).entries.values()}
    return got, made, known, [v for k, v in got if k == "summary"][-1]

if __name__ == "__main__":                       # (the processes that clean read this file too)
    H.plan_cores = lambda *a, **k: (2, 1)
    got, made, known, said = run(lambda x: x[0] == "photo" and x[1]["state"] == "done", "one")
    assert 1 <= len(made) < 14 and set(made) == known and not any("partial" in m for m in made), (made, known, said)
    assert said == f"Stopped after {len(made)} of 14 files.", said
    assert {x["state"] for k, x in got if k == "photo"} == {"working", "done"}
    with gzip.open(next((d / "one").rglob("diagnostics_*.jsonl.gz")), "rt", encoding="utf-8") as fh:
        *_more, end = map(json.loads, fh)
    assert end["record"] == "end" and end["stopped"] and (end["done"], end["total"]) == (len(made), 14), end
    got, made, known, said = run(lambda x: False, "all")
    assert len(made) == 14 and said.startswith("Finished 14 files"), said
    H._in_processes = None                       # nothing may be started any more
    got, made, known, said = run(lambda x: x[0] == "log" and "Cleaning 14 files" in str(x[1]), "none")
    assert not made and not known and said == "Stopped before anything was cleaned.", (made, said)
    print("all well")
'''


@check("clean: Stop ends the processes at once; every photo is counted and remembered, or leaves nothing")
def _():
    d = TMP / "clean_stop"
    for x in ("in", "data"):
        (d / x).mkdir(parents=True)
    for i in range(14):
        cv2.imwrite(str(d / "in" / f"p{i:02}.png"), scene(1500, 1000, seed=i))
    (d / "stop.py").write_text(_STOP, encoding="utf-8")
    r = subprocess.run([sys.executable, str(d / "stop.py"), str(HERE.parent), str(d / "data"), str(d)], capture_output=True, text=True, timeout=120)
    assert "all well" in r.stdout, r.stdout[-600:] + r.stderr[-1500:]


@check("clean: Stop between the steps of one photo or video leaves no file behind, but one that is being saved is finished")
def _():
    import threading
    from unveil import cleaner_logic as CL
    d = TMP / "clean_stop_one"
    (d / "in").mkdir(parents=True)
    _small_raw(d / "in" / "a.dng", np.full((420, 640, 3), 0.2, np.float32))
    vw = cv2.VideoWriter(str(d / "v.avi"), cv2.VideoWriter_fourcc(*"MJPG"), 25, (320, 240))
    for i in range(40):
        fr = np.roll(scene(320, 240), i * 3, 1)
        fr[100:102, 100:102] = 255
        vw.write(fr)
    vw.release()

    def run(f, at, out):
        s = dict(CL.DEFAULTS, input=str(d), output=str(d / out), map="", raw_format="TIFF + DNG (both)", fix_hotspot=False, fix_leaks=False)
        args = CL.build_args(s, set_global=False)
        stop, steps = threading.Event(), []

        def hear(kind, p):
            if kind == "step":
                steps.append(p[1])
                if p[1] == at:
                    stop.set()
        cores, H.plan_cores = H.plan_cores, lambda *a, **k: (1, 1)
        try:
            n = H.process_files([f], {}, args, d / out, on_event=hear, cancel=stop)
        finally:
            H.plan_cores = cores
        assert H._NOW.stop is None and H._NOW.tell is None
        return n, sorted(p.suffix for p in (d / out).rglob("*") if p.is_file()), steps
    raw = d / "in" / "a.dng"
    for at in ("hot pixels", "colours", "noise"):
        got = run(raw, at, f"o {at}")
        assert got[:2] == (0, []), (at, got)
    n, made, steps = run(raw, "never", "o whole")
    assert (n, made) == (1, [".dng", ".tif"]) and list(dict.fromkeys(steps)) == ["reading", "hot pixels", "colours", "noise", "saving"], (made, steps)
    H._NOW.saving = True                                               # being saved: Stop doesn't count any more
    H._NOW.stop = lambda: True
    try:
        H.got_to("saving", 0.9)
        try:
            H.got_to("frames", 0.5, always=True)
            raise AssertionError("a video goes on after Stop")
        except H.Stopped:
            pass
    finally:
        H._NOW.saving, H._NOW.stop = False, None
    import tempfile as tf
    left = lambda: set(Path(tf.gettempdir()).glob("hotpixel_*"))  # noqa: E731
    before = left()
    got = run(d / "v.avi", "frames", "o video")
    assert got[:2] == (0, []) and "frames" in got[2] and left() == before, got


@check("clean: what is said about each photo is short and plain")
def _():
    from unveil import clean_words as CW
    assert CW.result("  a.CR3: repaired 255 pixels, hotspot taken off, light leak of 10.2% taken out -> a.tif (+metadata)\n", True) == \
        "255 hot pixels repaired, hotspot taken off, light leak of 10.2% taken out"
    assert CW.result("  a.CR3: no map for raw_1x1, using per-image detection\n  a.CR3: repaired 1 pixels -> a.tif", True) == \
        "1 hot pixel repaired, no hot-pixel map for this camera"
    assert CW.result("  v.mp4: repaired 3 hot pixels in 40 frames -> v.mp4 (no audio - install ffmpeg to keep sound)", True) == \
        "3 hot pixels repaired in 40 frames, without sound"
    assert CW.result("  v.mp4: no hot pixels found - copied unchanged -> v.mp4", True) == "No hot pixels, copied as it is"
    assert CW.result("  a.CR3: skipped (the file is damaged (cut off))", False) == "The file is damaged (cut off)"
    assert CW.result("", False) and CW.result("", True) == "Cleaned"
    assert CW.is_note("Hotspot: 1 photo needs it taken off.") and not CW.is_note("Free space on the output drive: 3 GB")


@check("keep awake: each reason is let go on its own, and the screen only stays on for those that need it")
def _():
    from unveil import awake
    asked, old = [], (awake._windows, awake._linux, dict(awake._WHY), awake._STATE["on"])
    awake._windows = awake._linux = lambda on: asked.append(on)
    awake._WHY.clear()
    awake._STATE["on"] = ""
    try:
        awake.keep(True, "Cleaning photos", screen=False)
        awake.keep(True, "Cleaning photos", screen=False)
        awake.keep(True)
        awake.keep(False)
        awake.keep(False, "Cleaning photos")
        awake.keep(False)
        asked = [x for i, x in enumerate(asked) if i == 0 or x != asked[i - 1]]
        now = [x for x in asked if x]
        assert now == ["computer", "screen", "computer"] and asked[-1] == "", asked
    finally:
        awake._windows, awake._linux = old[:2]
        awake._WHY.clear()
        awake._WHY.update(old[2])
        awake._STATE["on"] = old[3]


@check("Clean tab: the log shows photos in progress first, then the finished ones, and the computer stays awake (needs Qt)")
def _():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        raise _Skip("PySide6 not installed here")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from unveil import awake
    from unveil.app import MainWindow
    d = TMP / "clean_log"
    d.mkdir()
    a, b = (str(d / n) for n in ("a.png", "b.png"))
    for f in (a, b):
        cv2.imwrite(f, scene(300, 200))
    w = MainWindow()
    c, asked, real = w.clean, [], awake.keep
    awake.keep = lambda on, *_a, **_k: asked.append(bool(on))
    work = lambda p, what, part: ("photo", {"path": p, "state": "working", "what": what, "part": part})  # noqa: E731
    try:
        assert c.awake_chk.isChecked() and c.settings()["keep_awake"]
        c._set_running(True, "fix")
        assert asked[-1] is True
        for x in (work(a, "reading", 0.0), work(b, "reading", 0.0), work(a, "noise", 0.6), ("log", "Hotspot: 1 photo needs it taken off.")):
            c.runner.q.put(x)
        c._poll()
        page, m = c.photos, c.photos.model
        words = lambda: [m.data(m.index(i)) for i in range(m.rowCount())]  # noqa: E731
        assert words() == ["a.png: Reducing noise", "b.png: Reading the photo"] and page.shown == a, words()
        assert "1 photo needs" in page.note_lbl.text() and page.head.text() == "2 in progress"
        c.runner.q.put(("photo", {"path": a, "state": "done", "text": "  a.png: repaired 4 pixels -> a.png", "seconds": 1.0, "made": [b]}))
        c._poll()
        assert words() == ["b.png: Reading the photo", "a.png: 4 hot pixels repaired"] and page.shown == b, words()
        page._pick(m.index(1))
        assert page.shown == a and page.caption.text() == "a.png: 4 hot pixels repaired"
        page._pick(m.index(1))
        assert page.shown == b and page.picked is None
        c.awake_chk.setChecked(False)
        assert asked[-1] is False
        c.awake_chk.setChecked(True)
        assert asked[-1] is True
        c.runner.q.put(("done", "fix"))
        c._poll()
        assert words() == ["a.png: 4 hot pixels repaired"] and page.head.text() == "1 cleaned" and asked[-1] is False
        page.resize(500, 500)
        page.grab()
        c._set_running(True, "estimate")
        assert asked[-1] is False and page.stack.currentIndex() == 1 and m.rowCount() == 0
        c._set_running(False)
        c._set_running(True, "watch")
        assert asked[-1] is False and page.stack.currentIndex() == 0
        c.runner.q.put(work(a, "reading", 0.0))
        c._poll()
        assert asked[-1] is True
        c._set_running(False)
    finally:
        awake.keep = real
        w.close()
        app.processEvents()


def main():
    lines = [f"Unveil self-test {time.strftime('%Y-%m-%d %H:%M:%S')}  (Python {sys.version.split()[0]}, "
             f"numpy {np.__version__}, OpenCV {cv2.__version__})", ""]
    for status, name, note in RESULTS:
        first, *rest = note.split("\n")
        lines.append(f"{status}  {name}  {first}")
        if status == "FAIL":
            lines += ["      " + r for r in rest if r.strip()][-12:]
    n_fail = sum(1 for r in RESULTS if r[0] == "FAIL")
    n_pass = sum(1 for r in RESULTS if r[0] == "PASS")
    lines += ["", f"{n_pass} passed, {n_fail} failed, {len(RESULTS) - n_pass - n_fail} skipped"]
    text = "\n".join(lines)
    print(text)
    try:
        Path(_option("--out") or HERE / "last_results.txt").write_text(text, encoding="utf-8")
        if _option("--out"):
            Path(_option("--out")).with_suffix(".json").write_text(json.dumps(RESULTS), encoding="utf-8")
    except OSError:
        pass
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
