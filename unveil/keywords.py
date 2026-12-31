"""Keywords on photos, star ratings from other programs, and text search in the Library (no GUI).

Keywords are kept where Darktable and other programs look for them: as dc:subject in
the .xmp sidecar next to the photo, together with its rating and colour labels. The
photo itself is only ever read. Darktable also keeps its tag tree there
(lr:hierarchicalSubject, "places|France|Nice") and prefers it, so it is kept in step.

Keywords other programs saved elsewhere count too: inside the photo, and in Adobe's
sidecar ("DSC_0001.xmp" for DSC_0001.NEF). Those places are never written. When the
keywords of such a photo change, Unveil's sidecar gets all of them, and the ones taken
away are listed in it (unveil:removedKeywords), so they stay away.

Star ratings work the same way: the sidecar's counts, then Adobe's, then the one inside the
photo, where Canon cameras save the stars given on the camera. Stars taken away in Unveil are
noted in the sidecar (library.rating_decided).
"""
from __future__ import annotations

import html
import os
import re
import time
import unicodedata
from pathlib import Path

import ir_xmp as X
from ir_files import patiently

from . import core
from . import library as LB

LONGEST = 100                     # characters in one keyword
_NS = {"dc": "http://purl.org/dc/elements/1.1/", "lr": "http://ns.adobe.com/lightroom/1.0/",
       "unveil": "https://github.com/LordOfTheDrones/Unveil-Photography/xmp/1.0/"}
_LI = re.compile(r"<rdf:li\b[^>]*?(?:/>|>(.*?)</rdf:li>)", re.S)
_TAG_END = r"""(?:[^>"']|"[^"]*"|'[^']*')*?"""
_DESCRIPTION = re.compile(r"<rdf:Description\b(" + _TAG_END + r")(/?)>", re.S)


def _block(name):
    return re.compile(rf"<{name}\b[^>]*?(?:/>|>.*?</{name}>)", re.S)


_SUBJECT, _TREE = _block("dc:subject"), _block("lr:hierarchicalSubject")
_REMOVED = _block("unveil:removedKeywords")
_FOR_EXT = re.compile(r"""photoshop:SidecarForExtension(?:\s*=\s*["']|>)\s*([^"'<]*)""")


_STARS = re.compile(r"""\b(?:xmp|xap):Rating\s*(?:=\s*["']|>)\s*(-?\d+)""")
_PERCENT = re.compile(r"""\bMicrosoftPhoto(?:_1_)?:Rating\s*(?:=\s*["']|>)\s*(\d+)""")


def same(word):
    """What two spellings of one keyword have in common: "Café" and "café" are the same."""
    return unicodedata.normalize("NFC", word).casefold()


def _tidy(word):
    """One keyword on one line, without characters a sidecar can't hold."""
    return " ".join("".join(c for c in word if c.isprintable() or c.isspace()).split())


def _once(words):
    """Each keyword once, as it was spelt first."""
    out = {}
    for w in words:
        if w:
            out.setdefault(same(w), w)
    return list(out.values())


def _without(words, others):
    others = {same(w) for w in others}
    return [w for w in words if same(w) not in others]


def split(text):
    """The keywords in what someone typed: separated by commas, semicolons or new lines, each once."""
    return _once(_tidy(w.replace("|", " "))[:LONGEST].strip() for w in re.split(r"[,;\n]", text))


# ================================================================ in a sidecar's text
def _items(block, text):
    m = block.search(text)
    return [w for w in (html.unescape(x).strip() for x in _LI.findall(m.group(0))) if w] if m else []


def read(text):
    """The keywords in a sidecar's text."""
    return _once(_items(_SUBJECT, text) or [w.strip() for path in _items(_TREE, text) for w in path.split("|")])


def stars(text):
    """The rating in an XMP text by any program: 0-5, -1 for rejected, None if it has none."""
    m = _STARS.search(text)
    if m:
        return max(-1, min(5, int(m.group(1))))
    m = _PERCENT.search(text)
    return X.stars(int(m.group(1))) if m else None


def _put(text, name, block, words):
    """The sidecar's text with this list in place of the one it has."""
    lis = "".join(f"<rdf:li>{html.escape(w, quote=False)}</rdf:li>" for w in words)
    new = f"<{name}><rdf:Bag>{lis}</rdf:Bag></{name}>" if words else ""
    if block.search(text):
        return block.sub(lambda _m: new, text, count=1)
    if not new:
        return text
    m = _DESCRIPTION.search(text)
    if not m:
        raise ValueError("its .xmp file isn't one Unveil can add to")
    attrs, prefix = m.group(1), name.split(":")[0]
    if f"xmlns:{prefix}=" not in text[:m.end()]:
        attrs = f' xmlns:{prefix}="{_NS[prefix]}"' + attrs
    end = "\n  </rdf:Description>" if m.group(2) else ""
    return f"{text[:m.start()]}<rdf:Description{attrs}>\n   {new}{end}{text[m.end():]}"


def change(text, add=(), remove=()):
    """A sidecar's text with keywords added and taken away; everything else in it stays."""
    have = read(text)
    gone = {same(w) for w in remove}
    known = {same(w) for w in have}
    extra = [w for w in add if same(w) not in known]
    now = [w for w in have if same(w) not in gone] + extra
    if now == have:
        return text
    tree = _items(_TREE, text)
    if tree:
        kept = ["|".join(w for w in path.split("|") if same(w.strip()) not in gone) for path in tree]
        text = _put(text, "lr:hierarchicalSubject", _TREE, list(dict.fromkeys(p for p in kept if p)) + extra)
    return _put(text, "dc:subject", _SUBJECT, now)


# ================================================================ from other programs
_SEEN = {}                        # file -> ((size, time), what was read from it, whether to rely on it), for this session
_TICK = 3e9                       # nanoseconds: file times can be this coarse (2 s on memory cards, 16 ms on Windows)


def _remember(path, get):
    """get(path), read again only when the file has changed; None if it isn't there."""
    try:
        clock = time.time_ns()
        st = os.stat(path)
        now, old = (st.st_size, st.st_mtime_ns), _SEEN.get(str(path))
        if old is None or old[0] != now or not old[2]:
            # saved only just now: saved once more, it could have the same size and time
            old = _SEEN[str(path)] = (now, patiently(lambda: get(path)), abs(clock - now[1]) > _TICK)
        return old[1]
    except OSError:
        return None


def _inside(path):
    """(keywords, rating or None) saved inside a photo. XMP counts first: programs that write more
    than one kind keep that one complete."""
    def get(p):
        d = X.read(p)
        n = stars(d["xmp"])
        return _once(_tidy(w) for w in read(d["xmp"]) or d["iptc"] or d["windows"]), d["rating"] if n is None else n
    return _remember(path, get) or ([], None)


def inside(path):
    """The keywords saved inside a photo."""
    return _inside(path)[0]


def _adobe(path):
    """(keywords, rating or None) in DSC_0001.xmp, as Lightroom, Photoshop, Bridge and Capture One name it.
    It belongs to the RAW if there is one, unless it says which file it is for."""
    path = Path(path)
    if Path(path.stem).suffix.lower() in LB.PHOTO_EXTS:       # a.NEF.jpg: a.NEF.xmp belongs to a.NEF
        return [], None

    def get(p):
        t = p.read_text(encoding="utf-8", errors="replace")
        m = _FOR_EXT.search(t)
        return m.group(1).strip().lower() if m else "", _once(_tidy(w) for w in read(t)), stars(t)
    for end in (".xmp", ".XMP"):
        found = _remember(path.with_suffix(end), get)
        if found is None:
            continue
        ext, words, n = found
        if not words and n is None:
            break
        if ext:
            return (words, n) if ext == path.suffix.lower().lstrip(".") else ([], None)
        if not LB.H.is_raw(path) and any(LB.H.is_raw(f) for f in _same_name(path)):
            break
        return words, n
    return [], None


def _same_name(path):
    """The photos in the same folder with this name and any ending."""
    path = Path(path)
    return [f for f in LB.list_photos(path.parent) if f.stem.lower() == path.stem.lower()]


def outside(path):
    """The keywords other programs saved for one file, other than in Unveil's own sidecar."""
    return _once(_adobe(path)[0] + inside(path))


def outside_rating(path):
    """The rating other programs, or the camera, saved for one file; 0 without any."""
    n = _adobe(path)[1]
    return (_inside(path)[1] if n is None else n) or 0


# ================================================================ on photos
def of_photo(files, texts=None):
    """The keywords of a photo: of its RAW and of the JPEG shot with it. texts: what is in
    their sidecars, if that was read already."""
    out = []
    for f, t in zip(files, texts if texts is not None else [LB.sidecar_text(f) for f in files]):
        out += read(t) + _without(outside(f), _items(_REMOVED, t))
    return _once(out)


def rating(files, texts):
    """The rating of a photo: its RAW's, or else that of the JPEG shot with it. texts: what is in
    their sidecars."""
    for f, t in zip(files, texts):
        n = LB.parse_sidecar(t)[0]
        if n or LB.rating_decided(t):
            return n
        n = outside_rating(f)
        if n:
            return n
    return 0


_CLEANED = {}                     # a cleaned copy -> the files of the photo it was made from


def note_cleaned(copies, files):
    """Remember which photo these cleaned copies were made from: they get its keywords when saved."""
    for c in copies:
        _CLEANED[os.path.normcase(str(c))] = list(files)


def renamed(moved):
    """Photos have other names now, {old path: new path}: what is remembered here follows."""
    _SEEN.clear()                 # (two photos that swapped names can have the same size and date)
    for copy, files in list(_CLEANED.items()):
        _CLEANED[copy] = [Path(moved.get(str(f), f)) for f in files]


def for_export(src):
    """The keywords to put in a photo saved from this one: what the Library shows for it."""
    src = Path(src)
    files = [f for f in _CLEANED.get(os.path.normcase(str(src)), ()) if Path(f).is_file()]
    if files:                     # (what the copy holds inside may have been taken away since)
        return _once(of_photo(files) + read(LB.sidecar_text(src)))
    if core.load_state().get("library_pairs", True):
        files = next(([a, b] for a, b in LB.pair_up(_same_name(src)) if b and src.name in (a.name, b.name)), None)
    return of_photo(files or [src])


def edit(path, add=(), remove=()):
    """Change one photo's keywords in its sidecar, which is made if there is none."""
    sc = LB.sidecar(path)
    with LB.SIDECAR_LOCK:
        if not Path(path).is_file():
            raise FileNotFoundError("the photo isn't there any more")
        LB.drop_empty_sidecar(path)
        old = sc.read_bytes().decode("utf-8") if sc.exists() else ""       # (bytes: line endings stay)
        before = _items(_REMOVED, old)
        theirs = outside(path)
        now = _without(theirs, before)
        have = {same(w) for w in read(old) + now}
        if not any(same(w) in have for w in remove) and all(same(w) in have for w in add):
            return
        new = change(old or LB.new_sidecar(path), _once(_without(now, remove) + list(add)), remove)
        away = _without(before, add) + [w for w in _without(theirs, before) if same(w) in {same(r) for r in remove}]
        if away != before:
            new = _put(new, "unveil:removedKeywords", _REMOVED, away)
        if new != old:
            tmp = sc.with_name(sc.name + ".tmp")
            tmp.write_bytes(new.encode("utf-8"))
            tmp.replace(sc)


def edit_many(photos, add=(), remove=(), progress=None):
    """Change the keywords of many photos, each a list of files (a RAW and its JPEG).
    Returns ({first file: the keywords it has now}, [(file, error)])."""
    now, failed = {}, []
    for i, files in enumerate(photos):
        for f in files:
            try:
                edit(f, add, remove)
            except (OSError, ValueError) as e:             # the others still get theirs
                reason = "its .xmp file isn't plain UTF-8 text" if isinstance(e, UnicodeError) else \
                    getattr(e, "strerror", None) or str(e)
                failed.append((str(f), reason))
        now[str(files[0])] = of_photo(files)
        if progress:
            progress(i + 1, len(photos))
    return now, failed


def count(entries):
    """[(keyword, how many of these photos have it)], the most used first."""
    n, spelt = {}, {}
    for e in entries:
        for w in e.get("keywords") or ():
            k = same(w)
            spelt.setdefault(k, w)
            n[k] = n.get(k, 0) + 1
    return [(spelt[k], n[k]) for k in sorted(n, key=lambda k: (-n[k], k))]


# ================================================================ text search
def plain(text):
    """Text as it is compared in a search: no capitals, no accents."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c)) if not text.isascii() else text


def terms(query):
    """The parts of a search that must all be found; "quotes" keep words together."""
    return [t for t in (" ".join(plain(a or b).split()) for a, b in re.findall(r'"([^"]*)"?|([^\s"]+)', query)) if t]


def text_of(entry, folder=None):
    """What a search looks through: file names, keywords, people, filter, lens, and the subfolder of the open folder."""
    key = (entry["tag"], tuple(entry.get("keywords") or ()), tuple(entry.get("people") or ()), entry.get("lens_name"), str(folder))
    old = entry.get("_find")
    if old and old[0] == key:
        return old[1]
    path = Path(entry["path"])
    bits = [path.name, *(entry.get("keywords") or ()), *(entry.get("people") or ())]
    if entry.get("twin"):
        bits.append(Path(entry["twin"]).name)
    if entry["tag"]:
        bits.append(LB.FILTERS.get(entry["tag"], ("",))[0])
    if entry.get("lens_name"):
        bits.append(entry["lens_name"])
    if folder is not None:
        try:
            bits += path.parent.relative_to(folder).parts
        except ValueError:
            pass
    text = "\n".join(plain(b) for b in bits)
    entry["_find"] = (key, text)
    return text


def matches(entry, wanted, folder=None):
    """Whether a photo has every one of terms()."""
    if not wanted:
        return True
    text = text_of(entry, folder)
    return all(t in text for t in wanted)
