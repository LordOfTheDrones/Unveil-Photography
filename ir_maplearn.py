"""Keep the hot-pixel map up to date from ordinary photos.

Every RAW photo that is scanned adds its isolated hot photosites (the cleaner's
own detector, ir_hotpixel_fix.detect_raw) to a store in the data folder. The
store only grows: a photo is read once, so later scans only look at new photos.

From the store a proposal is worked out:
  * sometimes-hot ("intermittent"):
      A  hot in >= 2 % (at least 8) of the high-ISO photos (ISO 1600 and up), in
         3 or more shooting sessions, and also hot in at least one lower-ISO photo
      B  hot in >= 10 % (at least 30) of the high-ISO photos, in 3+ sessions
      C  hot in >= 1 % (at least 3) of the lower-ISO photos, in 2+ sessions,
         and clearly bright (mean excess >= 30)
  * always-hot ("permanent"): hot in half or more of the lower-ISO photos
    (with at least 20 of them).
Sessions are runs of photos with no gap of 6 hours or more.

Before anything is offered it is tested on photos it didn't learn from: the
sessions are split in two halves, the rules are run on one half and checked on
the other half's photos (and the other way round). New spots must turn up there
far more often than by chance, otherwise nothing is offered.

Applying only ever adds to the map, keeps a copy of the old one in
<data>/maplearn/backups, and can be undone. No Qt here."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import numpy as np

GAP_S = 6 * 3600
HI_ISO = 1600
MAX_HITS = 30000                         # per photo (the strongest), keeps the store small
CHUNK = 40                               # photos per stored chunk
VERSION = 1


def _hp():
    import ir_hotpixel_fix as H
    return H


# ----------------------------------------------------------------- scanning
JPEG_EXTS = {".jpg", ".jpeg"}
SKIP_PARTS = {"processed", "color", "gimp", "combine"}       # Unveil's own outputs aren't camera photos


def is_camera_jpeg(p):
    p = Path(p)
    return (p.suffix.lower() in JPEG_EXTS and "_clean" not in p.stem.lower()
            and not any(part.lower() in SKIP_PARTS for part in p.parts[:-1]))


def _scan_jpeg(path):
    """Hot-pixel spots in a camera JPEG: (key, centre linear index, excess) - centres only,
    for the JPEG "sometimes-hot" list (repaired only where a spot is visible)."""
    import cv2
    H = _hp()
    rgb, _ = H.load_rgb(path)
    h, w = rgb.shape[:2]
    if h > w:
        raise ValueError("stored upright - skipped")
    hit = H.detect_rgb(rgb)
    mx = rgb.max(axis=2)
    exc = mx.astype(np.int16) - cv2.medianBlur(mx, 5).astype(np.int16)
    n, labels = cv2.connectedComponents(hit.astype(np.uint8), connectivity=8)
    if n <= 1:
        return f"rgb_{w}x{h}", np.zeros(0, np.int32), np.zeros(0, np.int16)
    lab = labels.ravel()
    ex = exc.ravel().astype(np.int32)
    idx = np.nonzero(lab)[0]
    order = np.lexsort((-ex[idx], lab[idx]))               # by blob, brightest first
    idx = idx[order]
    first = np.r_[True, lab[idx][1:] != lab[idx][:-1]]
    cen = idx[first]
    if len(cen) > MAX_HITS:
        cen = cen[np.argsort(-ex[cen])[:MAX_HITS]]
    return f"rgb_{w}x{h}", cen.astype(np.int32), np.clip(ex[cen], 0, 32767).astype(np.int16)


def scan_one(path):
    """(path, key, lin, excess, iso, exposure) for one RAW photo, or (path, None, reason...)."""
    H = _hp()
    path = str(path)
    try:
        import ir_meta as M
        try:
            m = M.read(path)
        except Exception:
            m = {}
        if is_camera_jpeg(path):
            key, lin, ex = _scan_jpeg(path)
            iso = m.get("iso")
            return path, key, lin, ex, int(iso) if iso else -1, float(m.get("exposure") or -1)
        fr = H.RawFrame(path)
        try:
            if not fr.bayer:
                return path, None, "not a Bayer sensor", None, None, None
            hit = H.detect_raw(fr)
            ys, xs = np.nonzero(hit)
            mos = fr.mosaic
            if len(ys):
                nb = H._same_colour_neighbours(mos, ys, xs)
                ex = mos[ys, xs].astype(np.float32) - np.median(nb, 0)
            else:
                ex = np.zeros(0, np.float32)
            if len(ys) > MAX_HITS:
                keep = np.argsort(-ex)[:MAX_HITS]
                ys, xs, ex = ys[keep], xs[keep], ex[keep]
            lin = (ys.astype(np.int64) * mos.shape[1] + xs).astype(np.int32)
            iso = m.get("iso")
            return (path, fr.key, lin, np.clip(ex, 0, 32767).astype(np.int16),
                    int(iso) if iso else -1, float(m.get("exposure") or -1))
        finally:
            fr.close()
    except Exception as e:
        return path, None, f"{type(e).__name__}: {e}", None, None, None


class Store:
    """What has been learned: index.json (one entry per photo) + chunk_NNNN.npz (their hot photosites)."""

    def __init__(self, folder):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.dir / "index.json"
        self.frames, self.skipped = [], {}
        if self.index_path.is_file():
            try:
                d = json.loads(self.index_path.read_text(encoding="utf-8"))
                if d.get("version") == VERSION:
                    self.frames, self.skipped = d.get("frames", []), d.get("skipped", {})
            except Exception:
                pass
        self._seen = {f["id"] for f in self.frames} | set(self.skipped)
        self._pending = []

    @staticmethod
    def file_id(p):
        st = Path(p).stat()
        return f"{Path(p).name}|{st.st_size}|{int(st.st_mtime)}"

    def known(self, p):
        try:
            return self.file_id(p) in self._seen
        except OSError:
            return True

    def add(self, path, key, lin, ex, iso, exposure):
        fid = self.file_id(path)
        if fid in self._seen:
            return
        self._seen.add(fid)
        if key is None:
            self.skipped[fid] = str(lin)[:200]
            return
        self._pending.append((dict(id=fid, path=str(path), key=key, iso=iso, exposure=exposure,
                                   time=Path(path).stat().st_mtime, hits=int(len(lin))), lin, ex))
        if len(self._pending) >= CHUNK:
            self.flush()

    def flush(self):
        if self._pending:
            n = 1 + max([f.get("chunk", 0) for f in self.frames] or [0])
            tmp = self.dir / f"chunk_{n:04d}.tmp.npz"
            idx = np.concatenate([np.full(len(p[1]), i, np.int32) for i, p in enumerate(self._pending)])
            np.savez_compressed(tmp, frame=idx, lin=np.concatenate([p[1] for p in self._pending]),
                                ex=np.concatenate([p[2] for p in self._pending]))
            os.replace(tmp, self.dir / f"chunk_{n:04d}.npz")
            for i, (f, _, _) in enumerate(self._pending):
                f["chunk"], f["slot"] = n, i
                self.frames.append(f)
            self._pending = []
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": VERSION, "frames": self.frames, "skipped": self.skipped}),
                       encoding="utf-8")
        os.replace(tmp, self.index_path)

    def clear(self):
        for f in self.dir.glob("chunk_*.npz"):
            f.unlink()
        if self.index_path.exists():
            self.index_path.unlink()
        self.frames, self.skipped, self._seen, self._pending = [], {}, set(), []

    def load(self, key):
        """(frames of this sensor, frame index per hit, linear index per hit, excess per hit)."""
        rows = [f for f in self.frames if f["key"] == key]
        pos = {(f["chunk"], f["slot"]): i for i, f in enumerate(rows)}
        F, L, E = [], [], []
        for c in sorted({f["chunk"] for f in rows}):
            d = np.load(self.dir / f"chunk_{c:04d}.npz")
            fr = d["frame"]
            remap = np.full(int(fr.max()) + 1 if len(fr) else 1, -1, np.int64)
            for (cc, s), i in pos.items():
                if cc == c and s < len(remap):
                    remap[s] = i
            g = remap[fr]
            ok = g >= 0
            F.append(g[ok])
            L.append(d["lin"][ok].astype(np.int64))
            E.append(d["ex"][ok].astype(np.float32))
        if not F:
            return rows, np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0, np.float32)
        return rows, np.concatenate(F), np.concatenate(L), np.concatenate(E)

    def summary(self):
        if not self.frames:
            return "No photos learned from yet."
        isos = np.array([f["iso"] for f in self.frames])
        hi = int(((isos >= HI_ISO) | (isos < 0)).sum())
        t = time.strftime("%Y-%m-%d", time.localtime(max(f["time"] for f in self.frames)))
        return (f"Learned from {len(self.frames)} RAW photos ({hi} at ISO {HI_ISO}+, "
                f"{len(self.frames) - hi} below), in {len(sessions_of(self.frames)[1])} shooting sessions; "
                f"newest from {t}.")


def list_raws(folders, recursive=True, jpegs=False):
    """RAW photos (not DNGs, which are usually Unveil's cleaned copies) - and camera JPEGs if asked."""
    H = _hp()
    out, seen = [], set()
    for d in folders:
        d = Path(d)
        if not d.is_dir():
            continue
        it = d.rglob("*") if recursive else d.iterdir()
        for p in it:
            try:
                if p.is_file() and str(p) not in seen and (
                        (H.is_raw(p) and p.suffix.lower() != ".dng") or (jpegs and is_camera_jpeg(p))):
                    seen.add(str(p))
                    out.append(p)
            except OSError:
                continue
    return sorted(out)


def scan(store, folders, progress=None, stop=None, workers=None, recursive=True, jpegs=True):
    """Read the photos in `folders` that the store hasn't seen (RAW, and camera JPEGs for
    the JPEG lists). Returns (new, failed)."""
    import concurrent.futures as cf
    import multiprocessing as mp
    todo, ids = [], set()
    for p in list_raws(folders, recursive, jpegs):              # new photos; a copy of the same photo counts once
        try:
            fid = store.file_id(p)
        except OSError:
            continue
        if fid not in ids and not store.known(p):
            ids.add(fid)
            todo.append(p)
    total = len(todo)
    if progress:
        progress(0, total, "")
    if not total:
        return 0, 0
    n = workers or max(1, min(12, (os.cpu_count() or 2) - 2))
    done = failed = 0

    def take(r):
        nonlocal done, failed
        store.add(*r)
        done += 1
        failed += r[1] is None
        if progress:
            progress(done, total, Path(r[0]).name)

    try:
        if n <= 1 or total < 4:
            for p in todo:
                if stop is not None and stop.is_set():
                    break
                take(scan_one(p))
        else:
            with cf.ProcessPoolExecutor(max_workers=n, mp_context=mp.get_context("spawn")) as ex:
                futs = [ex.submit(scan_one, str(p)) for p in todo]
                try:
                    for fu in cf.as_completed(futs):
                        take(fu.result())
                        if stop is not None and stop.is_set():
                            break
                finally:
                    for fu in futs:
                        fu.cancel()
    finally:
        store.flush()
    return done - failed, failed


# ----------------------------------------------------------------- proposing
def _centres(mask, count, shape):
    """One pixel per cluster of candidates: the one hot in the most photos."""
    import cv2
    m = mask.reshape(shape).astype(np.uint8)
    if not m.any():
        return mask
    n, lab = cv2.connectedComponents(m, connectivity=8)
    lab = lab.ravel()
    idx = np.nonzero(lab)[0]
    order = np.lexsort((-count[idx], lab[idx]))
    idx = idx[order]
    first = np.r_[True, lab[idx][1:] != lab[idx][:-1]]
    out = np.zeros(mask.size, bool)
    out[idx[first]] = True
    return out


def label(key):
    """raw_4352x2868 -> "RAW 4352x2868", rgb_4288x2848 -> "camera JPEGs 4288x2848"."""
    kind, _, size = key.partition("_")
    return ("RAW " if kind == "raw" else "camera JPEGs " if kind == "rgb" else key + " ") + size.split("_")[0]


def sessions_of(frames):
    """Session number per frame (by photo time, a new session after a 6-hour gap) and the sessions."""
    t = np.array([f["time"] for f in frames], float)
    order = np.argsort(t)
    sess = np.zeros(len(frames), int)
    s = 0
    for a, b in zip(order[:-1], order[1:]):
        if t[b] - t[a] > GAP_S:
            s += 1
        sess[b] = s
    return sess, list(range(s + 1)) if len(frames) else []


def _counts(F, L, E, sel, sess, npx):
    f = sel[F]
    Lf = L[f]
    cnt = np.bincount(Lf, minlength=npx).astype(np.int32)
    exs = np.bincount(Lf, weights=E[f], minlength=npx).astype(np.float32)
    pair = np.unique(Lf * 4096 + sess[F[f]])
    nses = np.bincount(pair // 4096, minlength=npx).astype(np.int16)
    return cnt, exs, nses


def _rules(F, L, E, sel_frames, iso, sess, mapped, perm, npx, min_sess=3):
    """(new intermittent, new permanent) from the photos in sel_frames."""
    hi = sel_frames & ((iso >= HI_ISO) | (iso < 0))
    lo = sel_frames & ~hi
    n_hi, n_lo = int(hi.sum()), int(lo.sum())
    ch, _, nsh = _counts(F, L, E, hi, sess, npx)
    cl, el, nsl = _counts(F, L, E, lo, sess, npx)
    free = ~mapped
    new = np.zeros(npx, bool)
    if n_hi:
        hi_min = max(8, int(np.ceil(0.02 * n_hi)))
        strong = max(30, int(np.ceil(0.10 * n_hi)))
        new |= free & (ch >= hi_min) & (nsh >= min_sess) & (cl >= 1)
        new |= free & (ch >= strong) & (nsh >= min_sess)
    if n_lo:
        lo_min = max(3, int(np.ceil(0.01 * n_lo)))
        mean_ex = np.divide(el, np.maximum(cl, 1))
        new |= free & (cl >= lo_min) & (nsl >= 2) & (mean_ex >= 30)
    newp = np.zeros(npx, bool)
    if n_lo >= 20:
        newp = ~perm & (cl >= 0.5 * n_lo)
    return new & ~newp, newp, n_hi, n_lo


def propose(store, maps, log=None):
    """dict with 'maps' (the updated map, or None), 'text' (a report), 'added' {key: (perm, inter)},
    'ok' (passed the hold-out check)."""
    import cv2
    H = _hp()
    say_lines = []

    def say(s=""):
        say_lines.append(s)
        if log:
            log(s)

    keys = sorted({f["key"] for f in store.frames})
    new_maps = {k: v.copy() for k, v in maps.items()}
    added, ok_any, anything = {}, False, False
    if not keys:
        say("No photos learned from yet: scan some first.")
    for key in keys:
        if key not in maps:
            say(f"{key}: photos from a camera the map doesn't have yet - left out. "
                "Start its map from dark frames first (\"Start a map from dark frames...\").")
            continue
        perm = maps[key].astype(bool).ravel()
        inter_key = key + H.INTERMITTENT
        inter = maps.get(inter_key, np.zeros(maps[key].shape, bool)).astype(bool).ravel()
        npx = perm.size
        rows, F, L, E = store.load(key)
        if not rows:
            continue
        iso = np.array([r["iso"] for r in rows])
        sess, sessions = sessions_of(rows)
        alls = np.ones(len(rows), bool)
        mapped = perm | inter
        if not key.startswith("raw_"):                        # JPEG spot centres can sit a pixel off
            mapped = mapped | cv2.dilate(inter.reshape(maps[key].shape).astype(np.uint8),
                                         np.ones((3, 3), np.uint8)).ravel().astype(bool)
        nhit = np.bincount(F, minlength=len(rows))
        F0, L0 = F, L                                         # one entry per spot (for the hold-out check)
        if not key.startswith("raw_"):
            # a JPEG spot's centre wanders by a pixel between photos: count a spot at every pixel
            # within one pixel of it (once per photo), then keep the middle of each cluster
            wk = maps[key].shape[1]
            offs = np.array([dy * wk + dx for dy in (-1, 0, 1) for dx in (-1, 0, 1)], np.int64)
            L9 = (L[:, None] + offs[None, :]).ravel()
            F9 = np.repeat(F, 9)
            E9 = np.repeat(E, 9)
            ok = (L9 >= 0) & (L9 < npx)
            pair, first = np.unique(F9[ok] * npx + L9[ok], return_index=True)
            F, L, E = pair // npx, pair % npx, E9[ok][first]
        say(f"{label(key)}: {len(rows)} photos in {len(sessions)} sessions; "
            f"hot photosites found per photo: median {int(np.median(nhit))}.")
        hi = (iso >= HI_ISO) | (iso < 0)
        ch, _, _ = _counts(F, L, E, hi, sess, npx)
        cl, _, _ = _counts(F, L, E, ~hi, sess, npx)
        say(f"  Current map: {int(perm.sum())} always-hot, {int(inter.sum())} sometimes-hot photosites; "
            f"{int(((ch + cl)[perm] > 0).sum())} and {int(((ch + cl)[inter] > 0).sum())} of them seen hot in these photos.")
        if len(sessions) < 3 or len(rows) < 60:
            say("  Not enough yet to suggest changes: needs at least 60 photos from 3 or more shooting sessions.")
            continue
        new_i, new_p, n_hi, n_lo = _rules(F, L, E, alls, iso, sess, mapped, perm, npx)
        if not key.startswith("raw_"):                        # JPEG lists: spot centres, sometimes-hot only
            new_i, new_p = _centres(new_i | new_p, ch + cl, maps[key].shape), np.zeros_like(new_p)
        say(f"  Suggested: +{int(new_i.sum())} sometimes-hot, +{int(new_p.sum())} always-hot "
            f"(from {n_hi} photos at ISO {HI_ISO}+ and {n_lo} below).")
        anything |= bool(new_i.any() or new_p.any())
        # hold-out: learn on half the sessions, check on the other half
        ratios, gains = [], []
        for half in (0, 1):
            train = (sess % 2) == half
            test = ~train
            # half the sessions: one session fewer is asked for
            ti, tp, _, _ = _rules(F, L, E, train, iso, sess, mapped, perm, npx,
                                  min_sess=2 if len(sessions) < 7 else 3)
            cand = ti | tp
            if not key.startswith("raw_"):                   # a spot centre can wander by a pixel
                cand = cv2.dilate(cand.reshape(maps[key].shape).astype(np.uint8), np.ones((3, 3), np.uint8)
                                  ).ravel().astype(bool)
            if not cand.any():
                continue
            tl = test & ~hi
            if tl.sum() < 10:                           # few lower-ISO photos to test on: use all of them
                tl = test
            f = tl[F0]
            unm = ~mapped[L0[f]]
            on = cand[L0[f]] & unm
            chance = unm.sum() * cand.sum() / max(1, (~mapped).sum())
            if unm.sum():
                ratios.append(on.sum() / max(chance, 0.5))
                gains.append(on.sum() / max(1, tl.sum()))
        if not ratios:
            say("  Check on unseen photos: not possible yet (too few sessions on one side).")
            passed = False
        else:
            r = min(ratios)
            passed = r >= 5
            say(f"  Check on photos it didn't learn from: new spots turn up {r:.0f}x more often than chance "
                f"(needs 5x); about {np.mean(gains):.1f} extra fixes per photo. "
                + ("Passed." if passed else "Not passed - nothing offered."))
        if passed and (new_i.any() or new_p.any()):
            ok_any = True
            shape = maps[key].shape
            new_maps[key] = (perm | new_p).reshape(shape)
            new_maps[inter_key] = ((inter & ~new_p) | new_i).reshape(shape)
            added[key] = (int(new_p.sum()), int(new_i.sum()))
    if ok_any:
        say(f"\nApplying adds {sum(a for a, _ in added.values())} always-hot and "
            f"{sum(b for _, b in added.values())} sometimes-hot photosites. Nothing is removed; "
            "the current map is kept as a backup and can be restored with Undo.")
    elif keys and not anything:
        say("\nThe map already covers what these photos show - nothing to add.")
    return {"maps": new_maps if ok_any else None, "added": added, "ok": ok_any, "text": "\n".join(say_lines)}


# ----------------------------------------------------------------- applying
def apply(proposal, map_path, backup_dir, note=""):
    """Write the proposed map over map_path (after copying the old one to backup_dir). Returns the backup."""
    H = _hp()
    if not proposal or not proposal.get("maps"):
        raise ValueError("nothing to apply")
    map_path, backup_dir = Path(map_path), Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    _, meta = H.load_map(map_path) if map_path.is_file() else ({}, {})
    bak = backup_dir / f"{map_path.stem}.{time.strftime('%Y%m%d-%H%M%S')}.npz"
    if map_path.is_file():
        bak.write_bytes(map_path.read_bytes())
    meta = dict(meta)
    meta.update(proposal.get("meta") or {})
    note = note or proposal.get("note", "")
    n = 1 + sum(1 for k in meta if k.startswith("learned_"))
    meta[f"learned_{n}"] = (f"{time.strftime('%Y-%m-%d')}: " + ", ".join(
        f"{k} +{a} always-hot +{b} sometimes-hot" for k, (a, b) in proposal["added"].items()) + (f"; {note}" if note else ""))
    tmp = map_path.with_name(map_path.stem + ".tmp.npz")
    np.savez_compressed(tmp, __meta__=np.array(json.dumps(meta)), **proposal["maps"])
    os.replace(tmp, map_path)
    return bak


def backups(backup_dir, stem):
    return sorted(Path(backup_dir).glob(f"{stem}.*.npz"))


def undo(map_path, backup_dir):
    """Put the newest backup back. Returns its path, or None if there is none."""
    map_path = Path(map_path)
    b = backups(backup_dir, map_path.stem)
    if not b:
        return None
    last = b[-1]
    map_path.write_bytes(last.read_bytes())
    last.rename(last.with_suffix(".restored"))
    return last


# ----------------------------------------------------------------- dark frames
DARK_MIN_FRAC = 0.004                    # hot if >= 0.4 % of the raw range above its neighbours
DARK_MAX_LEVEL = 0.02                    # median above 2 % (or its brightest 1 % above 6 %): not dark


def dark_one(path):
    """(path, key, lin, iso, exposure, level, error) for one dark frame."""
    H = _hp()
    path = str(path)
    try:
        import ir_meta as M
        try:
            m = M.read(path)
        except Exception:
            m = {}
        fr = H.RawFrame(path)
        try:
            if not fr.bayer:
                return path, None, None, None, None, None, "not a Bayer sensor", ""
            mos = fr.mosaic
            rng = max(1.0, fr.white - fr.black)
            sample = mos[::7, ::7]
            level = max(float(np.median(sample) - fr.black) / rng,               # a dark frame is dark everywhere:
                        float(np.percentile(sample, 99) - fr.black) / rng / 3)    # no lamps, no bright sky
            hit = H.detect_raw(fr, 8.0, DARK_MIN_FRAC)
            ys, xs = np.nonzero(hit)
            lin = (ys.astype(np.int64) * mos.shape[1] + xs).astype(np.int32)
            iso = m.get("iso")
            return (path, fr.key, lin, int(iso) if iso else -1, float(m.get("exposure") or -1), level, None,
                    str(m.get("camera") or m.get("model") or ""))
        finally:
            fr.close()
    except Exception as e:
        return path, None, None, None, None, None, f"{type(e).__name__}: {e}", ""


def _setting(iso, exposure):
    e = float(exposure or -1)
    return (int(iso or -1), round(e, 4) if e > 0 else -1)


def _shutter(e):
    if e <= 0:
        return "?"
    return f"1/{round(1 / e)} s" if e < 0.5 else f"{e:g} s"


def darks_proposal(folders, maps, progress=None, stop=None, workers=None, recursive=True):
    """Read the dark frames in `folders` (lens or body cap on) and propose map lists for their camera:
    always-hot = hot in half the frames of 2+ settings (or of all the frames); sometimes-hot = hot in half
    the frames of one setting with 3+ frames (e.g. only in long exposures). Merged with `maps`
    (nothing removed). Same dict as propose()."""
    import concurrent.futures as cf
    import multiprocessing as mp
    H = _hp()
    files = list_raws(folders, recursive)
    total = len(files)
    say_lines = []

    def say(s=""):
        say_lines.append(s)

    if progress:
        progress(0, total, "")
    res = []
    n = workers or max(1, min(12, (os.cpu_count() or 2) - 2))
    if total:
        if n <= 1 or total < 4:
            for i, p in enumerate(files):
                if stop is not None and stop.is_set():
                    break
                res.append(dark_one(p))
                if progress:
                    progress(i + 1, total, Path(p).name)
        else:
            with cf.ProcessPoolExecutor(max_workers=n, mp_context=mp.get_context("spawn")) as ex:
                futs = [ex.submit(dark_one, str(p)) for p in files]
                try:
                    for fu in cf.as_completed(futs):
                        res.append(fu.result())
                        if progress:
                            progress(len(res), total, Path(res[-1][0]).name)
                        if stop is not None and stop.is_set():
                            break
                finally:
                    for fu in futs:
                        fu.cancel()
    bad = [r for r in res if r[1] is None]
    light = [r for r in res if r[1] is not None and r[5] > DARK_MAX_LEVEL]
    good = [r for r in res if r[1] is not None and r[5] <= DARK_MAX_LEVEL]
    say(f"Read {len(res)} of {total} RAW files" + (" (stopped)" if len(res) < total else "") + ".")
    if bad:
        say(f"  {len(bad)} couldn't be read, e.g. {Path(bad[0][0]).name}: {bad[0][6]}")
    if light:
        say(f"  {len(light)} left out because they aren't dark (light got in), e.g. {Path(light[0][0]).name}.")
    new_maps = {k: v.copy() for k, v in maps.items()}
    added, cams, checked = {}, {}, 0
    for key in sorted({r[1] for r in good}):
        rows = [r for r in good if r[1] == key]
        models = sorted({r[7] for r in rows if r[7]})
        if models:
            cams[key] = models[0]
        w, h = (int(v) for v in key.split("_")[1].split("x"))
        npx = w * h
        groups = {}
        for r in rows:
            groups.setdefault(_setting(r[3], r[4]), []).append(r)
        total_cnt = np.zeros(npx, np.int32)
        half_in = np.zeros(npx, np.int16)                    # settings where the photosite is hot in half the frames
        half_in_big = np.zeros(npx, np.int16)                # ... of settings with 3+ frames
        say(f"\n{key}{' (' + cams[key] + ')' if key in cams else ''}: {len(rows)} dark frames "
            f"in {len(groups)} setting(s):")
        for (iso, e), rs in sorted(groups.items()):
            cnt = np.zeros(npx, np.int32)
            for r in rs:
                np.add.at(cnt, r[2].astype(np.int64), 1)
            total_cnt += cnt
            need = max(2, int(np.ceil(0.5 * len(rs))))             # 2 frames: hot in both
            half = cnt >= need
            if len(rs) >= 2:                                 # a lone frame can't tell hot from noise
                half_in += half
            if len(rs) >= 3:
                half_in_big += half
            say(f"  ISO {iso if iso > 0 else '?'}, {_shutter(e)}: {len(rs)} frame{'s' if len(rs) != 1 else ''}, "
                + (f"{int(half.sum())} hot photosites (in {need} frames or more)" if len(rs) >= 2 else
                   "only one frame - used only together with the others"))
        if len(rows) < 3:
            say("  Too few dark frames: shoot at least 3 (5 per setting is better).")
            continue
        checked += 1
        perm_new = (half_in >= 2) | (total_cnt >= max(2, int(np.ceil(0.5 * len(rows)))))
        inter_new = (half_in_big >= 1) & ~perm_new
        shape = (h, w)
        perm = maps.get(key)
        inter = maps.get(key + H.INTERMITTENT)
        perm = np.zeros(npx, bool) if perm is None else perm.astype(bool).ravel()
        inter = np.zeros(npx, bool) if inter is None else inter.astype(bool).ravel()
        a = perm_new & ~perm
        b = inter_new & ~perm & ~inter & ~perm_new
        say("  A camera new to this map." if key not in maps else
            f"  The map already has {int(perm.sum())} always-hot and {int(inter.sum())} sometimes-hot for it.")
        say(f"  Suggested: +{int(a.sum())} always-hot, +{int(b.sum())} sometimes-hot photosites.")
        if a.any() or b.any():
            new_maps[key] = (perm | a).reshape(shape)
            new_maps[key + H.INTERMITTENT] = ((inter & ~a) | b).reshape(shape)
            added[key] = (int(a.sum()), int(b.sum()))
    ok = bool(added)
    if ok:
        say("\nApplying adds them to the map file. Nothing is removed; the current map is kept as a "
            "backup and can be restored with Undo. Then use \"Learn from new photos\" with ordinary "
            "photos from the same camera to find the spots that only show up sometimes.")
    elif checked:
        say("\nNothing to add: the map already has these photosites.")
    elif good:
        pass
    else:
        say("\nNo dark frames found. Shoot RAW with the body or lens cap on, long-exposure noise "
            "reduction off.")
    return {"maps": new_maps if ok else None, "added": added, "ok": ok, "text": "\n".join(say_lines),
            "meta": {f"camera_{k}": v for k, v in cams.items() if k in added}, "note": "from dark frames"}
