"""Unveil setup for Windows: the part that does the work.

Install_Unveil.bat opens the setup window (installer.ps1), which starts this with --look (what is on
this computer) and --window (what was ticked). With /yes, with /text, or where the window can't open,
Install_Unveil.bat starts it without either, and it asks its questions as text.

Installs the Python libraries Unveil needs, offers the optional programs
(ffmpeg, Darktable, GIMP) through winget, creates Start menu and desktop
shortcuts, and checks that everything loads. Safe to run again at any time:
it only adds or updates what's missing. Your photos and settings are not touched."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent            # the Unveil folder
REQ = HERE / "requirements.txt"
EXTRA = "isal"                     # saves TIFFs quicker; Unveil works without it where it doesn't exist
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

OPTIONAL = [   # (name, winget id, why, how to tell it's there)
    ("ffmpeg", "Gyan.FFmpeg.Essentials", "videos keep their sound and are saved as MP4", "ffmpeg"),
    ("Darktable", "darktable.darktable", "optional second RAW developer in the Develop tab", "darktable"),
    ("GIMP 3", "GIMP.GIMP.3", "Send to GIMP and back for detailed editing", "gimp"),
]


OLD_BATS = {"Install.bat": "title Unveil setup", "Run_tests.bat": "Running the Unveil self-test",
            "Run_Unveil_debug.bat": "Starts Unveil with its console output", "Light_probe.bat": "Light check: reads"}

WINDOW = False                     # started by the setup window, which draws what tell() says
TICKED = set()                     # what was ticked there: python313, ffmpeg, darktable, gimp, desktop, old
DOWNLOADS = 330e6                  # about what the libraries weigh, to move the bar evenly


def say(text):
    print(f"\n== {text}")


def tell(step, state, text="", at=None):
    """For the setup window: a step is "now" (at: how far, 0 to 1), "done", "note" (it goes on without
    it) or "fail". Everything else that is printed goes under Details there."""
    if WINDOW:
        print("@@" + json.dumps({"step": step, "state": state, "text": text, "at": at}), flush=True)


def ask(question, default=True):
    if os.environ.get("UNVEIL_YES"):
        return default
    hint = "Y/n" if default else "y/N"
    while True:
        try:
            a = input(f"   {question} [{hint}] ").strip().lower()
        except EOFError:
            return default
        if not a:
            return default
        if a in ("y", "yes"):
            return True
        if a in ("n", "no"):
            return False


def wanted(key, question, default=True):
    """What was ticked in the window, or the answer to the question."""
    return key in TICKED if WINDOW else ask(question, default)


def run(cmd, **kw):
    print("   > " + " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd), flush=True)
    return subprocess.run(cmd, **kw).returncode


def follow(cmd, heard=lambda line: False):
    """(exit code, output) of a program whose lines are passed on as they come. heard(line): True if
    that line needn't be shown."""
    print("   > " + " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd), flush=True)
    out = []
    with subprocess.Popen([str(c) for c in cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW) as p:
        for line in p.stdout:
            line = line.rstrip()
            if not heard(line) and re.search(r"\w\w", line) and not re.search("[\u2580-\u259f]", line):       # (not winget's turning line and bars)
                out.append(line)
                print("   " + line, flush=True)
    return p.returncode, "\n".join(out)


def why_not(text):
    """What to tell the user, from what pip said when it failed."""
    if "No space left" in text or "not enough space" in text or "[Errno 28]" in text:
        return "There isn't enough free space on this computer. Make some room, then try again."
    if "Retrying" in text or "ConnectionError" in text or "Temporary failure" in text or "timed out" in text:
        return "The libraries couldn't be downloaded. Check the internet connection, then try again."
    if "WinError 32" in text or "WinError 5]" in text:
        return "Some files couldn't be replaced because they are in use. Close Unveil, then try again."
    if "No matching distribution" in text or "Failed building wheel" in text or "metadata-generation-failed" in text:
        return (f"Some libraries don't work with Python {sys.version_info[0]}.{sys.version_info[1]} yet. Install Python "
                "3.13 from python.org, then try again.")
    last = next((x for x in reversed(text.splitlines()) if "ERROR:" in x), "")
    return "The libraries couldn't be installed. " + (last.split("ERROR:")[-1].strip()[:200] or "Details says why.")


class PipProgress:
    """Follows pip's output: what it is doing, and how far it is, for the window."""

    def __init__(self, tell_it):
        self.tell, self.name, self.before, self.now, self.last = tell_it, "", 0, 0, -1.0

    def __call__(self, line):
        m = re.match(r"\s*Progress (\d+) of (\d+)", line)
        if m:
            self.now, size = int(m[1]), int(m[2])
            at = min(0.8, 0.8 * (self.before + self.now) / DOWNLOADS)
            if at - self.last >= 0.005 or self.now == size:
                self.last = at
                self.tell(f"Downloading {self.name}: {self.now / 1e6:.0f} of {size / 1e6:.0f} MB" if size > 2e6 else
                          f"Downloading {self.name}", at)
            return True
        m = re.match(r"\s*(?:Downloading|Using cached) (\S+?)-\d", line)
        if m:
            self.before, self.now, self.name = self.before + self.now, 0, m[1].split("/")[-1].replace("_", " ")
        elif line.lstrip().startswith("Installing collected packages"):
            self.tell("Installing them. This can take a few minutes", 0.85)
        return False


# ------------------------------------------------------------------ the Python to use
def runs_models(python):
    """Whether ONNX Runtime, which runs the optional AI models, exists for this Python. It comes out
    months after a new Python. None: can't tell (no internet)."""
    try:
        r = subprocess.run([str(python), "-m", "pip", "install", "--dry-run", "--quiet", "--no-deps", "--only-binary=:all:",
                            "--disable-pip-version-check", "onnxruntime"],
                           capture_output=True, text=True, errors="replace", timeout=180)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode == 0:
        return True
    text = r.stdout + r.stderr
    return False if "No matching distribution" in text and "Retrying" not in text else None


def other_pythons():
    """Pythons on this computer that are a little older, the likeliest first."""
    sys.path.insert(0, str(HERE))
    from unveil import pythons
    return pythons.others()


def better_python():
    """Another Python to set Unveil up with, if this one is too new for the AI models; else None."""
    if os.environ.get("UNVEIL_PYTHON_CHOSEN") or (WINDOW and "python313" not in TICKED):
        return None
    if not WINDOW and runs_models(sys.executable) is not False:      # (the window has looked already)
        return None
    ver = f"{sys.version_info[0]}.{sys.version_info[1]}"
    say("Python")
    print(f"   Unveil's AI features (smart masks, AI noise reduction) don't work with Python {ver} yet.\n"
          f"   They are optional: you don't have to install or use them, and everything else in\n"
          "   Unveil works without them." + ("" if WINDOW else " If you don't want them, answer n."))
    good = next((p for p in other_pythons() if runs_models(p)), None)
    if good:
        return good if wanted("python313", f"Use {good} for Unveil instead?") else None
    wg = winget()
    if not wg and not WINDOW:
        print("   To use them, install Python 3.13 from https://www.python.org/downloads/ and run\n"
              "   Install_Unveil.bat again.")
        return None
    if not wanted("python313", f"Install Python 3.13 for Unveil now? Python {ver} stays as it is"):
        return None
    tell("python", "now", "Downloading and installing it. This can take a few minutes")
    if wg:
        (follow if WINDOW else run)([wg, "install", "-e", "--id", "Python.Python.3.13", "--source", "winget", "--scope", "user", "--silent",
                                     "--accept-package-agreements", "--accept-source-agreements"])
    good = next((p for p in other_pythons() if runs_models(p)), None)
    if not good:
        print(f"!! Python 3.13 wasn't found afterwards, so Unveil is set up with Python {ver}.")
        tell("python", "note", f"Python 3.13 couldn't be installed, so Unveil is set up with Python {ver}, without "
                               "the optional AI features.")
    return good


# ------------------------------------------------------------------ libraries
def install_libraries():
    say(f"Python libraries (Python {sys.version.split()[0]} at {sys.executable})")
    if sys.version_info < (3, 10):
        print("!! Unveil needs Python 3.10 or newer. Install a newer Python and run Install_Unveil.bat again.")
        return False
    if WINDOW:
        return libraries_for_window()
    run([sys.executable, "-m", "pip", "install", "--upgrade", "pip", "--quiet", "--disable-pip-version-check"])
    code = run([sys.executable, "-m", "pip", "install", "--upgrade", "-r", str(REQ),
                "--disable-pip-version-check"])
    if code != 0:
        print("!! Some libraries didn't install. The usual reason is a brand-new Python that the libraries\n"
              "   don't support yet: install Python 3.13 (winget install -e --id Python.Python.3.13),\n"
              "   then run Install_Unveil.bat again.")
        return False
    run(extra_library())
    return True


def extra_library():
    """Installs EXTRA, ready-made only. It may fail: then TIFFs are saved as before."""
    return [sys.executable, "-m", "pip", "install", "--upgrade", "--quiet", "--only-binary=:all:", "--disable-pip-version-check", EXTRA]


def libraries_for_window():
    tell("libraries", "now", "Getting ready", 0.0)
    pip = [sys.executable, "-m", "pip"]
    follow([*pip, "install", "--upgrade", "pip", "--quiet", "--disable-pip-version-check"])
    m = re.search(r"pip (\d+)\.(\d+)", follow([*pip, "--version"])[1])
    raw = ["--progress-bar", "raw"] if m and (int(m[1]), int(m[2])) >= (24, 1) else []     # (older ones can't say how far)
    tell("libraries", "now", "Looking for the newest ones", 0.02 if raw else None)
    code, text = follow([*pip, "install", "--upgrade", "-r", REQ, "--disable-pip-version-check", *raw],
                        PipProgress(lambda text, at: tell("libraries", "now", text, at)))
    if code:
        tell("libraries", "fail", why_not(text))
    else:
        follow(extra_library())
    return code == 0


def check_libraries():
    ok = True
    for name, mod in (("PySide6 (Qt)", "PySide6"), ("numpy", "numpy"), ("OpenCV", "cv2"),
                      ("rawpy", "rawpy"), ("Pillow", "PIL"), ("pillow-heif", "pillow_heif"),
                      ("Send2Trash", "send2trash")):
        r = subprocess.run([sys.executable, "-c", f"import {mod}; print(getattr({mod}, '__version__', 'ok'))"],
                           capture_output=True, text=True)
        if r.returncode == 0:
            print(f"   {name:14} {r.stdout.strip()}")
        elif mod == "pillow_heif":                      # everything else works without it
            print(f"   {name:14} MISSING, so HEIC and HIF photos won't open")
        else:
            ok = False
            last = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else ""
            print(f"   {name:14} MISSING  {last}")
            tell("libraries", "fail", f"{name} is installed but doesn't start. {last[:200]}")
    return ok


# ------------------------------------------------------------ optional programs
def winget():
    return shutil.which("winget")


def found(kind):
    sys.path.insert(0, str(HERE))
    try:
        if kind == "ffmpeg":
            from unveil.video import ffmpeg
            return ffmpeg()
        from unveil.settings_tab import find_tool
        return find_tool("darktable_cli" if kind == "darktable" else "gimp")
    except Exception:
        return None


def there(kind):
    """The same before Unveil's libraries are installed, when found() can't look yet."""
    from_path = shutil.which({"ffmpeg": "ffmpeg", "darktable": "darktable-cli", "gimp": "gimp"}[kind])
    have = found(kind) or from_path
    if have or kind == "ffmpeg":
        return str(have or "")
    from unveil import programs
    return programs.find(kind)


def programs_for_window():
    """Those that were ticked and aren't there yet. One that fails is only a note: Unveil works without."""
    wg = winget()
    for name, wid, _why, kind in OPTIONAL:
        if kind not in TICKED:
            continue
        if found(kind):
            tell(kind, "done")
            continue
        tell(kind, "now", "Downloading and installing it. Windows may ask for permission")
        if wg:
            follow([wg, "install", "-e", "--id", wid, "--source", "winget", "--accept-package-agreements", "--accept-source-agreements"])
        if found(kind):
            tell(kind, "done")
        else:
            tell(kind, "note", f"{name} wasn't installed. Unveil works without it. To try again, run setup again. If it is "
                               "installed, show Unveil where in Settings > Outside programs.")


def optional_programs():
    if WINDOW:
        return programs_for_window()
    say("Optional programs")
    wg = winget()
    for name, wid, why, kind in OPTIONAL:
        have = found(kind)
        if have:
            print(f"   {name:10} found: {have}")
            continue
        print(f"   {name:10} not found - {why}")
        if not wg:
            print(f"              (winget isn't available: install it from the Microsoft Store as\n"
                  f"               'App Installer', or install {name} yourself)")
            continue
        if ask(f"Install {name} now with winget?", default=(kind == "ffmpeg")):
            run([wg, "install", "-e", "--id", wid, "--source", "winget", "--accept-package-agreements",
                 "--accept-source-agreements"])
            have = found(kind)
            print(f"   {name:10} found: {have}" if have else
                  f"   {name:10} still not found. If it is installed, show Unveil where in Settings >\n"
                  f"              Outside programs.")


# ------------------------------------------------------------------ shortcuts
def make_icon():
    ico = HERE / "icon.ico"
    try:
        from PIL import Image
        Image.open(HERE / "icon.png").save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
                                                       (128, 128), (256, 256)])
        return ico
    except Exception as e:
        print(f"   (couldn't make the shortcut icon: {e})")
        return None


def pythonw():
    w = Path(sys.executable).with_name("pythonw.exe")
    return w if w.is_file() else Path(sys.executable)


def shortcuts():
    say("Shortcuts")
    tell("shortcuts", "now", "", 0.0)
    failed = False
    ico = make_icon()
    target, script = pythonw(), HERE / "Unveil.pyw"
    places = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        places.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Unveil.lnk")
    desktop = Path(os.environ.get("USERPROFILE", "~")).expanduser() / "Desktop"
    try:                                       # the real Desktop folder (it may be moved, e.g. to OneDrive)
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "[Console]::OutputEncoding=[Text.Encoding]::UTF8;[Environment]::GetFolderPath('Desktop')"],
                           capture_output=True, text=True, encoding="utf-8", timeout=30, creationflags=NO_WINDOW)
        if r.returncode == 0 and r.stdout.strip():
            desktop = Path(r.stdout.strip())
    except Exception:
        pass
    if wanted("desktop", "Put an Unveil shortcut on the desktop?", default=True):
        places.append(desktop / "Unveil.lnk")
    for lnk in places:
        ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);"
              "$s.TargetPath=$env:TGT;$s.Arguments='\"'+$env:SCR+'\"';$s.WorkingDirectory=$env:DIR;"
              "$s.Description='Clean, review and colour infrared photos';"
              + ("$s.IconLocation=$env:ICO;" if ico else "") + "$s.Save()")
        env = dict(os.environ, LNK=str(lnk), TGT=str(target), SCR=str(script), DIR=str(HERE), ICO=str(ico or ""))
        try:
            lnk.parent.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                               env=env, capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
            failed = failed or r.returncode != 0
            print(f"   {'made' if r.returncode == 0 else 'FAILED'}: {lnk}" +
                  (f"  ({r.stderr.strip()[:200]})" if r.returncode else ""))
        except Exception as e:
            failed = True
            print(f"   FAILED: {lnk} ({e})")
    if failed:
        tell("shortcuts", "note", "A shortcut couldn't be made. You can start Unveil with Start_Unveil.bat in its folder.")
    else:
        tell("shortcuts", "done")


def leftovers():
    """Files of an Unveil before 1.25 that a new one, unpacked over it, has in another place. Unveil
    doesn't use them any more. Only its own: the scripts by name, the .bat files by what is in them.
    installer.ps1 looks for the same ones."""
    out = [HERE / f.name for f in sorted((HERE / "engine").glob("ir_*.py")) if (HERE / f.name).is_file()]
    for name, inside in OLD_BATS.items():
        try:
            if inside in (HERE / name).read_text(encoding="utf-8", errors="replace"):
                out.append(HERE / name)
        except OSError:
            pass
    return out


def remove_leftovers():
    # not when the old Install.bat started this: Windows still reads it
    old = leftovers() if WINDOW or os.environ.get("UNVEIL_SETUP") else []
    if old and wanted("old", f"Remove {len(old)} files of an older Unveil that aren't used any more?"):
        for f in old:
            try:
                f.unlink()
                print(f"   removed: {f}")
            except OSError as e:
                print(f"   couldn't remove {f} ({e})")


def remember_python():
    """Start_Unveil.bat and the other launchers use this Python."""
    (HERE / "setup" / "python_path.txt").write_text(f"{sys.executable}\n{pythonw()}\n", encoding="utf-8")


# ---------------------------------------------------------------------- check
def self_check():
    say("Check")
    tell("check", "now", "", 0.0)
    r = subprocess.run([sys.executable, "-c",
                        "import sys; sys.path.insert(0, sys.argv[1]); import unveil.core as c; "
                        "print(f'   Unveil {c.VERSION} loads; settings in {c.data_dir()}')", str(HERE)],
                       capture_output=True, text=True)
    print(r.stdout.rstrip() or f"!! Unveil didn't load: {r.stderr.strip()[-600:]}")
    if r.returncode:
        tell("check", "fail", "Everything is installed, but Unveil doesn't start. Details says why.")
    else:
        tell("check", "done")
    if r.returncode == 0 and not WINDOW and ask("Run the self-test now (a few minutes)? It also runs by itself later", default=False):
        run([sys.executable, str(HERE / "tests" / "run_tests.py")])
    return r.returncode == 0


def look():
    """What the setup window needs to know before it asks anything."""
    sys.path.insert(0, str(HERE))
    from unveil import pythons
    ai = pythons.runs_ai()
    other = None if ai else next(iter(pythons.others()), None)
    print("@@" + json.dumps({
        "python": f"{sys.version_info[0]}.{sys.version_info[1]}", "ai": ai, "other": str(other or ""),
        "again": (HERE / "setup" / "python_path.txt").is_file(),
        **{kind: there(kind) for *_x, kind in OPTIONAL}}), flush=True)
    return 0


def main(args=()):
    global WINDOW, TICKED
    if "--look" in args:
        return look()
    if "--window" in args:
        WINDOW, TICKED = True, set(args) - {"--window"}
        sys.stderr = sys.stdout                    # (the window reads one of them)
    print(f"Unveil setup - folder: {HERE}")
    other = better_python()
    if other:
        return run([str(other), "-u", str(Path(__file__).resolve()), *args], env=dict(os.environ, UNVEIL_PYTHON_CHOSEN="1"))
    if "python313" in TICKED and os.environ.get("UNVEIL_PYTHON_CHOSEN"):
        tell("python", "done")
    if not install_libraries():
        if not WINDOW:
            check_libraries()
        return 1
    if not check_libraries():
        return 1
    remember_python()
    tell("libraries", "done")
    optional_programs()
    shortcuts()
    remove_leftovers()
    ok = self_check()
    if WINDOW:
        return 0 if ok else 1
    say("AI features (optional)")
    print("   You don't have to install or use any AI in Unveil. Setup hasn't downloaded any AI model.\n"
          "   Unveil asks before it does, the first time you click something that needs one, and\n"
          "   everything else works without them. They run on this computer: no photo is sent anywhere.")
    say("Done")
    print("   Start Unveil from the Start menu or desktop (Unveil), or double-click Start_Unveil.bat.\n"
          "   If you just installed ffmpeg, Darktable or GIMP, Unveil finds them on its next start\n"
          "   (Settings tab > Outside programs shows what it found).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
