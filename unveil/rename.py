"""Renaming many photos at once (no GUI).

A photo is renamed together with everything that belongs to it: the JPEG shot with a RAW, its
.xmp sidecar and what other programs keep beside it, and what Unveil remembers under its name
(edit, history, filter tag, blur check, cleaning history). The files' contents aren't changed,
except for the photo's name inside its sidecar.

plan() works out the new names, run() gives them, and run() on what it returns as "undo" takes
them back. Whatever else keeps something by a photo's path joins in at follow().
"""
from __future__ import annotations

import html
import os
import re
import time
from collections import namedtuple
from pathlib import Path

from . import albums
from . import core
from . import develop_store as DS
from . import edit_history as EH
from . import keywords as KW
from . import library as LB
from . import my_lenses as ML
from . import people as PP, places as PL
from . import stacks as ST
from .core import H
from ir_files import plain_reason

MEDIA = LB.PHOTO_EXTS | H.VIDEO_EXTS
# what other programs and cameras keep beside a photo under its name without the ending
BESIDE = {".xmp", ".dop", ".pp3", ".wav", ".thm", ".lrv"}
PARTS = [("name", "Original name"), ("number", "Number"), ("date", "Date taken"), ("time", "Time taken"),
         ("camera", "Camera"), ("filter", "Filter")]
FIRST = "{date}_{number}"
SHOWN, TAKEN = "shown", "taken"         # what the numbers follow: the order in the Library, or the time taken
LONGEST = 180                           # bytes in a name; the ending and ".xmp" come on top (255 is the limit)
SAVE_EVERY = 25                         # photos, between saving tags and the like
_PART = re.compile(r"\{([^{}]*)\}")
_BAD = '<>:"/\\|?*'
_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", re.I)
_COPY = re.compile(r"(.+)_\d\d(\.[^.]+)$")       # Darktable's duplicates: DSC_0001_01.NEF(.xmp)
_WAITS = (0.1, 0.3, 0.6, 1.0, 2.0) if os.name == "nt" else ()

Row = namedtuple("Row", "files names")  # the files of one photo, and the file names they get


def _low(name):
    return name.casefold()


def _stem_key(path):
    return str(path.parent), _low(path.stem)


# ================================================================ the names
def problem(pattern):
    """What is wrong with a pattern, in a sentence, or ""."""
    unknown = [p for p in _PART.findall(pattern) if p not in dict(PARTS)]
    if unknown:
        return f"There is no part called {{{unknown[0]}}}: use the buttons to add one."
    rest = _PART.sub("", pattern)
    if "{" in rest or "}" in rest:
        return "A { or } is left over."
    bad = [c for c in rest if c in _BAD or not c.isprintable()]
    if bad:
        return f"File names can't contain {bad[0]}" if bad[0].isprintable() else "File names can't contain that character."
    if not pattern.strip(" ."):
        return "Type a name, or add a part with the buttons."
    return ""


def needs_reading(pattern, order=SHOWN):
    """Whether the photos themselves must be read for these names."""
    return order == TAKEN or bool({"date", "time", "camera"} & set(_PART.findall(pattern)))


def read(path):
    """{"taken": "2026-12-24 10:30:00", "sure": False if that is only the file's own date, "camera"}."""
    m = {}
    if Path(path).suffix.lower() not in H.VIDEO_EXTS:
        try:
            import ir_meta
            m = ir_meta.read(path)
        except Exception as e:                          # damaged: it can still be renamed
            core.alog(f"Rename: nothing read from {path}: {e}", "warning")
    t = re.match(r"(\d{4})\D(\d\d)\D(\d\d)\D+(\d\d)\D(\d\d)\D(\d\d)", str(m.get("taken") or ""))
    if t and t.group(1) != "0000":
        return {"taken": "{}-{}-{} {}:{}:{}".format(*t.groups()), "sure": True, "camera": m.get("camera") or ""}
    try:
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.stat(path).st_mtime))
    except (OSError, ValueError):
        when = ""
    return {"taken": when, "sure": False, "camera": m.get("camera") or ""}


def _clean(text):
    """Text from a photo as part of a file name."""
    return "".join("-" if c in _BAD else c for c in text if c.isprintable()).strip()


def _fill(pattern, values):
    """The pattern with its parts filled in; an empty part takes one separator with it."""
    for part in dict(PARTS):
        mark = "{" + part + "}"
        if not values.get(part):
            pattern = re.sub(r"(?<=.)[ _-]" + re.escape(mark) + "|^" + re.escape(mark) + "[ _-]?", "", pattern)
    return _PART.sub(lambda m: values.get(m.group(1)) or "", pattern).strip().rstrip(". ")


def _filter(tag):
    return f"{tag}nm" if (tag or "").isdigit() else _clean(tag or "")


def photos_of(entries):
    """Library entries as [(files, filter tag)], in their order. Files with the same name and
    another ending (a RAW and its JPEG, also when they are shown apart) are one photo."""
    out = {}
    for e in entries:
        for f in (e["path"], e.get("twin")):
            if f:
                files, _tag = out.setdefault(_stem_key(Path(f)), ([], e.get("tag") or ""))
                if Path(f) not in files:
                    files.append(Path(f))
    return list(out.values())


def _names(files, stem):
    return tuple(stem + f.suffix for f in files)


def books_of(photos):
    """What plan() needs to know about the folders of photos_of(). Raises OSError."""
    return _books(f for files, _tag in photos for f in files)


def plan(entries, pattern, start=1, digits=4, order=SHOWN, about=None, books=None):
    """The new names. about: {str(first file of a photo): read()} where needs_reading().
    books: from books_of(), to work out names again and again without reading the folders each time.
    Returns {"rows": [Row], "changed": photos that get another name, "taken": names that were in
    use and got _2 behind them, "unsure": photos whose own date is unknown, "problem": ""}."""
    photos, about = photos_of(entries), about or {}
    if order == TAKEN:
        photos.sort(key=lambda p: ((about.get(str(p[0][0])) or {}).get("taken") or "9", _low(p[0][0].name)))
    out = {"rows": [], "changed": 0, "taken": 0, "unsure": 0, "problem": problem(pattern)}
    if out["problem"]:
        return out
    parts, wanted = set(_PART.findall(pattern)), []
    for i, (files, tag) in enumerate(photos):
        a, old = about.get(str(files[0])) or {}, files[0].stem
        day, _, clock = (a.get("taken") or "").partition(" ")
        name = _fill(pattern, {"name": old, "number": str(start + i).zfill(digits), "date": day,
                               "time": clock.replace(":", ""), "camera": _clean(a.get("camera") or ""),
                               "filter": _filter(tag)}) or old
        if _RESERVED.match(name):
            name = "_" + name
        if len(name.encode("utf-8")) > LONGEST:
            out["problem"] = f"The name for {files[0].name} is too long."
        if name.startswith("."):
            out["problem"] = "A name that starts with a dot is hidden on Linux: put something before it."
        out["unsure"] += bool({"date", "time"} & parts or order == TAKEN) and not a.get("sure")
        wanted.append(name)
    if out["problem"]:
        return out
    books, used = books or books_of(photos), set()
    keeps = [all(f.stem == name for f in files) for (files, _t), name in zip(photos, wanted)]
    for (files, _t), keep in zip(photos, keeps):          # these have their name already: no other photo gets it
        if keep:
            used.add(_stem_key(files[0]))
    for (files, _t), name, keep in zip(photos, wanted, keeps):
        if not keep:
            folder, stem, k = files[0].parent, name, 1
            while (str(folder), _low(stem)) in used or books[folder].taken(files, _names(files, stem)):
                k += 1
                stem = f"{name}_{k}"
            used.add((str(folder), _low(stem)))
            out["taken"] += k > 1
            out["changed"] += 1
            name = stem
        out["rows"].append(Row(tuple(files), _names(files, name)))
    return out


# ================================================================ what is in the folders
class _Book:
    """The files in one folder: which belong to a photo, and which names are free."""

    def __init__(self, folder, moving):
        self.folder = folder
        self.names = os.listdir(folder)
        every, self.under, self.stems = {_low(n) for n in self.names}, {}, {}
        for n in self.names:
            base, ext = os.path.splitext(n)
            self.under.setdefault(_low(base), []).append(n)         # DSC_0001.NEF.xmp under dsc_0001.nef
            m = _COPY.match(base)
            if ext.lower() == ".xmp" and m and _low(base) not in every:
                self.under.setdefault(_low(m.group(1) + m.group(2)), []).append(n)
            if ext.lower() in MEDIA:
                self.stems.setdefault(_low(base), []).append(n)
        moving = {f.name for f in moving}
        self.stay = {k: [n for n in v if n not in moving] for k, v in self.stems.items()}
        going = moving | {n for f in moving for n in self._beside(Path(f))}
        left = [n for n in self.names if n not in going]
        self.busy = {_low(n) for n in left}
        self.busy_under = {_low(os.path.splitext(n)[0]) for n in left}
        self.busy_stems = {_low(os.path.splitext(n)[0]) for n in left
                           if os.path.splitext(n)[1].lower() in MEDIA | BESIDE}

    def _beside(self, f):
        """The names of the files that go with a photo or video file."""
        out = [n for n in self.under.get(_low(f.name), ()) if os.path.splitext(n)[1].lower() not in MEDIA]
        # DSC_0001.xmp belongs to the RAW: it stays when only the JPEG shot with it is renamed
        if H.is_raw(f) or not self.stay.get(_low(f.stem)):
            out += [n for n in self.under.get(_low(f.stem), ()) if os.path.splitext(n)[1].lower() in BESIDE]
        return out

    def taken(self, files, names, alone=True):
        """Whether a photo can't have these names because of a file that isn't being renamed.
        alone: nor if it would then look like the RAW or JPEG of another photo."""
        stem = _low(Path(names[0]).stem)
        if alone and stem != _low(files[0].stem) and stem in self.busy_stems:
            return True
        return any(_low(n) in self.busy or _low(n) in self.busy_under for n in names)

    def moves(self, files, names):
        """[(name now, new name)] of a photo's files and those that go with them."""
        out = {}
        for f, name in zip(files, names):
            stem = Path(name).stem
            out[f.name] = name
            for n in self._beside(f):
                if _low(n).startswith(_low(f.name) + "."):
                    out[n] = name + n[len(f.name):]
                else:                                   # DSC_0001.xmp, DSC_0001_01.NEF.xmp
                    out[n] = stem + n[len(f.stem):]
        return [(a, b) for a, b in out.items() if a != b]


def _books(files):
    by = {}
    for f in files:
        by.setdefault(f.parent, []).append(f)
    return {folder: _Book(folder, fs) for folder, fs in by.items()}


# ================================================================ renaming
def _same_name(a, b):
    """Only capitals differ: on Windows the new name then seems to exist already."""
    return a.parent == b.parent and _low(a.name) == _low(b.name)


def _rename(a, b):
    """os.rename, but never over another file; waits for a program that is reading the photo."""
    for wait in (*_WAITS, None):
        if os.path.lexists(b) and not (_same_name(a, b) and os.path.samefile(a, b)):
            raise FileExistsError(f"there is another file called {b.name}")
        try:
            os.rename(a, b)
            return
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)


def _name_in_sidecar(path, old, new):
    """The photo's own name, which its sidecar mentions."""
    try:
        text = path.read_bytes()
        for a, b in ((html.escape(old), html.escape(new)), (old, new)):
            now = re.sub(rb'(xmpMM:DerivedFrom(?:\s*=\s*"|>))' + re.escape(a.encode("utf-8")) + rb'(?=["<])',
                         lambda m: m.group(1) + b.encode("utf-8"), text)
            if now != text:
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_bytes(now)
                tmp.replace(path)
                return
    except OSError as e:                                # it is only a note: the sidecar works without it
        core.alog(f"Rename: {path.name} still mentions {old}: {e}", "warning")


def _move_edit(a, b):
    DS.renamed(a, b)
    try:
        EH.renamed(a, b)
    except OSError:
        DS.renamed(b, a)
        raise


def _step(moves):
    """Rename one photo's files and its edit: all of them, or none if one can't be. moves: [(from, to)]."""
    done, edits = [], []
    with LB.SIDECAR_LOCK:
        try:
            for a, b in moves:
                _rename(a, b)
                done.append((a, b))
            for a, b in moves:
                if a.suffix.lower() in MEDIA:
                    _move_edit(a, b)
                    edits.append((a, b))
        except OSError:
            for undo, pairs in ((_move_edit, edits), (_rename, done)):
                for a, b in reversed(pairs):
                    try:
                        undo(b, a)
                    except OSError as e:
                        core.alog(f"Rename: {b} couldn't be put back as {a.name}: {e}", "error")
            raise
        for a, b in moves:
            if b.suffix.lower() == ".xmp":
                old, new = Path(a.stem), Path(b.stem)       # DSC_0001.NEF.xmp is about DSC_0001.NEF
                if old.suffix:
                    copy = _COPY.match(old.name), _COPY.match(new.name)
                    _name_in_sidecar(b, old.name, new.name)
                    if all(copy):
                        _name_in_sidecar(b, *("".join(m.groups()) for m in copy))


class _Moved:
    """{path before: path now} over several steps, so that a swap comes out right."""

    def __init__(self):
        self.first = {}                                 # path now -> path before

    def add(self, pairs):
        came = [(self.first.pop(str(a), str(a)), str(b)) for a, b in pairs]
        self.first.update({b: a for a, b in came})

    def net(self):
        return {a: b for b, a in self.first.items() if a != b}


def run(rows, progress=None):
    """Give photos their new names. rows: from plan(), or "undo" from an earlier run.
    Photos that take over each other's names are done in the right order, by way of a passing
    name if they swap. A photo that can't be renamed keeps its name; the others go on.
    Returns {"moved": {old path: new path} of photos and videos, "photos": how many were renamed,
    "failed": [(name, reason)], "problems": [what couldn't be updated], "undo": rows}."""
    out = {"moved": {}, "photos": 0, "failed": [], "problems": [], "undo": []}
    rows = [Row(tuple(Path(f) for f in r.files), tuple(r.names)) for r in rows]
    rows = [r for r in rows if any(f.name != name for f, name in zip(*r))]
    try:
        books = _books(f for r in rows for f in r.files)
    except OSError as e:
        out["failed"] = [(r.files[0].name, plain_reason(e)) for r in rows]
        return out
    todo, refused, everything, unsaved = {}, set(), _Moved(), _Moved()
    n, count = len(rows), 0

    def fail(files, why):
        out["failed"].append((files[0].name, why))
        refused.add(_stem_key(files[0]))

    for r in rows:
        folder = r.files[0].parent
        # (undo may bring a RAW back to its JPEG)
        if books[folder].taken(r.files, r.names, alone=False):
            fail(r.files, "another file has that name already")
            continue
        todo[_stem_key(r.files[0])] = {"files": r.files, "goal": (str(folder), _low(Path(r.names[0]).stem)), "moves": [
            (folder / a, folder / b) for a, b in books[folder].moves(r.files, r.names)]}
    stay = [folder / name for folder, b in books.items() for names in b.stay.values() for name in names]

    def note(pairs):
        pairs = [(a, b) for a, b in pairs if a.suffix.lower() in MEDIA]
        everything.add(pairs)
        unsaved.add(pairs)

    def save():
        nonlocal unsaved
        moved, unsaved = unsaved.net(), _Moved()
        if moved:
            for p in follow(moved, stay):
                if p not in out["problems"]:
                    out["problems"].append(p)

    def finish(job):
        """Give one photo its name, now that it is free."""
        nonlocal count
        try:
            if job["goal"] in refused:
                raise OSError("the photo that has that name now couldn't be renamed")
            _step(job["moves"])
            note(job["moves"])
            out["photos"] += 1
        except OSError as e:
            back = job.get("back")
            if back:                                    # from its passing name to the one it had
                try:
                    _step(back)
                    note(back)
                except OSError as e2:
                    core.alog(f"Rename: {job['files'][0]} is now called {back[0][0].name}: {e2}", "error")
            fail(job["files"], plain_reason(e))
        count += 1
        if progress:
            progress(count, n)
        if count % SAVE_EVERY == 0:
            save()

    try:
        while todo:
            chain = [next(iter(todo))]                  # a photo, the one whose name it gets, and so on
            while True:
                nxt = todo[chain[-1]]["goal"]
                if nxt not in todo or nxt == chain[-1]:
                    break
                if nxt in chain:                        # round in a circle: one steps aside
                    _step_aside(todo[nxt], note)
                    break
                chain.append(nxt)
            for key in reversed(chain):
                finish(todo.pop(key))
    finally:
        save()
        out["moved"] = everything.net()
    for r in rows:
        if any(str(f) in out["moved"] for f in r.files):
            out["undo"].append(Row(tuple(Path(out["moved"].get(str(f), f)) for f in r.files),
                                   tuple(f.name for f in r.files)))
    return out


def _step_aside(job, note):
    """Move a photo to a passing name; its moves then start from there."""
    k = 1
    while any(os.path.lexists(a.with_name(f"unveil-{k}-{a.name}")) for a, _b in job["moves"]):
        k += 1
    aside = [(a, a.with_name(f"unveil-{k}-{a.name}")) for a, _b in job["moves"]]
    try:
        _step(aside)
    except OSError:                                     # it is still there: the others say why they can't
        return
    note(aside)
    job["back"] = [(b, a) for a, b in aside]
    job["moves"] = [(t, b) for (_a, t), (_a2, b) in zip(aside, job["moves"])]


# ================================================================ what is kept by a photo's path
def follow(moved, stay=()):
    """Everything outside a photo's own files that knows it by its path. moved: {old: new}, all at
    once, so photos may have swapped names. stay: files that kept a name a renamed one had.
    Returns what couldn't be saved, in words. (The window's own lists: LibraryTab._renamed.)"""
    problems = []

    jobs = [("the filter tags", lambda: LB.tags().renamed(moved, stay)),
            ("the photos' lenses", lambda: ML.store().renamed(moved, stay)), ("the blur check", lambda: core.focus_service().renamed(moved)),
            ("the cleaning history", lambda: H.outputs_renamed(moved)),
            ("the thumbnails", lambda: _thumbnails(moved)), ("the albums", lambda: albums.store().renamed(moved)),
            ("the stacks", lambda: ST.store().renamed(moved)),
            ("the keywords", lambda: KW.renamed(moved)), ("the places", PL.forget),
            ("the people", lambda: PP.store().renamed(moved) if PP.known() else None)]
    for what, job in jobs:
        try:
            job()
        except Exception as e:                          # the photos have their names: the rest still follows
            core.alog(f"Rename: couldn't update {what}: {e}", "error", exc=True)
            problems.append(f"{what} ({plain_reason(e)})")
    return problems


def _thumbnails(moved):
    """Thumbnails on disk go by name, size and date: two photos of a burst can have the last two
    in common, so one must never find the other's picture."""
    from . import ir_thumbs as IT, lenses as LN, review_util as RU
    LB._FP.clear()
    LB._CAMERA.clear()
    LN._META.clear()
    folder = core.data_dir() / "thumbs"
    files = {}
    for old, new in moved.items():
        got = IT.recipe(new)
        for n in RU.SCALES:
            files[RU.thumb_path(new, folder, old, n)] = RU.thumb_path(new, folder, scale=n)
            if got is not None and got[0] == new:
                files[IT._cache_file(got, folder, old, n)] = IT._cache_file(got, folder, scale=n)
    files.pop(None, None)
    pictures = {b: RU.take_thumb(a) for a, b in files.items()}
    for b, data in pictures.items():
        RU.put_thumb(b, data)
