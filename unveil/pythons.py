"""Which Python Unveil runs on, and which others are on this computer. No GUI, and nothing
outside Python's own library: the installer (setup/install_unveil.py) and the check at start-up
use it before anything else is loaded.

The optional AI features that run in ONNX Runtime (smart masks, AI noise reduction) need a Python it
exists for, and it comes out months after a new Python. Everything else in Unveil works on any
Python from 3.10."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

AI = ((3, 11), (3, 12), (3, 13), (3, 14))  # there is an ONNX Runtime for these. On others Unveil warns.
ORDER = ((3, 13), (3, 14), (3, 12), (3, 11))         # which one to offer instead: the likeliest to work first
LIBRARIES = ("PySide6", "numpy", "cv2", "rawpy", "PIL")   # without these Unveil doesn't start there
HERE = Path(__file__).resolve().parent.parent
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
CHOICE = "python_choice.json"              # in the data folder: what to do without asking
RESTARTED = "UNVEIL_RESTARTED"             # set for an Unveil that was started by another: it never does so again
FEATURES = "Smart masks and AI noise reduction"


def called(version=None):
    """"Python 3.13"."""
    v = version or sys.version_info
    return f"Python {v[0]}.{v[1]}"


def runs_ai(version=None):
    """Whether the AI features can run on this Python (or on one of this version)."""
    if version is None and importlib.util.find_spec("onnxruntime") is not None:
        return True                        # it was installed by the user, so there is one
    return tuple((version or sys.version_info)[:2]) in AI


# ------------------------------------------------------------------ the others
def _registered(version):
    """Pythons in Windows' own list, also those in a folder of the user's choice."""
    try:
        import winreg as R
    except ImportError:
        return []
    out = []
    for root in (R.HKEY_CURRENT_USER, R.HKEY_LOCAL_MACHINE):
        try:
            with R.OpenKey(root, rf"Software\Python\PythonCore\{version[0]}.{version[1]}\InstallPath", 0,
                           R.KEY_READ | R.KEY_WOW64_64KEY) as k:
                try:
                    out.append(Path(R.QueryValueEx(k, "ExecutablePath")[0]))
                except OSError:
                    out.append(Path(R.QueryValue(k, None)) / "python.exe")
        except OSError:
            continue
    return out


def others():
    """Pythons on this computer that the AI features can run on, the likeliest first."""
    out = []
    base = Path(os.environ.get("LOCALAPPDATA") or "?")
    for v in ORDER:
        for d in (base / "Programs" / "Python", base / "Python", Path(os.environ.get("ProgramFiles") or "?")):
            if d.is_dir():
                for name in (f"Python{v[0]}{v[1]}*", f"pythoncore-{v[0]}.{v[1]}-*"):
                    out += sorted(d.glob(f"{name}/python.exe"))
        out += [p for p in _registered(v) if p.is_file()]
        if os.name != "nt":
            p = shutil.which(f"python{v[0]}.{v[1]}")
            out += [Path(p)] if p else []
    return list(dict.fromkeys(out))


def look(python):
    """(its version, whether Unveil's libraries are there), or None if it doesn't start."""
    code = ("import sys, json, importlib.util as u; "
            f"print(json.dumps([sys.version_info[:2], all(u.find_spec(m) for m in {LIBRARIES!r})]))")
    try:
        r = subprocess.run([str(python), "-c", code], capture_output=True, text=True, errors="replace", timeout=30,
                           cwd=str(HERE), env=_environment(), stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        version, ready = json.loads(r.stdout)
        return tuple(version), bool(ready)
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
        return None


def best():
    """(python, version, ready) of the one to use instead: one with Unveil's libraries if there is any.
    None if there is no other."""
    first = None
    for p in others():
        got = look(p)
        if got is None or got[0] not in AI:
            continue
        if got[1]:
            return p, got[0], True
        first = first or (p, got[0], False)
    return first


# ------------------------------------------------------------------ what the user chose
def remembered(folder):
    """"restart" or "stay" if the user said so for good on this version of Python, else ""."""
    try:
        d = json.loads((Path(folder) / CHOICE).read_text(encoding="utf-8"))
        return d["do"] if d["python"] == called() and d["do"] in ("restart", "stay") else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def remember(folder, do):
    """do: "restart", "stay", or "" to be asked again."""
    f = Path(folder) / CHOICE
    try:
        if do:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"python": called(), "do": do}), encoding="utf-8")
        else:
            f.unlink(missing_ok=True)
    except OSError:
        pass                               # it is asked again next time


# ------------------------------------------------------------------ starting
def _environment(**more):
    """This program's surroundings, without what belongs to the Python it runs on."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONEXECUTABLE", "__PYVENV_LAUNCHER__")}
    return dict(env, **more)


def restart(python, args=()):
    """Start Unveil in another Python. This one should end next. Raises OSError if that doesn't work."""
    w = Path(python).with_name("pythonw.exe")
    kw = {"creationflags": 0x00000008 | 0x00000200} if os.name == "nt" else {"start_new_session": True}
    p = subprocess.Popen([str(w if w.is_file() else python), str(HERE / "Unveil.pyw"), *map(str, args)], cwd=os.getcwd(),
                         env=_environment(**{RESTARTED: "1"}), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **kw)
    try:
        code = p.wait(3)                   # (its start-up window is there by then)
    except subprocess.TimeoutExpired:
        return
    if code:
        raise OSError(f"it stopped at once (code {code})")


def installer():
    """Install_Unveil.bat, where it can be used."""
    f = HERE / "Install_Unveil.bat"
    return f if os.name == "nt" and f.is_file() else None


def set_up():
    """Open the installer, which offers a Python for the AI features, in a window of its own."""
    os.startfile(str(installer()))  # noqa: S606
