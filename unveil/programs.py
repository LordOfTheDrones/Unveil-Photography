"""Where outside programs (Darktable, GIMP) are installed on Windows. No GUI here.

They can be there for everyone (Program Files), for one user (AppData\\Local\\Programs, as winget
often does it), or in a folder of the user's choice, which their entry in Windows' list of
installed programs tells."""
from __future__ import annotations

import os
import re
from pathlib import Path, PureWindowsPath

FOLDERS = {"darktable": ("darktable",), "gimp": ("GIMP 3", "GIMP 2")}
FILES = {"darktable": ("darktable-cli.exe",),
         "gimp": ("gimp-3.exe", "gimp-3.*.exe", "gimp-2.*.exe", "gimp.exe")}


def _listed(program):
    """Folders of the program from Windows' list of installed programs."""
    try:
        import winreg as R
    except ImportError:
        return []
    out = []
    for root in (R.HKEY_CURRENT_USER, R.HKEY_LOCAL_MACHINE):
        for view in (R.KEY_WOW64_64KEY, R.KEY_WOW64_32KEY):
            try:
                with R.OpenKey(root, r"Software\Microsoft\Windows\CurrentVersion\Uninstall", 0, R.KEY_READ | view) as k:
                    for i in range(R.QueryInfoKey(k)[0]):
                        try:
                            with R.OpenKey(k, R.EnumKey(k, i)) as one:
                                if not str(R.QueryValueEx(one, "DisplayName")[0]).lower().startswith(program):
                                    continue
                                for name in ("InstallLocation", "DisplayIcon", "UninstallString"):
                                    try:
                                        out += _folder_in(str(R.QueryValueEx(one, name)[0]))
                                    except OSError:
                                        pass
                        except OSError:
                            continue
            except OSError:
                continue
    return out


def _folder_in(value):
    """The program's folder in such an entry: a folder, or a file in it or in its bin or uninst folder."""
    m = re.match(r'\s*"([^"]+)"|\s*(.+?\.(?:exe|ico))\b', value, re.I)
    if not value.strip():
        return []
    p = PureWindowsPath((m[1] or m[2]) if m else value.strip())
    if p.suffix.lower() in (".exe", ".ico"):
        p = p.parent
    return [Path(p.parent if p.name.lower() in ("bin", "uninst") else p)]


def folders(program):
    """Where "darktable" or "gimp" may be, the likeliest first."""
    env, out = os.environ, []
    local = env.get("LOCALAPPDATA")
    for name in FOLDERS[program]:
        for base in (env.get("ProgramFiles"), env.get("ProgramW6432"), local and os.path.join(local, "Programs"),
                     env.get("ProgramFiles(x86)")):
            if base:
                out.append(Path(base) / name)
    return list(dict.fromkeys(out + _listed(program)))


def find(program):
    """The program's file, or "" when it isn't in any of these places."""
    for d in folders(program):
        for pattern in FILES[program]:
            got = [p for p in (d / "bin").glob(pattern) if p.is_file()]
            if got:                                        # (the newest version, 3.10 after 3.2)
                return str(max(got, key=lambda p: [int(x) for x in re.findall(r"\d+", p.stem)]))
    return ""
