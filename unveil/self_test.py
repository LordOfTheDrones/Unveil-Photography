"""Runs the self-test (tests/run_tests.py) and the test on your own photos (tests/photo_test.py) out of
sight: in a separate Python without a window, which gives way to everything else the computer is doing.
No GUI here; Settings shows how far it is (settings_tab.py).

It runs by itself once for each version of Unveil and Python, a moment after the window has opened.
Photos, settings and edits are never touched: the tests work in a temporary folder."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import pythons as PY

HERE = Path(__file__).resolve().parent.parent
SCRIPT, PHOTO_SCRIPT = HERE / "tests" / "run_tests.py", HERE / "tests" / "photo_test.py"
WORK = "unveil_hidden_test_"               # the temporary folders' names begin with this
TRIES = 3                                  # cut short this often (Unveil closed): it doesn't start by itself any more
NO_WINDOW = PY.NO_WINDOW
LONGEST = 3 * 3600                         # seconds; then something hangs


# ------------------------------------------------------------------ in the process that tests
def give_way():
    """No windows, few threads and the lowest priority. Call it before numpy, OpenCV and Qt load."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    if os.name == "nt":                    # (without a screen Qt doesn't look for Windows' fonts by itself)
        os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
    for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[k] = "2"
    try:
        if os.name == "nt":
            import ctypes
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = ctypes.c_void_p
            k.SetPriorityClass(ctypes.c_void_p(k.GetCurrentProcess()), 0x00000040)      # idle
        else:
            os.nice(19)
    except (OSError, AttributeError):
        pass


def leave_the_computer_alone(tmp):
    """What a window does outside its data folder: not while testing. Unveil may be running meanwhile."""
    import types
    from . import awake, gimp
    gimp.config_dirs = lambda ver: [Path(tmp) / "gimp" / (".".join(ver.split(".")[:2]) or "3.0")]
    awake._windows = awake._linux = lambda on: None
    try:
        from . import boot, notify
    except ImportError:                                   # no PySide6
        return
    from updater import panel
    panel.VersionsPanel.at_start = lambda self: None      # (it would ask GitHub)
    boot._server_name = lambda: f"Unveil-test-{os.getpid()}"
    notify.shutil = types.SimpleNamespace(which=lambda _name: None)
    notify.Notifier._tray = lambda self: None


# ------------------------------------------------------------------ in Unveil
class Report:
    """What came out of a run. results: [(PASS / FAIL / SKIP, name, note)]; problem: why there are none."""

    def __init__(self, results=(), problem="", again=()):
        self.results, self.problem, self.again = [tuple(r) for r in results], problem, list(again)

    def names(self, status):
        return [r[1] for r in self.results if r[0] == status]

    @property
    def ok(self):
        return not self.problem and not self.names("FAIL")

    def line(self):
        """One sentence for the user."""
        if self.problem:
            return self.problem
        bad, good = len(self.names("FAIL")), len(self.names("PASS"))
        skipped = len(self.names("SKIP"))
        return (f"{bad} of {bad + good} checks failed" if bad else f"All {good} checks passed") + \
            (f", {skipped} skipped" if skipped else "") + "."

    def text(self):
        """Everything, the failures first."""
        out = [self.line(), ""]
        for status, title in (("FAIL", "Failed"), ("SKIP", "Skipped"), ("PASS", "Passed")):
            rows = [r for r in self.results if r[0] == status]
            if rows:
                out += [title] + [f"  {name}{': ' if note else ''}{note if status != 'PASS' else note.splitlines()[0] if note else ''}"
                                  for _s, name, note in rows] + [""]
        if self.again:
            out += ["Failed the first time and passed the second. The computer was probably busy:"] + \
                [f"  {n}" for n in self.again] + [""]
        return "\n".join(out).rstrip() + "\n"


class Run:
    """One run, in the background. progress(done, in all) and done(Report) are called from its thread;
    done isn't called after stop()."""

    def __init__(self, progress, done, script=SCRIPT, args=(), retry=True):
        self.progress, self.done, self.script, self.args, self.retry = progress, done, Path(script), list(args), retry
        self.stopped = threading.Event()
        self.lock, self.proc = threading.Lock(), None
        self.work = None
        self.thread = threading.Thread(target=self._go, daemon=True, name="self-test")

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        """End it now, and leave nothing behind."""
        self.stopped.set()
        with self.lock:
            if self.proc is not None and self.proc.poll() is None:
                self.proc.kill()
        if self.thread.is_alive() and self.thread is not threading.current_thread():
            self.thread.join(10)

    def _go(self):
        try:
            clear_old()
            r = self._once()
            bad = r.names("FAIL")
            if self.retry and bad and not r.problem and not self.stopped.is_set():
                # some fail only because the computer is in use: those get a second chance, on their own
                second = self._once(bad)
                good = set(second.names("PASS"))
                r.results = [x for x in r.results if x[1] not in good] + [x for x in second.results if x[0] == "PASS"]
                r.again = sorted(good)
        except Exception as e:  # noqa: BLE001
            r = Report(problem=f"The test couldn't run: {e}")
        if not self.stopped.is_set():
            self.done(r)

    def _once(self, only=()):
        work = Path(tempfile.mkdtemp(prefix=WORK))
        out, tail = work / "results.txt", []
        try:
            (work / "tmp").mkdir()
            cmd = [console_python(), "-u", str(self.script), "--hidden", "--work", str(work / "tmp"), "--out", str(out), *self.args]
            if only:
                (work / "only.json").write_text(json.dumps(list(only)), encoding="utf-8")
                cmd += ["--only", str(work / "only.json")]
            total = len(only) or len(re.findall(r"^@check\(", self.script.read_text(encoding="utf-8"), re.M))
            with self.lock:
                if self.stopped.is_set():
                    return Report(problem="Stopped.")
                self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                             text=True, encoding="utf-8", errors="replace", cwd=str(HERE),
                                             env=dict(os.environ, PYTHONIOENCODING="utf-8"), creationflags=NO_WINDOW)
            late = threading.Timer(LONGEST, self.proc.kill)
            late.daemon = True
            late.start()
            try:
                for line in self.proc.stdout:
                    m = re.match(r"\[(\d+)(?:/(\d+))?\] ", line)
                    if m:
                        self.progress(int(m[1]) - 1, int(m[2] or total))
                    tail = (tail + [line.rstrip()])[-15:]
                code = self.proc.wait()
            finally:
                late.cancel()
                self.proc.stdout.close()
            try:
                return Report(json.loads(out.with_suffix(".json").read_text(encoding="utf-8")))
            except (OSError, ValueError):
                return Report(problem=f"The test ended before it was finished (code {code}).\n" + "\n".join(tail))
        finally:
            remove(work)


def console_python():
    exe = Path(sys.executable)
    plain = exe.with_name("python.exe")
    return str(plain if exe.name.lower() == "pythonw.exe" and plain.is_file() else exe)


def remove(folder):
    """Delete a temporary folder; on Windows a file can stay in use for a moment after its program ended."""
    for _ in range(10):
        shutil.rmtree(folder, ignore_errors=True)
        if not Path(folder).exists():
            return
        time.sleep(0.2)


def clear_old():
    """Folders of runs that ended with the computer."""
    for d in Path(tempfile.gettempdir()).glob(WORK + "*"):
        try:
            if time.time() - d.stat().st_mtime > 86400:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


# ------------------------------------------------------------------ once for each version
def this_one(version):
    return f"{version}, {PY.called()}"


def due(kept, version):
    """Whether it should start by itself. kept: what Unveil remembers, {"for", "tries", "line"}."""
    if os.environ.get("UNVEIL_SELF_TEST") or not SCRIPT.is_file():
        return False
    kept = kept if isinstance(kept, dict) else {}
    return kept.get("for") != this_one(version) or not kept.get("line") and int(kept.get("tries") or 0) < TRIES
