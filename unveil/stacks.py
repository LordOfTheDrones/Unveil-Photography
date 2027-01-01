"""Stacks (no GUI): photos that belong together, such as a burst, shown as one in the Library until the stack is opened.

A stack only remembers where its photos are, the one on top first. Nothing is written next to them. A photo is in one stack
at most. They are kept in the data folder (stacks.json). A RAW and its JPEG are both in the list, and count as one photo.

When Unveil itself renames or moves photos: store().renamed({old path: new path})."""
from __future__ import annotations

import calendar
import threading
import time
import uuid
from pathlib import Path

from . import albums as AL
from . import core
from ir_files import read_json, write_json

GAPS = (1, 2, 3, 5, 10, 30, 60)     # seconds between the photos of a burst, to choose from
USUAL_GAP = 2


class StackStore:
    """Every change is written at once; one that can't be saved raises OSError and changes nothing."""

    def __init__(self, path=None):
        self.path = Path(path or core.data_dir() / "stacks.json")
        self.lock = threading.RLock()
        saved, stacks, seen = read_json(self.path, log=core.alog).get("stacks"), {}, set()
        for s in saved if isinstance(saved, list) else []:
            photos = s.get("photos") if isinstance(s, dict) else None
            if not isinstance(photos, list) or not isinstance(s.get("id"), str) or not s["id"] or s["id"] in stacks:
                continue
            new = []
            for p in photos:
                if isinstance(p, str) and p and AL.key(p) not in seen:
                    seen.add(AL.key(p))
                    new.append(p)
            stacks[s["id"]] = new
        self._set(self._proper(stacks))

    @staticmethod
    def _proper(stacks):
        """Without the ones that are left with a single photo."""
        return {i: p for i, p in stacks.items() if len(p) > 1 and len(AL.pairs(p)) > 1}

    def _set(self, stacks):
        self._stacks = stacks                      # id -> its files; replaced, never changed
        self._at = {AL.key(p): (i, n) for i, photos in stacks.items() for n, p in enumerate(photos)}

    def _save(self, stacks):
        if stacks != self._stacks:
            write_json(self.path, {"stacks": [{"id": i, "photos": p} for i, p in stacks.items()]})
            self._set(stacks)

    def __len__(self):
        return len(self._stacks)

    def place(self, *keys):
        """(stack, how far from its top) of a photo by albums.key() of its files, or None."""
        found = [self._at[k] for k in keys if k in self._at]
        return min(found, key=lambda x: x[1]) if found else None

    def of(self, path):
        """The id of a photo's stack, or None."""
        got = self._at.get(AL.key(path))
        return got and got[0]

    def files(self, id_):
        return list(self._stacks.get(id_, ()))

    def _without(self, stacks, files):
        gone = {AL.key(f) for f in files}
        hit = {self._at[k][0] for k in gone if k in self._at}
        return {i: [p for p in photos if AL.key(p) not in gone] if i in hit else photos for i, photos in stacks.items()}

    def make(self, groups):
        """A stack of each group of files, the one on top first. They leave the stacks they were in. Returns the new ids."""
        with self.lock:
            groups = [list({AL.key(f): str(f) for f in g}.values()) for g in groups]
            new = self._proper({uuid.uuid4().hex[:12]: g for g in groups})
            if new:
                self._save({**self._proper(self._without(self._stacks, [f for g in new.values() for f in g])), **new})
            return list(new)

    def take_out(self, files):
        """These photos are in no stack any more; one that is left with a single photo goes too."""
        with self.lock:
            self._save(self._proper(self._without(self._stacks, files)))

    def put_on_top(self, files):
        """This photo (with its JPEG) goes on top of its stack."""
        with self.lock:
            keys = {AL.key(f) for f in files}
            id_ = (self.place(*keys) or ("",))[0]
            if id_:
                mine = [p for p in self._stacks[id_] if AL.key(p) in keys]
                self._save({**self._stacks, id_: mine + [p for p in self._stacks[id_] if AL.key(p) not in keys]})

    def kept(self):
        """All there is, for put_back()."""
        return self._stacks

    def put_back(self, kept):
        with self.lock:
            self._save(kept)

    def renamed(self, moves):
        """Files have another name or folder now, {old path: new path}, all at once: two may have swapped names."""
        moves = {AL.key(a): str(b) for a, b in moves.items()}
        with self.lock:
            self._save({i: [moves.get(AL.key(p), p) for p in photos] for i, photos in self._stacks.items()})


_STORE = None


def store():
    global _STORE
    if _STORE is None:
        _STORE = StackStore()
    return _STORE


# ------------------------------------------------------------------ bursts
def seconds(taken):
    """"2026:12:22 11:30:07" as a number of seconds, or None."""
    try:
        return calendar.timegm(time.strptime(taken, "%Y:%m:%d %H:%M:%S"))
    except (TypeError, ValueError):
        return None


def bursts(photos, gap=USUAL_GAP):
    """photos: [(anything, when it was taken, what must be the same: folder and camera)]. Returns lists of two or more that
    were taken at most `gap` seconds after one another, each in the order they were taken."""
    by = {}
    for i, (x, taken, same) in enumerate(photos):
        t = seconds(taken)
        if t is not None:
            by.setdefault(same, []).append((t, i, x))
    out = []
    for rows in by.values():
        rows.sort(key=lambda r: r[:2])
        run = rows[:1]
        for r in rows[1:]:
            if r[0] - run[-1][0] > gap:
                out.append(run)
                run = []
            run.append(r)
        out.append(run)
    return [[x for _t, _i, x in run] for run in sorted(out, key=lambda run: run[0][1]) if len(run) > 1]


# ------------------------------------------------------------------ what is shown
def fold(entries, place, opened):
    """(the photos to show, how many are out of sight in closed stacks, where each photo of `tops` is now, tops).

    entries: the photos that may be shown, in order. place(entry): (stack, how far from its top) or None. opened: the stacks
    that are open. A stack is where its top photo is; the others follow in the stack's own order. Each entry gets "stack":
    None, or {"id", "n": photos, "at": 0 for the top, "open"}. A stack of which only one photo may be shown is just a photo."""
    groups = {}
    for e in entries:
        e["stack"] = None
        p = place(e)
        if p is not None:
            groups.setdefault(p[0], []).append((p[1], e))
    groups = {i: [e for _n, e in sorted(g, key=lambda x: x[0])] for i, g in groups.items() if len(g) > 1}
    for i, g in groups.items():
        for n, e in enumerate(g):
            e["stack"] = {"id": i, "n": len(g), "at": n, "open": i in opened}
    rows, tops, starts = [], [], []
    for e in entries:
        s = e["stack"]
        if s is None or not s["at"]:
            tops.append(e)
            starts.append(len(rows))
            rows += groups[s["id"]] if s and s["open"] else [e]
    return rows, len(entries) - len(rows), starts, tops
