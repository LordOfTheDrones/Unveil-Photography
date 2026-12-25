"""Albums (no GUI): named lists of photos from any folder.

An album only remembers where its photos are. Nothing is copied, moved or written next to
them, and a photo can be in many albums. They are kept in the data folder (albums.json), in
the order the photos were added. A photo that can't be found (renamed in another program, or
on a drive that isn't connected) stays in its albums until it is removed.

When Unveil itself renames or moves photos: store().renamed({old path: new path}).
"""
from __future__ import annotations

import os
import threading
import unicodedata
import uuid
from pathlib import Path

from . import core
from . import library as LB
from ir_files import read_json, write_json

LONGEST = 80                      # characters in a name


def key(path):
    """What makes two paths the same file."""
    return os.path.normcase(os.path.abspath(str(path)))


def clean_name(text):
    """A name as it is kept: one line, no spaces around it, not too long."""
    text = "".join(c if c.isprintable() else " " for c in str(text))
    return " ".join(text.split())[:LONGEST].strip()


def _same(name):
    return unicodedata.normalize("NFC", name).casefold()


def pairs(files, together=True):
    """[(photo, its JPEG or None)] in the order given. together: a RAW and the JPEG the camera
    saved with it, in the same folder, are one photo."""
    files = [Path(f) for f in files]
    if not together:
        return [(f, None) for f in files]
    folders, place = {}, {}
    for i, f in enumerate(files):
        folders.setdefault(key(f.parent), []).append(f)
        place[f] = i
    out = [p for group in folders.values() for p in LB.pair_up(group)]
    return sorted(out, key=lambda p: min(place[f] for f in p if f))


class AlbumStore:
    """Every change is written at once; one that can't be saved raises OSError and changes nothing."""

    def __init__(self, path=None):
        self.path = Path(path or core.data_dir() / "albums.json")
        self.lock = threading.RLock()
        self._albums = {}                          # id -> {"name", "photos"}; replaced, never changed
        self._keys = {}                            # id -> the key() of each photo
        saved = read_json(self.path, log=core.alog).get("albums")
        for a in saved if isinstance(saved, list) else []:
            if not isinstance(a, dict) or not isinstance(a.get("id"), str) or not a["id"] or a["id"] in self._albums:
                continue
            name, photos = a.get("name"), a.get("photos")
            photos = [p for p in photos if isinstance(p, str) and p] if isinstance(photos, list) else []
            self._albums[a["id"]] = {"name": self._free(clean_name(name if isinstance(name, str) else "") or "Album"),
                                     "photos": self._once(photos)}
        self._index()

    @staticmethod
    def _once(photos):
        out = {}
        for p in photos:
            out.setdefault(key(p), p)
        return list(out.values())

    def _free(self, name):
        """This name, with a number if a damaged or edited file has it twice."""
        n, out = 1, name
        while self.find(out):
            n += 1
            out = f"{name} ({n})"
        return out

    def _index(self):
        self._keys = {i: {key(p) for p in a["photos"]} for i, a in self._albums.items()}

    def _save(self, albums):
        write_json(self.path, {"albums": [dict(a, id=i) for i, a in albums.items()]})
        self._albums = albums
        self._index()

    # ------------------------------------------------------------ looking
    def all(self):
        """[(id, name)] by name."""
        return sorted(((i, a["name"]) for i, a in self._albums.items()), key=lambda x: _same(x[1]))

    def name(self, id_):
        """The album's name, "" if there is no such album."""
        return self._albums.get(id_, {}).get("name", "")

    def find(self, name):
        """The id of the album with this name (capitals don't matter), or None."""
        return next((i for i, a in self._albums.items() if _same(a["name"]) == _same(name)), None)

    def photos(self, id_):
        return list(self._albums.get(id_, {}).get("photos", ()))

    def count(self, id_, together=True):
        return len(pairs(self.photos(id_), together))

    def has(self, id_, path):
        return key(path) in self._keys.get(id_, ())

    def names_of(self, files):
        """The names of the albums that hold any of these files."""
        keys = {key(f) for f in files}
        return [name for i, name in self.all() if keys & self._keys[i]]

    # ------------------------------------------------------------ changing
    def create(self, name, files=()):
        """A new album; returns its id. ValueError: no name, or one that is taken."""
        with self.lock:
            name = self.free_name(name)
            id_ = uuid.uuid4().hex[:12]
            self._save({**self._albums, id_: {"name": name, "photos": self._once([str(f) for f in files])}})
            return id_

    def rename(self, id_, name):
        with self.lock:
            name = self.free_name(name, id_)
            self._change(id_, name=name)

    def free_name(self, name, own=None):
        """The name as it will be kept; ValueError says why an album can't have it."""
        name = clean_name(name)
        if not name:
            raise ValueError("Type a name for the album.")
        if self.find(name) not in (None, own):
            raise ValueError(f"There is already an album called '{self.name(self.find(name))}'.")
        return name

    def _change(self, id_, **new):
        if id_ not in self._albums:
            raise ValueError("That album isn't there any more.")
        if any(self._albums[id_][k] != v for k, v in new.items()):
            self._save({**self._albums, id_: {**self._albums[id_], **new}})

    def delete(self, id_):
        """Forget an album. Its photos aren't touched."""
        with self.lock:
            if id_ in self._albums:
                self._save({i: a for i, a in self._albums.items() if i != id_})

    def add(self, id_, files):
        """Put files in an album, after the ones it has. Returns the files that weren't in it yet."""
        with self.lock:
            new = [f for f in self._once([str(f) for f in files]) if not self.has(id_, f)]
            self._change(id_, photos=self.photos(id_) + new)
            return new

    def remove(self, id_, files):
        with self.lock:
            gone = {key(f) for f in files}
            self._change(id_, photos=[p for p in self.photos(id_) if key(p) not in gone])

    def renamed(self, moves):
        """Files have another name or folder now, {old path: new path}: every album follows. All
        at once, so two photos may also swap names. Returns how many albums changed."""
        moves = {key(a): str(b) for a, b in moves.items()}
        with self.lock:
            new = {i: {**a, "photos": self._once([moves.get(key(p), p) for p in a["photos"]])}
                   if self._keys[i] & moves.keys() else a for i, a in self._albums.items()}
            n = sum(new[i] is not a for i, a in self._albums.items())
            if n:
                self._save(new)
            return n


_STORE = None


def store():
    global _STORE
    if _STORE is None:
        _STORE = AlbumStore()
    return _STORE
