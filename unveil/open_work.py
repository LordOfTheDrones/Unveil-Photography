"""What was open in the tabs, written down while Unveil runs (open_work.json in the data folder), so
that it can be offered again after Unveil or the computer crashed. No GUI here; see restore_window.py.

The file is there only while Unveil runs: closing Unveil takes it away. One that is found at the next
start was left by a crash. It is then kept as open_work_before.json until the user has decided.

The photos and finished edits aren't in it. Those are saved on their own, an edit a moment after the
last change; only a change that hadn't been saved yet is in here."""
from __future__ import annotations

import copy
import threading
import time
from pathlib import Path

from . import core, develop_store as DS
from ir_files import read_json, write_json

TABS = ("Develop", "Clean", "Review", "Library", "Combine")


def _now_path():
    return core.data_dir() / "open_work.json"


def _before_path():
    return core.data_dir() / "open_work_before.json"


# ================================================================ while Unveil runs
class Keeper:
    """Writes the open work down in a thread of its own, when it has changed."""

    def __init__(self):
        self._last = self._next = None
        self._wake = threading.Condition()
        self._ended = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="open-work")
        self._thread.start()

    def keep(self, tabs, running=()):
        """tabs: {tab: what is open in it}. running: what is being worked on, in words."""
        work = {"tabs": tabs, "running": list(running)}
        with self._wake:
            if work != self._last and not self._ended:
                self._last = self._next = work
                self._wake.notify()

    def _run(self):
        while True:
            with self._wake:
                while self._next is None and not self._ended:
                    self._wake.wait()
                if self._ended:
                    return
                work, self._next = self._next, None
            try:
                write(work)
            except (OSError, TypeError, ValueError) as e:
                core.alog(f"The open work couldn't be written down: {e}", "warning")
                with self._wake:
                    self._last = None                # try again next time

    def end(self):
        """Unveil closes as it should: nothing to restore."""
        with self._wake:
            self._ended = True
            self._wake.notify()
        self._thread.join(5)
        _now_path().unlink(missing_ok=True)


_WRITING = threading.Lock()


def write(work):
    with _WRITING:
        write_json(_now_path(), dict(work, version=core.VERSION, when=time.time()))


# ================================================================ at the next start
def _read(path):
    d = read_json(path, log=core.alog) if path.exists() else {}
    tabs, running, when = d.get("tabs"), d.get("running"), d.get("when")
    return {"tabs": {k: v for k, v in tabs.items() if k in TABS and isinstance(v, dict) and v}
            if isinstance(tabs, dict) else {},
            "running": [str(r) for r in running] if isinstance(running, list) else [],
            "when": when if isinstance(when, (int, float)) else 0}


def left_over():
    """What was open when Unveil crashed, or None. Kept until forget(), also over another crash:
    what was open then is added to what the user hadn't decided about."""
    new, old = _read(_now_path()), _read(_before_path())
    crashed = bool(new["tabs"] or new["running"])
    work = {"tabs": {**old["tabs"], **new["tabs"]}, "running": new["running"] if crashed else old["running"],
            "when": new["when"] if crashed else old["when"]}
    if crashed:
        write_json(_before_path(), work)
        _save_edit(new["tabs"].get("Develop") or {})
    _now_path().unlink(missing_ok=True)
    return work if work["tabs"] or work["running"] else None


def forget():
    _before_path().unlink(missing_ok=True)


def _save_edit(d):
    """The last change to the open photo's edit, if the crash came before it was saved."""
    edit, path = d.get("edit"), d.get("edit_of")
    if not (path and isinstance(edit, dict) and isinstance(edit.get("params"), dict)):
        return
    try:
        if DS.saved_at(path) >= float(d.get("edit_at") or 0):       # it was saved after all, or changed since
            return
        DS.put(path, dict(edit, recovered=True))
        core.alog(f"Develop: the last change to {path} was saved after the crash")
    except (OSError, TypeError, ValueError) as e:
        core.alog(f"Develop: the last change to {path} couldn't be saved after the crash: {e}", "warning")


def look(work):
    """A copy of the work that says what is no longer there. Asks the disk for every file, so it
    belongs in a background thread."""
    def there(p, folder=False):
        try:
            return Path(p).is_dir() if folder else Path(p).is_file()
        except (OSError, TypeError, ValueError):
            return False
    work = copy.deepcopy(work)
    tabs = work["tabs"]
    if "Develop" in tabs:
        tabs["Develop"]["gone"] = not there(tabs["Develop"].get("path"))
    d = tabs.get("Clean", {})
    for k in ("files", "hotspot", "learn", "leak"):
        if d.get(k):
            files = [f for f in d[k] if there(f)]
            d["missing"], d[k] = d.get("missing", 0) + len(d[k]) - len(files), files
    if "Library" in tabs and not tabs["Library"].get("album"):
        tabs["Library"]["gone"] = not there(tabs["Library"].get("folder"), True)
    return work


# ================================================================ in words
def _n(n, one="photo"):
    return f"{n} {one}{'' if n == 1 else 's'}"


def _short(text, most=58):
    """A name without spaces doesn't wrap in the window: keep both ends of a long one."""
    text = str(text)
    return text if len(text) <= most else f"{text[:most // 3]}\u2026{text[-(most - most // 3 - 1):]}"


def _develop(d):
    path = Path(str(d.get("path")))
    name, folder = _short(path.name, 40), _short(path.parent)
    if d.get("gone"):
        return f"{name} can't be found now. It was in {folder}", None
    if d.get("loading"):
        return f"{name}, which was just opening. If Unveil closes again when you open it, leave it out", False
    return f"{name}, in {folder}", True


def _clean(d):
    said, files, run = [], d.get("files") or [], d.get("running") or {}
    if files:
        said.append(f"{_n(len(files), 'file')} picked")
    lens = [d.get(k) for k in ("hotspot", "learn", "leak") if d.get(k)]
    if d.get("hotspot"):
        said.append(f"{_n(len(d['hotspot']))} to check for a hotspot")
    if d.get("learn"):
        said.append(f"{_n(len(d['learn']))} to learn a lens from")
    if d.get("leak"):
        said.append(f"{_n(len(d['leak']))} to check for light leaks")
    if d.get("missing"):
        said.append(f"{_n(d['missing'], 'file')} can't be found now")
    if run:
        said.append(stopped(run))
    return ", ".join(said), True if files or run or lens else None


def stopped(run):
    """How far cleaning had got: 'cleaning had got to 5 of 14'."""
    what = {"watch": "watching a folder", "queue": "running the queue"}.get(run.get("mode"), "cleaning")
    if run.get("mode") != "watch" and run.get("total"):
        return f"{what} had got to {run.get('done', 0)} of {run['total']}"
    return f"{what} was stopped"


def _review(d):
    at = f"{_short(Path(d['at']).name, 40)} selected" if d.get("at") else ""
    return ", ".join(x for x in (d.get("show"), at) if x), True


def _library(d):
    said = [f"{_n(len(d['selected']))} selected"] if d.get("selected") else []
    if d.get("search"):
        said.append(f"search for \u201c{_short(d['search'], 40)}\u201d")
    if isinstance(d.get("choice"), dict) and d["choice"]:
        said.append("lens and filter buttons")
    if d.get("gone"):
        return f"{_short(d.get('folder'))} can't be found now", None
    if d.get("folder"):
        said.append(f"in {_short(d['folder'])}")
    return ", ".join(said), True


def _combine(d):
    frames = sum(1 for k in ("uv", "vis", "ir") if d.get(k))
    said = [f"{_n(frames, 'frame')} to combine"] if frames else []
    for key, what in (("stack", "night-sky stack"), ("burst", "night burst"), ("hdr_files", "HDR merge"),
                      ("pano_files", "panorama")):
        if d.get(key):
            said.append(f"{_n(len(d[key]))} for a {what}" if key != "hdr_files" else f"{_n(len(d[key]))} for an {what}")
    return ", ".join(said) or "Your choices", True


_SAY = {"Develop": _develop, "Clean": _clean, "Review": _review, "Library": _library, "Combine": _combine}


def rows(work):
    """[(tab, what was open, tick it?)] for the window. None: it can't be restored now."""
    out = []
    for tab in TABS:
        if tab in work["tabs"]:
            try:
                out.append((tab, *_SAY[tab](work["tabs"][tab])))
            except (KeyError, TypeError, ValueError, AttributeError) as e:
                core.alog(f"Open work of the {tab} tab can't be used: {e}", "warning")
    return out


def when(work, now=None):
    """'today at 14:32', 'yesterday at 9:05' or 'on 24 December at 14:32'; '' if it isn't known."""
    t = work.get("when")
    if not t:
        return ""
    try:
        at, now = time.localtime(t), time.localtime(now)
    except (OSError, OverflowError, ValueError):
        return ""
    days = round((time.mktime((*now[:3], 12, 0, 0, 0, 0, -1)) - time.mktime((*at[:3], 12, 0, 0, 0, 0, -1))) / 86400)
    day = {0: "today", 1: "yesterday"}.get(days, f"on {at.tm_mday} {time.strftime('%B', at)}")
    return f"{day} at {at.tm_hour}:{at.tm_min:02d}"
