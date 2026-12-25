"""People (no GUI): the faces found in photos, put together by person, and the names given to them.

Off until the user turns it on (core state "people_on"), because it needs a download, SFace,
and keeps pictures of faces. Everything stays in the data folder (people.db): nothing is sent
anywhere or written to the photos. Unveil only suggests; a name is always given by the user.

When Unveil itself renames photos: store().renamed({old path: new path}).
"""
from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

import cv2
import numpy as np

import ir_faces as FA
from ir_files import set_aside

from . import core
from . import models as MD
from . import review_util as RU
from .albums import clean_name, key

SFACE = "face_recognition_sface_2021dec.onnx"
PACK = MD.Pack("faces", "Recognising people", (
    MD.File(SFACE, "https://media.githubusercontent.com/media/opencv/opencv_zoo/48b10fa505aeb51fbd127fc60a5c660040e823b7/"
                   "models/face_recognition_sface/" + SFACE,
            "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79", 38696353),),
    licence="Apache 2.0", credit="SFace by Yaoyao Zhong and others, from OpenCV Zoo",
    link="https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface", runtime=False)

SIDE = 1600                       # faces are looked for on a copy this large
SMALLEST = 36                     # a face narrower than this on it can't be told from others
PICTURE = 128                     # the picture kept of each face, pixels


def is_on():
    return core.load_state().get("people_on") is True and PACK.ready()


def turn(on):
    core.save_state({"people_on": bool(on)})


class PeopleStore:
    """The faces and names, in one small database. Safe from several threads."""

    def __init__(self, path=None):
        self.path = Path(path or core.data_dir() / "people.db")
        self.lock = threading.RLock()
        self.version = 0                           # goes up with every change
        self._names = None                         # {key of a photo: names}, made when asked for
        self._groups = None                        # (version, unnamed groups)
        try:
            self._open()
        except sqlite3.DatabaseError:
            self.db.close()
            set_aside(self.path, core.alog)
            self._open()

    def _open(self):
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA secure_delete = ON")          # (forgotten faces are really gone)
        with self.db:
            for sql in (
                    "photos (id TEXT PRIMARY KEY, path TEXT NOT NULL, stamp TEXT NOT NULL)",
                    "people (id INTEGER PRIMARY KEY, name TEXT NOT NULL)",
                    "faces (id INTEGER PRIMARY KEY, photo TEXT NOT NULL REFERENCES photos ON DELETE CASCADE ON UPDATE CASCADE, "
                    "x REAL, y REAL, w REAL, h REAL, vec BLOB NOT NULL, picture BLOB NOT NULL, "
                    "person INTEGER REFERENCES people ON DELETE SET NULL, hidden INTEGER NOT NULL DEFAULT 0)",
                    "nots (face INTEGER NOT NULL REFERENCES faces ON DELETE CASCADE, "
                    "person INTEGER NOT NULL REFERENCES people ON DELETE CASCADE, PRIMARY KEY (face, person))"):
                self.db.execute(f"CREATE TABLE IF NOT EXISTS {sql}")
            self.db.execute("CREATE INDEX IF NOT EXISTS face_photo ON faces (photo)")
        self.db.execute("SELECT count(*) FROM faces").fetchone()

    def close(self):
        with self.lock:
            self.db.close()

    def _changed(self):
        self.version += 1
        self._names = None

    def _all(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def _many(self, sql, ids, *args):
        """Run a change for many faces (SQLite takes only so many ? at once)."""
        self.db.executemany(sql, [(*args, int(i)) for i in ids])

    # ------------------------------------------------------------ photos
    @staticmethod
    def stamp(path):
        st = os.stat(path)
        return f"{st.st_size}|{int(st.st_mtime)}"

    def unread(self, files):
        """The files whose faces haven't been looked for, or that have changed since."""
        with self.lock:
            have = dict(self.db.execute("SELECT id, stamp FROM photos"))
        out = []
        for f in files:
            try:
                if have.get(key(f)) != self.stamp(f):
                    out.append(f)
            except OSError:
                pass
        return out

    def put(self, path, stamp, faces):
        """The faces of a photo: [(x, y, w, h as fractions, vector, JPEG bytes)]. A photo looked
        at again keeps the names of the faces that are still in the same place."""
        k = key(path)
        with self.lock, self.db:
            old = self.db.execute("SELECT x, y, w, h, person, hidden, id FROM faces WHERE photo = ?", (k,)).fetchall()
            nots = {o[6]: [p for p, in self.db.execute("SELECT person FROM nots WHERE face = ?", (o[6],))] for o in old}
            self.db.execute("DELETE FROM photos WHERE id = ?", (k,))
            self.db.execute("INSERT INTO photos VALUES (?, ?, ?)", (k, str(path), stamp))
            for x, y, w, h, vec, picture in faces:
                was = next((o for o in old if o[0] < x + w / 2 < o[0] + o[2] and o[1] < y + h / 2 < o[1] + o[3]), None)
                if was:
                    old.remove(was)
                n = self.db.execute("INSERT INTO faces (photo, x, y, w, h, vec, picture, person, hidden) VALUES (?,?,?,?,?,?,?,?,?)",
                                    (k, x, y, w, h, np.asarray(vec, np.float32).tobytes(), picture,
                                     was[4] if was else None, was[5] if was else 0)).lastrowid
                for p in nots[was[6]] if was else ():
                    self.db.execute("INSERT INTO nots VALUES (?, ?)", (n, p))
            if faces or old:
                self._changed()

    def renamed(self, moves):
        """Photos have other names now, {old path: new path}, all at once (two may have swapped)."""
        moves = {key(a): str(b) for a, b in moves.items()}
        with self.lock, self.db:
            have = [k for k in moves if self.db.execute("SELECT 1 FROM photos WHERE id = ?", (k,)).fetchone()]
            for i, k in enumerate(have):
                self.db.execute("UPDATE photos SET id = ? WHERE id = ?", (f"\n{i}", k))
            for i, k in enumerate(have):
                new = moves[k]
                self.db.execute("DELETE FROM photos WHERE id = ?", (key(new),))     # (a photo that is gone)
                self.db.execute("UPDATE photos SET id = ?, path = ? WHERE id = ?", (key(new), new, f"\n{i}"))
            if have:
                self._changed()

    def counts(self):
        """(photos looked at, faces found)"""
        return self._all("SELECT (SELECT count(*) FROM photos), (SELECT count(*) FROM faces WHERE NOT hidden)")[0]

    # ------------------------------------------------------------ people
    def people(self):
        """[(id, name, [face ids])] by name; the faces oldest first."""
        out = {i: (i, name, []) for i, name in self._all("SELECT id, name FROM people")}
        for f, p in self._all("SELECT id, person FROM faces WHERE person IS NOT NULL AND NOT hidden ORDER BY id"):
            out[p][2].append(f)
        return sorted((p for p in out.values() if p[2]), key=lambda p: p[1].casefold())

    def _person(self, name):
        return next((i for i, n in self.db.execute("SELECT id, name FROM people") if n.casefold() == name.casefold()), None)

    def find(self, name):
        """The id of the person with this name (capitals don't matter), or None."""
        with self.lock:
            return self._person(clean_name(name))

    def state(self, faces):
        """What put_back() needs to undo a change to these faces."""
        with self.lock:
            return [(f, *self.db.execute("SELECT person, hidden FROM faces WHERE id = ?", (f,)).fetchone(),
                     [p for p, in self.db.execute("SELECT person FROM nots WHERE face = ?", (f,))]) for f in faces]

    def put_back(self, state, names=()):
        """Undo: the faces as state() found them; names: {person: name} of people gone or renamed since."""
        with self.lock, self.db:
            for p, name in dict(names).items():
                self.db.execute("INSERT INTO people VALUES (?, ?) ON CONFLICT (id) DO UPDATE SET name = excluded.name", (p, name))
            for f, person, hidden, nots in state:
                if not self.db.execute("SELECT 1 FROM faces WHERE id = ?", (f,)).fetchone():
                    continue                                  # (its photo was read again meanwhile)
                self.db.execute("UPDATE faces SET person = ?, hidden = ? WHERE id = ?", (person, hidden, f))
                self.db.execute("DELETE FROM nots WHERE face = ?", (f,))
                self.db.executemany("INSERT INTO nots VALUES (?, ?)", [(f, p) for p in nots])
            self._tidy()
            self._changed()

    def _tidy(self):
        self.db.execute("DELETE FROM people WHERE id NOT IN (SELECT person FROM faces WHERE person IS NOT NULL)")

    def names(self):
        return dict(self._all("SELECT id, name FROM people"))

    def give_name(self, faces, name):
        """These faces are this person, new or known already. ValueError without a name."""
        name = clean_name(name)
        if not name:
            raise ValueError("Type a name first.")
        with self.lock, self.db:
            p = self._person(name)
            if p is None:
                p = self.db.execute("INSERT INTO people (name) VALUES (?)", (name,)).lastrowid
            self._many("UPDATE faces SET person = ?, hidden = 0 WHERE id = ?", faces, p)
            self.db.executemany("DELETE FROM nots WHERE face = ? AND person = ?", [(int(f), p) for f in faces])
            self._tidy()
            self._changed()
            return p

    def rename_person(self, person, name):
        """Another name. One that someone else has puts the two together."""
        name = clean_name(name)
        if not name:
            raise ValueError("Type a name first.")
        with self.lock, self.db:
            other = self._person(name)
            if other in (None, person):
                self.db.execute("UPDATE people SET name = ? WHERE id = ?", (name, person))
            else:
                self.db.execute("UPDATE faces SET person = ? WHERE person = ?", (other, person))
                self._tidy()
            self._changed()

    def not_them(self, faces, person):
        """These faces aren't this person: they lose the name, and it isn't suggested for them again."""
        with self.lock, self.db:
            self._many("UPDATE faces SET person = NULL WHERE person = ? AND id = ?", faces, person)
            self.db.executemany("INSERT OR IGNORE INTO nots VALUES (?, ?)", [(int(f), person) for f in faces])
            # (the last face may have been taken away: the "not" then has nothing to be about)
            self._tidy()
            self._changed()

    def hide(self, faces):
        """Not a person: a dog, a statue, leaves."""
        with self.lock, self.db:
            self._many("UPDATE faces SET person = NULL, hidden = 1 WHERE id = ?", faces)
            self._tidy()
            self._changed()

    def forget_all(self):
        with self.lock:
            with self.db:
                for t in ("nots", "faces", "photos", "people"):
                    self.db.execute(f"DELETE FROM {t}")
            self.db.execute("VACUUM")
            self._changed()

    # ------------------------------------------------------------ looking
    def _vecs(self, where):
        rows = self._all(f"SELECT id, person, vec FROM faces WHERE NOT hidden AND {where} ORDER BY id")
        return ([r[0] for r in rows], [r[1] for r in rows],
                np.stack([np.frombuffer(r[2], np.float32) for r in rows]) if rows else np.zeros((0, 128), np.float32))

    def groups(self):
        """The faces without a name, put together: [([face ids], the person they look like or None)],
        the largest group first. Slow with thousands of faces: not in the window's own thread."""
        with self.lock:
            version = self.version
            if self._groups and self._groups[0] == version:
                return self._groups[1]
            ids, _p, vecs = self._vecs("person IS NULL")
            _ids, who, known = self._vecs("person IS NOT NULL")
            nots = {}
            for f, p in self.db.execute("SELECT face, person FROM nots"):
                nots.setdefault(f, set()).add(p)
        who, out = np.array(who), []
        people = {int(p): known[who == p] for p in set(who.tolist())}
        for g in FA.group(vecs):
            faces = [ids[i] for i in g]
            never = set().union(*(nots.get(f, ()) for f in faces))
            like = max(((FA.likeness(vecs[g], v), p) for p, v in people.items() if p not in never), default=(0, None))
            out.append((faces, like[1] if like[0] >= FA.SAME_PERSON else None))
        self._groups = (version, out)
        return out

    def picture(self, face):
        """The small picture of a face, RGB, or None."""
        row = self._all("SELECT picture FROM faces WHERE id = ?", (int(face),))
        img = cv2.imdecode(np.frombuffer(row[0][0], np.uint8), cv2.IMREAD_COLOR) if row else None
        return None if img is None else cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

    def photos_of(self, faces):
        """{face id: path of its photo}"""
        with self.lock:
            return {f: self.db.execute("SELECT path FROM photos JOIN faces ON photo = photos.id WHERE faces.id = ?",
                                       (f,)).fetchone()[0] for f in faces}

    def names_in(self, files):
        """The names of the people in these files."""
        with self.lock:
            if self._names is None:
                self._names = {}
                for k, name in self.db.execute("SELECT DISTINCT photo, name FROM faces JOIN people ON person = people.id "
                                               "WHERE NOT hidden ORDER BY name"):
                    self._names.setdefault(k, []).append(name)
            return list(dict.fromkeys(n for f in files if f for n in self._names.get(key(f), ())))


_STORE = None
_STORE_LOCK = threading.Lock()


def store():
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            _STORE = PeopleStore()
        return _STORE


def known():
    """Whether there are any faces: turned off, but kept, counts too."""
    return _STORE is not None or (core.data_dir() / "people.db").exists()


# ------------------------------------------------------------------ reading photos
def _picture(rgb, f):
    """A square around the face, as a small JPEG."""
    x, y, r = f[0] + f[2] / 2, f[1] + f[3] / 2, 0.65 * max(f[2], f[3])
    h, w = rgb.shape[:2]
    part = rgb[max(0, int(y - r)):min(h, int(y + r) + 1), max(0, int(x - r)):min(w, int(x + r) + 1)]
    n = max(part.shape[:2])
    square = np.zeros((n, n, 3), np.uint8)
    a, b = (n - part.shape[0]) // 2, (n - part.shape[1]) // 2
    square[a:a + part.shape[0], b:b + part.shape[1]] = part
    small = cv2.resize(square, (PICTURE, PICTURE), interpolation=cv2.INTER_AREA if n > PICTURE else cv2.INTER_LINEAR)
    return cv2.imencode(".jpg", small[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()


def read(path, recogniser):
    """The faces in one photo, as put() takes them."""
    rgb = RU.load_rgb(path, SIDE)
    h, w = rgb.shape[:2]
    return [(float(f[0] / w), float(f[1] / h), float(f[2] / w), float(f[3] / h), recogniser.describe(rgb, f), _picture(rgb, f))
            for f in FA.find(rgb) if f[2] >= SMALLEST]


def scan(files, progress=None, stop=None):
    """Look for faces in these photos and keep them. Returns (photos read, faces found, [(file, error)])."""
    if not files:
        return 0, 0, []
    recogniser, st = FA.Recogniser(MD.checked(SFACE)), store()
    done = found = 0
    failed = []
    for i, f in enumerate(files):
        if stop is not None and stop.is_set():
            break
        if progress:
            progress(i, len(files))
        try:
            stamp = st.stamp(f)
            faces = read(f, recogniser)
            if is_on():                                       # (turned off, or all forgotten, meanwhile)
                st.put(f, stamp, faces)
        except Exception as e:                                # a broken photo: the rest are still read
            failed.append((str(f), e))
            continue
        done += 1
        found += len(faces)
    return done, found, failed
