"""Changes a copy of Unveil to the stable version on GitHub and back, with a real Unveil that starts each time.
For GitHub's Windows computers (windows-setup.yml), not part of the self-test: python change_version_live.py FOLDER
(FOLDER: where the copy may be made)."""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

work = Path(sys.argv[1]).resolve()
here = work / "Unveil copy"
shutil.copytree(Path(__file__).resolve().parent.parent, here, ignore=shutil.ignore_patterns(".git", "__pycache__", "updates"))
os.environ.update(APPDATA=str(work / "data"), XDG_CONFIG_HOME=str(work / "data"), QT_QPA_PLATFORM="offscreen", UNVEIL_SELF_TEST="1")
sys.path.insert(0, str(here))
from updater import versions as V  # noqa: E402

data, started, popen = V.data_folder(), [], subprocess.Popen


def keep(*a, **kw):
    p = popen(*a, **kw)
    if "Unveil.pyw" in str(a[0]):
        started.append(p)
    return p


V.subprocess.Popen = keep
data.mkdir(parents=True)
(data / "settings.json").write_text('{"workers": 2}')
(here / "setup" / "python_path.txt").write_text("mine")
first = V.installed()["version"]
try:
    stable = V.look(data)[0]
except RuntimeError as e:
    if "only so many" in str(e):           # other programs on GitHub's computers use the same address
        print("SKIPPED:", e)
        sys.exit(0)
    raise
t = time.time()
V.get(stable, lambda text, at=None: None)
print(f"got {stable.called()} in {time.time() - t:.0f} s")
for what, version in (("change", stable.version), ("undo", first)):
    t = time.time()
    wrong = V.carry_out((what,), data)
    assert not wrong, wrong
    assert V.installed()["version"] == version and (here / "setup" / "python_path.txt").read_text() == "mine"
    time.sleep(20)                         # the window is open by then, or it has failed
    assert started[-1].poll() is None, "Unveil stopped"
    log = "".join(f.read_text(encoding="utf-8", errors="replace") for f in data.glob("logs/*.log"))
    assert f"Unveil {version} starting" in log and "Start-up:" in log.split(f"Unveil {version} starting")[-1], log[-2000:]
    started[-1].kill()
    started[-1].wait()
    print(f"{what}: Unveil {version} opened its window ({time.time() - t:.0f} s)")
print("settings copies:", [c.name for c in V.copies(data)])
