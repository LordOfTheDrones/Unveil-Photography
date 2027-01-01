"""Which versions of Unveil there are on GitHub, and changing this copy to one of them. No GUI, and only
Python's own library: Change_version.bat uses it also when Unveil itself doesn't start.

What there is (look):
  stable    the branch main
  preview   the branch "preview", when there is one: what comes next, put together to try out
  feature   every other branch with something in its README ("New in ...") that stable doesn't have
  release   versions that were released under a number, which never change

Changing: get() downloads a version into updates/new and tries whether it loads, while Unveil goes on.
change() runs once Unveil's window has closed. It keeps a copy of the settings and edits, and then only
renames folders, so it takes a moment and can be undone at any point: undo(), also after a power cut.
The version before stays in updates/previous.

Never touched: the data folder (settings, edits, logs, models), a hot-pixel map you have trained, and
files that aren't Unveil's. Nothing is sent to GitHub but the questions themselves."""
from __future__ import annotations

import contextlib
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent                # the program folder
REPO = "LordOfTheDrones/Unveil-Photography"
API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
ZIP = "https://codeload.github.com"
STABLE, PREVIEW, FEATURE, RELEASE = "stable", "preview", "feature", "release"
BRANCH = {STABLE: "main", PREVIEW: "preview"}
ORDER = (STABLE, PREVIEW, FEATURE, RELEASE)
EVERY = 24 * 3600                          # seconds between two looks at start-up
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

PROGRAM = ("unveil", "engine", "setup", "tools", "tests", "android", ".github")    # replaced as a whole
OURS = ("updater", "Change_version.bat")   # stay when the other version doesn't have them: the way back
OWN = ("setup/python_path.txt", "setup/last_setup.txt", "tests/last_results.txt", "tests/burst_results*", "tests/card_*",
       "tests/map_refine", "tests/light_probe")              # made on this computer, in those folders
NEEDED = ("Unveil.pyw", "unveil/core.py", "unveil/app.py", "unveil/boot.py")
NOT_KEPT = {"models", "thumbs", "map_tiles", "logs", "ai_noise", "darktable", "photo test", "maplearn", "masks"}
KEEP_IN = "before changes"                 # in the data folder: settings and edits from before a change
KEEP_LAST, KEEP_SIZE = 5, 64_000_000       # how many of those, and the largest file in one


class Stopped(Exception):
    """The user stopped it."""


@dataclass
class Version:
    kind: str
    ref: str                               # the branch, or the release's tag
    sha: str
    version: str = ""
    name: str = ""                         # a feature in a few words
    date: str = ""                         # 2027-01-01
    news: list = field(default_factory=list)      # [[version, headline, text]] from its README, the newest first
    updater: bool = True                   # False: it can't change to another version by itself yet

    def called(self):
        """"Unveil 1.53.0, stable"."""
        return called(self.version, self.kind, self.name)


def called(version, kind, name=""):
    what = {STABLE: "stable", PREVIEW: "preview", RELEASE: "released version",
            FEATURE: f"feature: {name}" if name else "feature"}.get(kind, "")
    return f"Unveil {version}" + (f", {what}" if what else "")


# ------------------------------------------------------------------ this copy
def data_folder():
    """As ir_datadir.app_data_dir, which an old version may not have."""
    if os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "IR Hotpixel Cleaner"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "IR Hotpixel Cleaner"
    if sys.platform.startswith("linux"):
        return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "ir-hotpixel-cleaner"
    return Path.home() / "IR Hotpixel Cleaner"


def _read(path, kind=dict):
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, kind) else kind()
    except (OSError, ValueError):
        return kind()


def _write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _text(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _version_in(core):
    m = re.search(r'^VERSION = "([^"]+)"', core, re.M)
    return m[1] if m else ""


def installed(here=None):
    """What is in this folder: {"version", "sha", "date", "kind", "name", "ref", "git"}. sha is "" when it
    isn't known, and kind until the first look at GitHub for a copy that was unpacked from a zip."""
    here = Path(here or HERE)
    sha, _, date = _text(here / "unveil" / "commit.txt").strip().partition(" ")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        sha = date = ""
    d = _read(here / "unveil" / "installed.json")
    if not sha or d.get("sha") != sha:     # from another zip, unpacked over it
        d = {}
    return {"version": _version_in(_text(here / "unveil" / "core.py")), "sha": sha, "date": date[:10],
            "git": (here / ".git").exists(), **{k: str(d.get(k) or "") for k in ("kind", "name", "ref")}}


def title():
    """For the window's title: "" for the stable version, else what is being tried out."""
    now = installed()
    return {PREVIEW: "Preview", FEATURE: f"Trying out: {now['name']}"}.get(now["kind"], "")


# ------------------------------------------------------------------ GitHub
def _open(url, api=True):
    import urllib.error
    import urllib.request
    head = {"User-Agent": "Unveil"}
    if api:
        head["Accept"] = "application/vnd.github+json"
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers=head), timeout=30)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise FileNotFoundError(url) from e
        if e.code in (403, 429):
            try:
                when = time.strftime(" after %H:%M", time.localtime(int(e.headers["X-RateLimit-Reset"]) + 60))
            except (KeyError, TypeError, ValueError, OSError):
                when = " in an hour"
            raise RuntimeError(f"GitHub answers only so many questions an hour. Try again{when}.") from e
        raise RuntimeError(f"GitHub can't answer at the moment (error {e.code}). Try again later.") from e
    except OSError as e:
        raise RuntimeError(f"GitHub can't be reached. Check the internet connection. ({getattr(e, 'reason', None) or e})") from e


def _get(url, api=True):
    try:
        with _open(url, api) as r:
            return r.read()
    except (FileNotFoundError, RuntimeError):
        raise
    except Exception as e:                 # cut off half-way
        raise RuntimeError(f"GitHub's answer didn't arrive in one piece. Try again. ({e})") from e


def _ask(what):
    return json.loads(_get(f"{API}/repos/{REPO}/{what}"))


def _pages(what, most=30):
    out = []
    for n in range(1, most + 1):
        got = _ask(f"{what}{'&' if '?' in what else '?'}per_page=100&page={n}")
        out += got
        if len(got) < 100:
            break
    return out


def _file(sha, path):
    """A file of a version, or None when it has no such file."""
    try:
        return _get(f"{RAW}/{REPO}/{sha}/{path}", api=False).decode("utf-8", "replace")
    except FileNotFoundError:
        return None


def news(readme, full=12):
    """[[version, headline, text]] of a README.txt's "New in" parts. Only the first `full` have their text."""
    out = []
    for m in re.finditer(r"^New in (\d[\w.]*)[^\n]*\n((?:[ \t][^\n]*\n?|\r?\n)*)", readme, re.M):
        lines = [x.rstrip() for x in m[2].strip("\r\n").splitlines()]
        head = lines[0].strip().lstrip("- ") if lines else ""
        rest = lines if lines and lines[0].strip().startswith("-") else lines[1:]
        out.append([m[1], head, "\n".join(x[2:] if x.startswith("  ") else x for x in rest) if len(out) < full else ""])
    return out


def not_in(mine, other):
    """The news of `mine` that `other` doesn't have. Versions are built side by side, so the one with the
    higher number can lack what a lower one has."""
    have = {n[0] for n in other}
    return [n for n in mine if n[0] not in have]


def my_news():
    return news(_text(HERE / "README.txt"))


def _about(sha):
    """What a version says about itself. It never changes, so it is asked once."""
    c = _ask(f"commits/{sha}")
    core, readme = _file(sha, "unveil/core.py"), _file(sha, "README.txt")
    return {"version": _version_in(core or ""), "news": news(readme or ""), "date": c["commit"]["committer"]["date"][:10],
            "updater": _file(sha, "updater/versions.py") is not None}


def _kept(folder):
    return Path(folder) / "updates.json"   # {"auto", "checked", "versions", "about": {sha: ...}, "main": [head, [shas]]}


def setting(folder, **change):
    """What is remembered about updates; change: what to remember from now on."""
    d = _read(_kept(folder))
    if change:
        d.update(change)
        _write(_kept(folder), d)
    return d


def known(folder):
    """The versions found at the last look."""
    out = []
    for v in setting(folder).get("versions") or []:
        with contextlib.suppress(TypeError):
            out.append(Version(**v))
    return out


def look(folder):
    """Ask GitHub which versions there are, remember them, and return them."""
    d = setting(folder)
    heads = {b["name"]: b["commit"]["sha"] for b in _pages("branches")}
    main = heads.get(BRANCH[STABLE])
    if not main:
        raise RuntimeError("Unveil's page on GitHub has no stable version at the moment. Try again later.")
    had = d.get("main") or [None, []]
    merged = had[1] if had[0] == main else [c["sha"] for c in _pages(f"commits?sha={main}")]
    tags = [(r["tag_name"], str(r.get("published_at"))[:10]) for r in _pages("releases", 1) if not r.get("draft")]
    wanted = {n: s for n, s in heads.items() if s == main or s not in merged}
    about = {s: a for s, a in (d.get("about") or {}).items()}
    with ThreadPoolExecutor(6) as pool:
        todo = {*wanted.values(), *(t for t, _ in tags)} - set(about)
        about.update(zip(todo, pool.map(_about, todo)))
    about = {s: a for s, a in about.items() if s in wanted.values() or s in dict(tags)}

    def version(kind, ref, sha, **more):
        a = about[sha if sha in about else ref]
        return Version(kind, ref, sha, **{k: more.get(k) or a[k] for k in ("version", "date", "news", "updater")},
                       name=more.get("name", ""))
    out = [version(STABLE, BRANCH[STABLE], main)]
    for ref, sha in wanted.items():
        new = not_in(about[sha]["news"], about[main]["news"])
        if ref == BRANCH[PREVIEW]:
            out.append(version(PREVIEW, ref, sha))
        elif sha != main and new and about[sha]["version"]:
            out.append(version(FEATURE, ref, sha, name=new[0][1] or ref))
    for tag, date in tags:
        if about[tag]["version"]:
            out.append(version(RELEASE, tag, tag, date=date))
    out.sort(key=lambda v: v.date, reverse=True)
    out.sort(key=lambda v: ORDER.index(v.kind))
    setting(folder, checked=time.time(), versions=[asdict(v) for v in out], about=about, main=[main, merged])
    _recognise(out, merged)
    return out


def _recognise(versions, merged):
    """Remember which version this is, for a copy that was unpacked from a zip."""
    now = installed()
    if now["kind"] or not now["sha"] or now["git"]:
        return
    v = next((v for v in versions if v.sha == now["sha"]), None)
    kind = v.kind if v else STABLE if now["sha"] in merged else ""
    if kind:
        with contextlib.suppress(OSError):
            _write(HERE / "unveil" / "installed.json", {"sha": now["sha"], "kind": kind, "ref": v.ref if v else BRANCH[kind],
                                                        "name": v.name if v else ""})


def update_for(versions, now=None):
    """The newer version of the kind in use, or None. A feature that is finished is part of stable."""
    now = now or installed()
    if not now["sha"] or now["kind"] in ("", RELEASE):
        return None
    same = next((v for v in versions if v.kind == now["kind"] and v.ref == now["ref"]), None)
    if same is None:
        same = next((v for v in versions if v.kind == STABLE), None)
    return same if same and same.sha != now["sha"] else None


# ------------------------------------------------------------------ getting one
def _updates():
    return HERE / "updates"


def why_not():
    """Why this copy can't be changed, or ""."""
    if (HERE / ".git").exists():
        return "This copy of Unveil is a git folder, so it isn't changed from here. Use git to change its version."
    try:
        _updates().mkdir(exist_ok=True)
        with tempfile.TemporaryFile(dir=_updates()):
            pass
    except OSError:
        return f"Unveil can't change the files in {HERE}. Move its folder to a place of your own, such as Documents."
    return ""


def get(v, say=lambda text, at=None: None, stop=None):
    """Download a version, and try it. say(text, how far from 0 to 1, or None). Raises Stopped, or an error
    whose text can be shown; nothing has changed then."""
    def check():
        if stop is not None and stop.is_set():
            raise Stopped

    why = why_not()
    if why:
        raise RuntimeError(why)
    new, pack = _updates() / "new", _updates() / "new.zip"
    if _read(_updates() / "ready.json").get("sha") == v.sha and (new / "Unveil.pyw").is_file():
        return                                               # got before, but Unveil wasn't closed then
    (_updates() / "ready.json").unlink(missing_ok=True)
    try:
        shutil.rmtree(new, ignore_errors=True)
        if shutil.disk_usage(_updates()).free < 300e6:
            raise RuntimeError("There isn't enough free space on this computer. Make some room, then try again.")
        say("Downloading", 0.0)
        sha = _download(v.sha, pack, say, check)
        check()
        say("Unpacking", None)
        _unpack(pack, new)
        if not all((new / n).is_file() for n in NEEDED):
            raise RuntimeError("That isn't a version of Unveil this can change to.")
        base = _read(HERE / "unveil" / "installed.json").get("files") or _shipped(installed()["sha"])
        (new / "unveil" / "commit.txt").write_text(f"{sha} {v.date}\n", encoding="utf-8")
        _write(new / "unveil" / "installed.json", {
            "sha": sha, "kind": v.kind, "ref": v.ref, "name": v.name,
            "files": {p: _blob(new / p) for p in _files(new) if p.split("/")[0] not in PROGRAM}})
        check()
        _libraries(new, say)
        check()
        say("Trying whether it starts here", None)
        _try(new)
        check()
        _write(_updates() / "ready.json", {"sha": v.sha, "base": base})
    except OSError as e:
        raise RuntimeError(f"The new version couldn't be put in Unveil's folder: {e.strerror or e}") from e
    finally:
        with contextlib.suppress(OSError):
            pack.unlink(missing_ok=True)


def _download(ref, pack, say, check):
    """The commit that arrived."""
    n, last = 0, -1
    try:
        with _open(f"{ZIP}/{REPO}/zip/{ref}", api=False) as r, open(pack, "wb") as out:
            for b in iter(lambda: r.read(1 << 17), b""):
                check()
                out.write(b)
                n += len(b)
                if n // 1_000_000 != last:                   # (GitHub doesn't say how large it is)
                    last = n // 1_000_000
                    say(f"Downloading: {last} MB", None)
    except FileNotFoundError:
        raise RuntimeError("That version isn't on GitHub any more. Check for updates again.") from None
    except (Stopped, RuntimeError):
        raise
    except Exception as e:
        raise RuntimeError(f"The download was cut off. Try again. ({e})") from e
    try:
        with zipfile.ZipFile(pack) as z:
            sha = z.comment.decode("ascii", "replace")
            whole = z.testzip() is None
    except (zipfile.BadZipFile, EOFError, OSError):
        whole = False
    if not whole or not re.fullmatch(r"[0-9a-f]{40}", sha) or (re.fullmatch(r"[0-9a-f]{40}", ref) and sha != ref):
        raise RuntimeError("The download didn't arrive in one piece, so it wasn't used. Try again.")
    return sha


def _unpack(pack, to):
    with zipfile.ZipFile(pack) as z:
        for i in z.infolist():
            parts = i.filename.split("/")[1:]                # (everything is in one folder)
            if i.is_dir() or not parts:
                continue
            if any(p in ("", ".", "..") or "\\" in p or ":" in p for p in parts):
                raise RuntimeError("The download has files in places where they don't belong, so it wasn't used.")
            f = to.joinpath(*parts)
            f.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as src, open(f, "wb") as out:
                shutil.copyfileobj(src, out)
            if i.external_attr >> 16 & 0o111:
                f.chmod(0o755)


def _blob(path):
    """A file's name in git, so that it can be compared with GitHub's list."""
    b = Path(path).read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest()


def _files(root):
    return [p.relative_to(root).as_posix() for p in sorted(Path(root).rglob("*")) if p.is_file()]


def _shipped(sha):
    """{path: blob} of what came with a version, outside the program's own folders. {}: not known."""
    if not sha:
        return {}
    try:
        return {t["path"]: t["sha"] for t in _ask(f"git/trees/{sha}?recursive=1")["tree"]
                if t["type"] == "blob" and t["path"].split("/")[0] not in PROGRAM}
    except (RuntimeError, FileNotFoundError, KeyError, ValueError):
        return {}


def _numbers(text):
    return tuple(int(x) for x in re.findall(r"\d+", text)[:3])


def _libraries(new, say):
    """Install what this version needs and the one in use didn't. Libraries in use can't be replaced meanwhile."""
    missing, old = [], []
    for line in _text(new / "requirements.txt").splitlines():
        m = re.match(r"([A-Za-z0-9_.-]+)\s*(?:>=\s*([\d.]+))?", line.split("#")[0].strip())
        if not m:
            continue
        for name in (m[1], m[1] + "-headless"):              # (Linux has OpenCV without its own windows)
            try:
                have = importlib.metadata.version(name)
                break
            except importlib.metadata.PackageNotFoundError:
                have = None
        if have is None:
            missing.append(m[0])
        elif m[2] and _numbers(have) < _numbers(m[2]):
            old.append(f"{m[1]} {m[2]}")
    if old:
        raise RuntimeError(f"This version needs newer libraries ({', '.join(old)}). Run Install_Unveil.bat (on Linux "
                           "install.sh) to get them, then try again.")
    if missing:
        say("Installing " + ", ".join(re.split("[>=<]", m)[0].strip() for m in missing), None)
        r = _run(["-m", "pip", "install", "--disable-pip-version-check", *missing], 900)
        if r.returncode:
            last = next((x for x in reversed((r.stdout + r.stderr).splitlines()) if "ERROR" in x), "")
            raise RuntimeError(f"A library this version needs couldn't be installed. {last}".strip())


def python():
    """This Python, with its output."""
    p = Path(sys.executable)
    q = p.with_name("python.exe")
    return str(q if p.name.lower() == "pythonw.exe" and q.is_file() else p)


def _run(args, secs, **env):
    try:
        return subprocess.run([python(), *map(str, args)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=secs, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
                              env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", **env))
    except subprocess.TimeoutExpired as e:
        raise RuntimeError("It took too long. Try again.") from e


TRY = """
import importlib, importlib.util, sys
sys.path.insert(0, sys.argv[1])
import unveil.app
for name in ("library_tab", "clean_tab", "review_tab", "develop_tab", "combine_tab", "settings_tab"):
    if importlib.util.find_spec("unveil." + name):
        importlib.import_module("unveil." + name)
print("it loads")
"""


def _try(new):
    """Load all of it in another Python, with a data folder of its own."""
    with tempfile.TemporaryDirectory() as tmp:
        r = _run(["-c", TRY, new], 180, APPDATA=tmp, XDG_CONFIG_HOME=tmp, QT_QPA_PLATFORM="offscreen")
    if "it loads" not in r.stdout:
        last = (r.stderr.strip().splitlines() or ["no reason given"])[-1]
        raise RuntimeError(f"That version doesn't start on this computer, so nothing was changed. ({last[:300]})")


# ------------------------------------------------------------------ changing to it
def _move(a, b):
    """Rename, with patience for a virus scanner that is looking at it."""
    b.parent.mkdir(parents=True, exist_ok=True)
    for wait in (0.1, 0.3, 0.6, 1, 2, None):
        try:
            return os.replace(a, b)
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)


def _plan(new, base):
    """[(from, to)] with paths in the program folder, in order. Unveil.pyw goes last: it starts undo() if
    this was cut off."""
    out = []

    def swap(path, comes):
        if (HERE / path).exists():
            out.append((path, f"updates/previous/{path}"))
        if comes:
            out.append((f"updates/new/{path}", path))
    for name in (*PROGRAM, *OURS):
        if (new / name).exists() or name in PROGRAM:
            swap(name, (new / name).exists())
    loose = [p for p in _files(new) if p.split("/")[0] not in (*PROGRAM, *OURS)]
    for p in sorted(set(base) - set(loose)):                 # what the version in use has, and this one hasn't
        if p.split("/")[0] not in (*PROGRAM, *OURS) and (HERE / p).is_file() and _blob(HERE / p) == base[p]:
            swap(p, False)
    for p in sorted(loose, key=lambda p: p == "Unveil.pyw"):
        here = HERE / p
        if here.is_file():
            mine = _blob(here)
            if mine == _blob(new / p) or p.endswith(".npz") and mine != base.get(p):
                continue                                     # the same, or a hot-pixel map trained here
        swap(p, True)
    return out


def _carry(a, b):
    """Files made on this computer go along from one set of program folders to the other."""
    for pattern in OWN:
        for f in a.glob(pattern):
            to = b / f.relative_to(a)
            if to.parent.is_dir():
                with contextlib.suppress(OSError):
                    shutil.copytree(f, to, dirs_exist_ok=True) if f.is_dir() else shutil.copy2(f, to)


def change(folder, say=lambda text: None):
    """Change to the version that get() got. Only while Unveil's window is closed. Everything is as it was
    if this raises an error, whose text can be shown."""
    new, before, ready = _updates() / "new", _updates() / "previous", _read(_updates() / "ready.json")
    if not ready or not (new / "Unveil.pyw").is_file():
        raise RuntimeError("The new version isn't there any more. Try again.")
    now = installed()
    try:
        say("Keeping a copy of your settings and edits")
        keep_settings(folder, now["version"])
        say("Changing the version")
        shutil.rmtree(before, ignore_errors=True)
        moves = _plan(new, ready.get("base") or {})
        _write(_updates() / "changed.json", {"from": now, "moves": moves, "to": _sha_in(new)})
        (_updates() / "moving").write_text("", encoding="utf-8")
        try:
            for a, b in moves:
                _move(HERE / a, HERE / b)
            _carry(before, HERE)
        except OSError:
            undo()
            raise
        (_updates() / "moving").unlink()
        (_updates() / "ready.json").unlink(missing_ok=True)
    except OSError as e:
        raise RuntimeError("Some of Unveil's files are in use, so the version wasn't changed. Close other programs that show "
                           f"Unveil's folder, then try again. ({e.strerror or e})") from e


def _sha_in(root):
    return _text(root / "unveil" / "commit.txt").partition(" ")[0].strip()


def before():
    """The version that undo() goes back to, as installed(), or None."""
    d = _read(_updates() / "changed.json")
    return d["from"] if d.get("from") and d.get("to") == installed()["sha"] and \
        (_updates() / "previous" / "unveil").is_dir() else None


def cut_off():
    """Whether changing the version was cut off, by a power cut for example."""
    return (_updates() / "moving").exists()


def undo():
    """Put the version before back. Can be cut off and done again."""
    moves = _read(_updates() / "changed.json").get("moves") or []
    (_updates() / "moving").write_text("", encoding="utf-8")
    (_updates() / "ready.json").unlink(missing_ok=True)
    for a, b in reversed(moves):
        a, b = HERE / a, HERE / b
        if b.exists() and not a.exists():
            _move(b, a)
    _carry(_updates() / "new", HERE)
    (_updates() / "changed.json").unlink(missing_ok=True)
    (_updates() / "moving").unlink(missing_ok=True)


def start(args=()):
    """Start Unveil. Raises OSError if it stops at once."""
    w = Path(sys.executable).with_name("pythonw.exe")
    kw = {"creationflags": 0x00000008 | 0x00000200} if os.name == "nt" else {"start_new_session": True}
    p = subprocess.Popen([str(w if w.is_file() else sys.executable), str(HERE / "Unveil.pyw"), *map(str, args)], cwd=str(HERE),
                         env=dict(os.environ, UNVEIL_RESTARTED="1"), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **kw)
    try:
        code = p.wait(6)
    except subprocess.TimeoutExpired:
        return
    if code:
        raise OSError(f"it stopped at once (code {code})")


def carry_out(what, folder, say=lambda text: None):
    """Once Unveil's window has closed: what[0] is "change", "undo" or "settings" (what[1]: the copy). Starts
    Unveil again. Returns what went wrong, or ""."""
    wrong = ""
    try:
        if what[0] == "change":
            change(folder, say)
        elif what[0] == "undo":
            say("Keeping a copy of your settings and edits")
            keep_settings(folder, installed()["version"])
            say("Going back")
            undo()
        else:
            say("Putting your settings and edits back")
            settings_back(folder, what[1])
    except (OSError, RuntimeError, zipfile.BadZipFile) as e:
        wrong = str(e)
    say("Starting Unveil")
    try:
        start()
    except OSError as e:
        if what[0] != "change" or wrong:
            return wrong or f"Unveil couldn't be started: {e}"
        try:
            undo()
            start()
            wrong = f"The other version couldn't be started, so you have the one before back. ({e})"
        except OSError as e2:
            wrong = f"Unveil couldn't be started: {e2}"
    return wrong


# ------------------------------------------------------------------ settings and edits
def keep_settings(folder, version):
    """Copy the settings, albums and edits (not photos, models or logs) into one file, since another version
    may not know all of them. The last few copies are kept."""
    folder = Path(folder)
    to = folder / KEEP_IN
    to.mkdir(parents=True, exist_ok=True)
    when = time.time()
    while any(to.glob(time.strftime("%Y-%m-%d %H.%M.%S*", time.localtime(when)))):       # (two in one second)
        when += 1
    stamp = time.strftime("%Y-%m-%d %H.%M.%S", time.localtime(when))
    part, name = to / "copy.part", to / f"{stamp} Unveil {version or 'unknown'}.zip"
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=1, strict_timestamps=False) as z:
            for d, subs, files in os.walk(folder):
                subs[:] = [s for s in subs if s not in NOT_KEPT and s != KEEP_IN]
                for f in files:
                    p = Path(d) / f
                    if p.suffix in (".lock", ".part", ".tmp") or p.stat().st_size > KEEP_SIZE:
                        continue
                    z.write(p, p.relative_to(folder).as_posix())
        os.replace(part, name)
    finally:
        part.unlink(missing_ok=True)
    for old in copies(folder)[KEEP_LAST:]:
        old.unlink(missing_ok=True)
    return name


def copies(folder):
    """The copies of the settings, the newest first."""
    return sorted((Path(folder) / KEEP_IN).glob("20*.zip"), reverse=True)


def settings_back(folder, copy):
    """Put a copy back over what is there now, of which a copy is made first. What is newer and not in the
    copy, such as the edit of another photo, stays."""
    folder = Path(folder)
    with zipfile.ZipFile(copy) as z:
        data = {i.filename: (z.read(i), i.date_time) for i in z.infolist()}
    keep_settings(folder, installed()["version"])
    for name, (b, when) in data.items():
        parts = name.split("/")
        if any(p in ("", ".", "..") or "\\" in p or ":" in p for p in parts) or name == "updates.json":
            continue
        f = folder.joinpath(*parts)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f.name + ".tmp")
        tmp.write_bytes(b)
        os.replace(tmp, f)
        with contextlib.suppress(ValueError, OverflowError, OSError):
            t = time.mktime((*when, 0, 0, -1))
            os.utime(f, (t, t))
