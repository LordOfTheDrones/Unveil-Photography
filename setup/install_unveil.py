"""Unveil setup for Windows (started by Install.bat, which finds or installs Python first).

Installs the Python libraries Unveil needs, offers the optional programs
(ffmpeg, Darktable, GIMP) through winget, creates Start menu and desktop
shortcuts, and checks that everything loads. Safe to run again at any time:
it only adds or updates what's missing. Your photos and settings are not touched."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent            # the Unveil folder
REQ = HERE / "requirements.txt"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

OPTIONAL = [   # (name, winget id, why, how to tell it's there)
    ("ffmpeg", "Gyan.FFmpeg.Essentials", "videos keep their sound and are saved as MP4", "ffmpeg"),
    ("Darktable", "darktable.darktable", "optional second RAW developer in the Develop tab", "darktable"),
    ("GIMP 3", "GIMP.GIMP.3", "Send to GIMP and back for detailed editing", "gimp"),
]


def say(text):
    print(f"\n== {text}")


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


def run(cmd, **kw):
    print("   > " + " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd))
    return subprocess.run(cmd, **kw).returncode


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
    if os.environ.get("UNVEIL_PYTHON_CHOSEN") or runs_models(sys.executable) is not False:
        return None
    ver = f"{sys.version_info[0]}.{sys.version_info[1]}"
    say("Python")
    print(f"   Unveil's AI features (smart masks, AI noise reduction) don't work with Python {ver} yet.\n"
          f"   They are optional: you don't have to install or use them, and everything else in\n"
          f"   Unveil works without them. If you don't want them, answer n.")
    good = next((p for p in other_pythons() if runs_models(p)), None)
    if good:
        return good if ask(f"Use {good} for Unveil instead?") else None
    wg = winget()
    if not wg:
        print("   To use them, install Python 3.13 from https://www.python.org/downloads/ and run\n"
              "   Install.bat again.")
        return None
    if not ask(f"Install Python 3.13 for Unveil now? Python {ver} stays as it is"):
        return None
    run([wg, "install", "-e", "--id", "Python.Python.3.13", "--scope", "user", "--silent",
         "--accept-package-agreements", "--accept-source-agreements"])
    good = next((p for p in other_pythons() if runs_models(p)), None)
    if not good:
        print(f"!! Python 3.13 wasn't found afterwards, so Unveil is set up with Python {ver}.")
    return good


# ------------------------------------------------------------------ libraries
def install_libraries():
    say(f"Python libraries (Python {sys.version.split()[0]} at {sys.executable})")
    if sys.version_info < (3, 10):
        print("!! Unveil needs Python 3.10 or newer. Install a newer Python and run Install.bat again.")
        return False
    run([sys.executable, "-m", "pip", "install", "--upgrade", "pip", "--quiet", "--disable-pip-version-check"])
    code = run([sys.executable, "-m", "pip", "install", "--upgrade", "-r", str(REQ),
                "--disable-pip-version-check"])
    if code != 0:
        print("!! Some libraries didn't install. The usual reason is a brand-new Python that the libraries\n"
              "   don't support yet: install Python 3.13 (winget install -e --id Python.Python.3.13),\n"
              "   then run Install.bat again.")
        return False
    return True


def check_libraries():
    ok = True
    for name, mod in (("PySide6 (Qt)", "PySide6"), ("numpy", "numpy"), ("OpenCV", "cv2"),
                      ("rawpy", "rawpy"), ("Pillow", "PIL"), ("Send2Trash", "send2trash")):
        r = subprocess.run([sys.executable, "-c", f"import {mod}; print(getattr({mod}, '__version__', 'ok'))"],
                           capture_output=True, text=True)
        if r.returncode == 0:
            print(f"   {name:14} {r.stdout.strip()}")
        else:
            ok = False
            print(f"   {name:14} MISSING  {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else ''}")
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


def optional_programs():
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
            run([wg, "install", "-e", "--id", wid, "--accept-package-agreements",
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
    ico = make_icon()
    target, script = pythonw(), HERE / "Unveil.pyw"
    places = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        places.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Unveil.lnk")
    desktop = Path(os.environ.get("USERPROFILE", "~")).expanduser() / "Desktop"
    try:                                       # the real Desktop folder (it may be moved, e.g. to OneDrive)
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                           capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
        if r.returncode == 0 and r.stdout.strip():
            desktop = Path(r.stdout.strip())
    except Exception:
        pass
    if ask("Put an Unveil shortcut on the desktop?", default=True):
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
            print(f"   {'made' if r.returncode == 0 else 'FAILED'}: {lnk}" +
                  (f"  ({r.stderr.strip()[:200]})" if r.returncode else ""))
        except Exception as e:
            print(f"   FAILED: {lnk} ({e})")


def remember_python():
    """Start_Unveil.bat and the other launchers use this Python."""
    (HERE / "setup" / "python_path.txt").write_text(f"{sys.executable}\n{pythonw()}\n", encoding="utf-8")


# ---------------------------------------------------------------------- check
def self_check():
    say("Check")
    r = subprocess.run([sys.executable, "-c",
                        "import sys; sys.path.insert(0, sys.argv[1]); import unveil.core as c; "
                        "print(f'   Unveil {c.VERSION} loads; settings in {c.data_dir()}')", str(HERE)],
                       capture_output=True, text=True)
    print(r.stdout.rstrip() or f"!! Unveil didn't load: {r.stderr.strip()[-600:]}")
    if r.returncode == 0 and ask("Run the self-test now (a few minutes)? It also runs by itself later", default=False):
        run([sys.executable, str(HERE / "tests" / "run_tests.py")])


def main():
    print(f"Unveil setup - folder: {HERE}")
    other = better_python()
    if other:
        return run([str(other), "-u", str(Path(__file__).resolve())], env=dict(os.environ, UNVEIL_PYTHON_CHOSEN="1"))
    if not install_libraries():
        check_libraries()
        return 1
    if not check_libraries():
        return 1
    remember_python()
    optional_programs()
    shortcuts()
    self_check()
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
    sys.exit(main())
