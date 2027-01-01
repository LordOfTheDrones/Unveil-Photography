"""Optional AI models: what there is to download, fetching and checking it, and running it.
Unveil works without any of this. Shared by every feature that uses a model. No GUI here.

A feature describes what it needs once, where its own code is:

    PACK = models.Pack("masks", "Smart masks", (
        models.File("silueta.onnx", URL, SHA256, SIZE_IN_BYTES), ...),
        licence="Apache 2.0", credit="Silueta, from U-2-Net by Xuebin Qin and others",
        link="https://github.com/xuebinqin/U-2-Net")

then: PACK.ready(), PACK.missing_bytes(), PACK.download(progress, stop) in a background thread,
and models.run("silueta.onnx", {"input": array}) -> list of arrays.

Files are kept in the data folder (models/), each next to a note of its licence, and only used
when their checksum was right. A file that ships with Unveil is found in its Models folder.
The models run in ONNX Runtime (MIT), which is downloaded with the first pack into models/runtime,
apart from Unveil's other libraries. Everything runs on this computer: no photo is sent anywhere.

ONNX Runtime tells Microsoft how it is used unless it is told not to. _runtime() does that, so nothing
else may import it. (The Android app has its own, switched off in UnveilApp.kt and its manifest.)"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import os
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from . import core
from . import pythons as PY

RUNTIME = "onnxruntime"
RUNTIME_BYTES = 17_000_000                 # the Windows download (more once unpacked)
RUNTIME_NOTE = "ONNX Runtime by Microsoft, MIT licence: https://github.com/microsoft/onnxruntime"
SHIPPED = Path(__file__).resolve().parent.parent / "Models"
MAX_LOADED = 3                             # models kept in memory at once
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
QUIET = {"ORT_DISABLE_TELEMETRY": "1",     # ONNX Runtime looks at these once, while it loads. The first is meant for
         "ORT_RUNNING_UNIT_TESTS": "1"}    # this, but its Windows version only heeds the second (it does nothing else)

RUNNER = None                              # a program with a runtime of its own (the Android app) puts it here:
                                           # RUNNER(path) -> an object with run(output names or None, inputs)

PACKS = OrderedDict()                      # name -> Pack, in the order they were described
_downloading = threading.Lock()            # one download at a time
_lock = threading.RLock()                  # one model loading at a time
_loaded = OrderedDict()                    # (file name, extra output) -> (session, its lock)


class Stopped(Exception):
    """The download was cancelled."""


@dataclass(frozen=True)
class File:
    name: str
    url: str                               # "" for a file that ships in Unveil's Models folder
    sha256: str
    size: int
    inside: str = ""                       # the file's path in a zip, when url is a zip that holds it
    download_size: int = 0                 # then: the zip's size and checksum
    download_sha256: str = ""

    @property
    def to_fetch(self):
        """Bytes to download for it."""
        return self.download_size if self.inside else self.size


@dataclass(frozen=True)
class Pack:
    name: str
    label: str
    files: tuple
    licence: str = ""
    credit: str = ""
    link: str = ""
    note: str = field(default="", compare=False)
    runtime: bool = True                   # False: OpenCV runs it, so ONNX Runtime isn't needed

    def __post_init__(self):
        PACKS[self.name] = self

    def ready(self):
        """Whether this can be used now: every file is here, and so is what runs it."""
        return all(have(f) for f in self.files) and not self._needs_runtime()

    @property
    def works_here(self):
        """Whether it can be used on this Python at all, once downloaded."""
        return not self.runtime or supported()

    def _needs_runtime(self):
        return self.runtime and RUNNER is None and not runtime_ready()

    def _missing(self, only=None):
        return [f for f in self.files if not have(f) and (only is None or f.name in only)]

    def missing_bytes(self, only=None):
        """What is still to be downloaded. only: names of files, when not all are needed."""
        return sum(f.to_fetch for f in self._missing(only)) + (RUNTIME_BYTES if self._needs_runtime() else 0)

    def download(self, progress=None, stop=None, only=None):
        """Fetch what is missing (only: as in missing_bytes). progress(bytes done, bytes in all). Raises Stopped, or an
        error whose text can be shown. Call it from a background thread."""
        if not self.works_here:
            raise RuntimeError(not_here())
        with _downloading:
            todo, total, done = self._missing(only), self.missing_bytes(only), 0
            if self._needs_runtime():                      # (first: without it the files are no use)
                _check_stop(stop)
                _install_runtime(stop)
                done = RUNTIME_BYTES
                if progress:
                    progress(done, total)
            for f in todo:
                _fetch(f, (lambda n, d=done: progress(d + n, total)) if progress else None, stop)
                done += f.to_fetch
                _write_note(self)
            if progress:
                progress(total, total)

    def remove(self):
        """Delete the downloaded files that no other pack needs."""
        others = {f.name for p in PACKS.values() if p is not self for f in p.files}
        with _lock:
            for f in self.files:
                if f.url and f.name not in others:
                    for k in [k for k in _loaded if k[0] == f.name]:
                        del _loaded[k]
                    (folder() / f.name).unlink(missing_ok=True)
            (folder() / f"{self.name}-licence.txt").unlink(missing_ok=True)

    def about(self):
        """Who made it, and its licence."""
        return f"{self.credit}\nLicence: {self.licence}"


class Missing:
    """Every pack that isn't here yet, downloaded like one. What was finished stays when it is stopped."""
    name, label = "every missing model", "AI models"

    @staticmethod
    def packs():
        return [p for p in PACKS.values() if not p.ready() and p.works_here]

    def ready(self):
        return not self.packs()

    def missing_bytes(self):
        todo = self.packs()                                # (ONNX Runtime is downloaded once for all of them)
        return sum(f.to_fetch for p in todo for f in p.files if not have(f)) + \
            (RUNTIME_BYTES if any(p._needs_runtime() for p in todo) else 0)

    def download(self, progress=None, stop=None):
        """As Pack.download, one pack after another. One that fails doesn't keep the others from coming."""
        total, failed = self.missing_bytes(), []
        for p in self.packs():
            _check_stop(stop)
            done = total - self.missing_bytes()
            try:
                p.download((lambda n, _all, d=done: progress(d + n, total)) if progress else None, stop)
            except Stopped:
                raise
            except Exception as e:
                core.alog(f"Download of {p.name} failed: {e}", "warning")
                if str(e) not in failed:
                    failed.append(str(e))
        if failed:
            raise RuntimeError("\n".join(failed))

    def about(self):
        return "\n".join(f"{p.label}: {p.licence}" for p in self.packs())


def folder():
    d = core.data_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def path_of(f):
    return folder() / f.name if f.url else SHIPPED / f.name


def have(f):
    """Whether the file is here. (Quick: its checksum was right when it was downloaded, and is
    looked at again when the model is loaded.)"""
    try:
        return path_of(f).stat().st_size == f.size
    except OSError:
        return False


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _check_stop(stop):
    if stop is not None and stop.is_set():
        raise Stopped("Download cancelled")


def _fetch(f, progress, stop):
    if not f.url:
        raise RuntimeError(f"{f.name} is missing from Unveil's Models folder. Install Unveil again.")
    part, taken = folder() / (f.name + ".part"), folder() / (f.name + ".part2")
    try:
        room = f.size + (f.to_fetch if f.inside else 0)
        if shutil.disk_usage(folder()).free < room * 1.2:
            raise RuntimeError(f"There isn't enough free space for {f.name} ({room / 1e6:.0f} MB).")
        size, sha = (f.download_size, f.download_sha256) if f.inside else (f.size, f.sha256)
        h, n = hashlib.sha256(), 0
        req = urllib.request.Request(f.url, headers={"User-Agent": core.APP_NAME})
        with urllib.request.urlopen(req, timeout=30) as r, open(part, "wb") as out:
            while True:
                _check_stop(stop)
                b = r.read(1 << 18)
                if not b:
                    break
                out.write(b)
                h.update(b)
                n += len(b)
                if n > size:
                    break
                if progress:
                    progress(n)
        if n != size or h.hexdigest() != sha:
            raise RuntimeError(f"{f.name} didn't arrive in one piece, so it wasn't kept. Try again.")
        if f.inside:
            _take_out(f, part, taken)
        (taken if f.inside else part).replace(folder() / f.name)
    except OSError as e:
        raise RuntimeError(f"{f.name} couldn't be downloaded: {getattr(e, 'reason', None) or e}") from e
    finally:
        part.unlink(missing_ok=True)
        taken.unlink(missing_ok=True)


def _take_out(f, archive, to):
    """Copy only f.inside out of the zip, and check it."""
    h, n = hashlib.sha256(), 0
    try:
        with zipfile.ZipFile(archive) as z, z.open(f.inside) as src, open(to, "wb") as out:
            for b in iter(lambda: src.read(1 << 20), b""):
                n += len(b)
                if n > f.size:
                    break
                out.write(b)
                h.update(b)
    except (KeyError, zipfile.BadZipFile) as e:
        raise RuntimeError(f"{f.name} isn't in the file that was downloaded.") from e
    if n != f.size or h.hexdigest() != f.sha256:
        raise RuntimeError(f"{f.name} came out of its download damaged, so it wasn't kept.")


def _write_note(pack):
    (folder() / f"{pack.name}-licence.txt").write_text(
        "\n".join(x for x in (f"{pack.label} (downloaded by {core.APP_NAME})", pack.credit, f"Licence: {pack.licence}",
                              pack.link, pack.note, RUNTIME_NOTE if pack.runtime else "") if x) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- running them
def supported():
    """Whether ONNX Runtime, and with it most AI features, can run on this Python."""
    return RUNNER is not None or PY.runs_ai()


def not_here():
    """What to tell the user where it can't."""
    return f"{PY.FEATURES} don't work with {PY.called()}. Settings > AI models says what you can do."


def _runtime_dir():
    return core.data_dir() / "models" / "runtime"


def _runtime():
    """The onnxruntime module: the computer's own if it has one, or the downloaded one. Its reports to
    Microsoft are off before it loads, and once more afterwards for versions that don't know QUIET."""
    os.environ.update(QUIET)
    d = str(_runtime_dir())
    if d not in sys.path and os.path.isdir(d):
        sys.path.append(d)                 # (last, so it can never replace another library)
        importlib.invalidate_caches()
    ort = importlib.import_module(RUNTIME)
    if hasattr(ort, "disable_telemetry_events"):
        ort.disable_telemetry_events()
    return ort


def gives_scores():
    """Whether run() can give what a model works out on the way (also=...). Not on a phone, so far."""
    return RUNNER is None or bool(getattr(RUNNER, "also", False))


def runtime_ready():
    """Whether ONNX Runtime is installed. (Quick: it is only loaded with the first model.)"""
    if RUNTIME in sys.modules:
        return True
    if (_runtime_dir() / RUNTIME / "__init__.py").is_file():
        return _made_for_this_python()
    return importlib.util.find_spec(RUNTIME) is not None


def _made_for_this_python():
    """The downloaded one only works on the version of Python that downloaded it, which its WHEEL file tells."""
    try:
        text = next(_runtime_dir().glob(f"{RUNTIME}-*.dist-info/WHEEL")).read_text(encoding="utf-8")
    except (StopIteration, OSError):
        return True                                        # it doesn't say
    tags = [x.split(":", 1)[1].strip().split("-")[0] for x in text.splitlines() if x.startswith("Tag:")]
    return not tags or any(t in (f"cp{sys.version_info[0]}{sys.version_info[1]}", "py3") for t in tags)


def _python():
    exe = Path(sys.executable)
    plain = exe.with_name(exe.name.lower().replace("pythonw", "python"))
    return str(plain if plain.exists() else exe)


def _why_not(text):
    """What to tell the user, from what pip said when it couldn't install ONNX Runtime."""
    if "No space left" in text or "not enough space" in text:
        return "There isn't enough free space for ONNX Runtime, which runs the models."
    if "Retrying" in text or "ConnectionError" in text or "Temporary failure" in text:
        return "ONNX Runtime, which runs the models, couldn't be downloaded. Check the internet connection and try again."
    if "No matching distribution" in text:                 # pip was online, and there is none: a very new Python
        return (f"ONNX Runtime, which runs the models, doesn't work with Python {sys.version_info[0]}.{sys.version_info[1]} "
                "yet. " + ("Close Unveil and run Install_Unveil.bat in its folder: it offers to set up a Python that works."
                           if os.name == "nt" else "Install Unveil again with an older Python, for example: "
                                                   "PYTHON=python3.13 bash install.sh"))
    last = next((x for x in reversed(text.splitlines()) if x.startswith("ERROR:")), "")
    return "ONNX Runtime, which runs the models, couldn't be installed. " + (last[6:].strip()[:200] or "The log says why.")


def _install_runtime(stop=None):
    new = _runtime_dir().with_name("runtime.new")
    shutil.rmtree(new, ignore_errors=True)
    p = subprocess.Popen([_python(), "-m", "pip", "install", "--target", str(new), "--no-deps", "--only-binary=:all:",
                          "--disable-pip-version-check", "--quiet", RUNTIME],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                         creationflags=NO_WINDOW)
    try:
        while True:
            try:
                text, _ = p.communicate(timeout=0.3)
                break
            except subprocess.TimeoutExpired:
                _check_stop(stop)
        if p.returncode:
            core.alog(f"Installing ONNX Runtime failed: {text}", "warning")
            raise RuntimeError(_why_not(text))
        shutil.rmtree(_runtime_dir(), ignore_errors=True)
        new.replace(_runtime_dir())
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        shutil.rmtree(new, ignore_errors=True)
    try:
        _runtime()
    except Exception as e:
        core.alog(f"ONNX Runtime can't be used: {e}", "warning")
        raise RuntimeError("ONNX Runtime was installed but doesn't work on this computer. The log says why.") from e


def _find(name):
    for pack in PACKS.values():
        for f in pack.files:
            if f.name == name:
                return f
    raise KeyError(name)


def checked(name):
    """The path of a model file, once its checksum was found right."""
    f = _find(name)
    if not have(f):
        raise RuntimeError(f"{name} hasn't been downloaded")
    if _sha256(path_of(f)) != f.sha256:
        if f.url:
            path_of(f).unlink(missing_ok=True)             # so that it can be downloaded again
        raise RuntimeError(f"{name} is damaged. Download it again.")
    return path_of(f)


def session(name, also=""):
    """(session, lock) of a model file. Loading is slow the first time; the last few stay in memory.
    also: something the model works out on the way, as an extra output."""
    with _lock:
        hit = _loaded.pop((name, also), None)
        if hit is None:
            path = checked(name)
            while len(_loaded) >= MAX_LOADED:
                _loaded.popitem(last=False)
            hit = (RUNNER(path) if RUNNER else _onnx_session(path, also), threading.Lock())
        _loaded[name, also] = hit
        return hit


def _with_output(data, name):
    """An ONNX model with one more output. Protobuf reads two messages behind each other as one, so a
    second "graph" (field 7) that holds only an "output" (12), a value with its "name" (1), does it.
    Its "type" (2) is a tensor (1) of half floats: element type (1) 10."""
    def field(number, value):
        return bytes([number << 3 | 2, len(value)]) + value
    return data + field(7, field(12, field(1, name.encode()) + field(2, field(1, b"\x08\x0a"))))


def _onnx_session(path, also=""):
    ort = _runtime()
    o = ort.SessionOptions()
    o.log_severity_level = 3
    o.intra_op_num_threads = max(1, (os.cpu_count() or 2) - 1)             # one left for the window
    return ort.InferenceSession(_with_output(Path(path).read_bytes(), also) if also else str(path), o, providers=["CPUExecutionProvider"])


def run(name, inputs, outputs=None, also=""):
    """The model's outputs for these inputs ({name: array}). Safe from several threads.
    also: as in session(); it comes last."""
    s, lock = session(name, also)
    with lock:
        return s.run(outputs, inputs)


def unload():
    """Give the models' memory back."""
    with _lock:
        _loaded.clear()
