"""Smart albums (no GUI): albums that fill themselves. One remembers filters and where to look, and shows whatever fits
them when it is opened.

They are kept in the data folder (smart_albums.json), apart from the ordinary albums, so an older Unveil leaves them alone.
What one shows:
  {"where": "" for every folder in the Library, or one folder with those inside it,
   "show": a key of SHOW, "search": words, "choice": what is chosen on the filter buttons (library_view.Choice),
   "names": {lens: its name}, for lenses that aren't among the photos that are open}"""
from __future__ import annotations

import threading
import uuid
from pathlib import Path

from . import albums as AL
from . import core
from . import library_view as LV
from ir_files import read_json, write_json

# how the lines of the Library's Show list are kept, in their order (the last one, a similar-photo search, can't be)
SHOW = ("", "untagged", "uncleaned", "cleaned", "blurry", "edited", "stars1", "stars3", "rejected", "labelled")
MARK = "smart-"                     # its ids start with this: one can't be taken for an ordinary album


def tidy(rules):
    """Rules as they are kept, whatever was given."""
    r = rules if isinstance(rules, dict) else {}
    choice = LV.Choice()
    choice.restore(r.get("choice"))
    choice.off = False
    text = lambda k: r[k] if isinstance(r.get(k), str) else ""  # noqa: E731
    lenses, names = choice.on["lens"], r.get("names")
    return {"where": text("where"), "show": text("show") if text("show") in SHOW else "", "search": " ".join(text("search").split()),
            "choice": choice.saved(), "names": {k: v for k, v in names.items() if k in lenses and isinstance(v, str)}
            if isinstance(names, dict) else {}}


def same(a, b):
    """Do two sets of rules show the same photos?"""
    a, b = tidy(a), tidy(b)
    for r in (a, b):
        r.pop("names")
        for g in (r["choice"] or {}).values():
            if isinstance(g, dict) and not g["on"]:
                g["hide"] = False
    return dict(a, where=AL.key(a["where"]) if a["where"] else "") == dict(b, where=AL.key(b["where"]) if b["where"] else "")


def in_words(rules, shows=()):
    """What the photos of an album have in common, a line for each. shows: the Library's Show list."""
    r, out = tidy(rules), []
    if r["show"]:
        i = SHOW.index(r["show"])
        out.append(shows[i] if i < len(shows) else r["show"])
    choice = LV.Choice()
    choice.restore(r["choice"])
    for g, name in LV.GROUPS.items():
        if choice.on[g]:
            have = LV.toggles([], choice, g, r["names"])
            out.append(f"{name}{', all except' if choice.hide[g] else ''}: " + ", ".join(LV.words(g, v, r["names"])[0] for v, _n in have))
    if choice.date:
        out.append(f"Taken: {LV.day_name(choice.date)}")
    if r["search"]:
        out.append(f"Search: {r['search']}")
    return out


class SmartStore:
    """Every change is written at once; one that can't be saved raises OSError and changes nothing."""

    def __init__(self, path=None):
        self.path = Path(path or core.data_dir() / "smart_albums.json")
        self.lock = threading.RLock()
        self._albums = {}                          # id -> {"name", "rules"}
        saved = read_json(self.path, log=core.alog).get("albums")
        for a in saved if isinstance(saved, list) else []:
            if isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"].startswith(MARK) and a["id"] not in self._albums:
                name = AL.clean_name(a["name"] if isinstance(a.get("name"), str) else "") or "Smart album"
                self._albums[a["id"]] = {"name": name, "rules": tidy(a.get("rules"))}

    def _save(self, albums):
        write_json(self.path, {"albums": [dict(a, id=i) for i, a in albums.items()]})
        self._albums = albums

    def all(self):
        """[(id, name)] by name."""
        return sorted(((i, a["name"]) for i, a in self._albums.items()), key=lambda x: AL._same(x[1]))

    def has(self, id_):
        return id_ in self._albums

    def name(self, id_):
        return self._albums.get(id_, {}).get("name", "")

    def rules(self, id_):
        return tidy(self._albums.get(id_, {}).get("rules"))

    def find(self, name):
        return next((i for i, a in self._albums.items() if AL._same(a["name"]) == AL._same(name)), None)

    def free_name(self, name, own=None):
        """The name as it will be kept; ValueError says why a smart album can't have it."""
        name = AL.clean_name(name)
        if not name:
            raise ValueError("Type a name for the album.")
        if self.find(name) not in (None, own):
            raise ValueError(f"There is already an album called '{self.name(self.find(name))}'.")
        return AL.store().free_name(name)

    def create(self, name, rules):
        with self.lock:
            name, id_ = self.free_name(name), MARK + uuid.uuid4().hex[:12]
            self._save({**self._albums, id_: {"name": name, "rules": tidy(rules)}})
            return id_

    def change(self, id_, name=None, rules=None):
        with self.lock:
            if id_ not in self._albums:
                raise ValueError("That album isn't there any more.")
            a = dict(self._albums[id_])
            if name is not None:
                a["name"] = self.free_name(name, id_)
            if rules is not None:
                a["rules"] = tidy(rules)
            if a != self._albums[id_]:
                self._save({**self._albums, id_: a})

    def delete(self, id_):
        """Forget it. The photos aren't touched."""
        with self.lock:
            if id_ in self._albums:
                self._save({i: a for i, a in self._albums.items() if i != id_})


_STORE = None


def store():
    global _STORE
    if _STORE is None:
        _STORE = SmartStore()
    return _STORE
