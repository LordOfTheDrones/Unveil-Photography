"""Pictures from the wording editor (tools/wording), with some wording changed: wording_pictures.py FOLDER
For looking at how it draws Unveil and its setup window on a real Windows. Uses no photos."""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools" / "wording")]
import edit_wording as W  # noqa: E402

out, work = Path(sys.argv[1]), Path(sys.argv[1]) / "wording"
out.mkdir(parents=True, exist_ok=True)
changes = W.Changes(work)
pictures = W.Pictures(changes, work)
bad = 0


def draw(name, file, old, new=None, size=(1100, 760)):
    global bad
    e = next(e for e in changes.entries if e.file == file and e.text == old)
    if new:
        print(name, changes.set(e.id, new))
    t = time.time()
    a = pictures.show(e.id, list(size))
    print(f"{name}: {time.time() - t:.1f} s, {a}")
    if a.get("error") or (name != "message" and not a["rect"]):
        bad += 1
        return
    (out / f"wording-{name}.png").write_bytes(pictures.known[a["image"].split("/")[-1][:-4]])


t = time.time()
pictures.find_all()
found = len(pictures.index["where"]) if pictures.index else 0
print(f"{found} texts found in the windows, {time.time() - t:.0f} s {pictures.index_problem}")
draw("button", "unveil/library_tab.py", "Stop developing", "Stop now, please")
draw("tip", "unveil/develop_adjust.py", "No white balance change", "Leave the white balance as the camera had it")
draw("message", "unveil/app.py", "Open {files} photos in GIMP at once?")
if sys.platform == "win32":
    draw("setup", "setup/window.xaml", "What Unveil needs", "Unveil can't do without these")
    draw("setup-end", "setup/installer.ps1", "Unveil is ready", "All done: Unveil is ready")
    draw("setup-failed", "setup/installer.ps1", "Setup didn't finish")
pictures.close()
pictures.log.close()
print("\n".join(ln for ln in (work / "wording_preview.log").read_text(encoding="utf-8").splitlines() if "propagateSizeHints" not in ln)[-3000:])
sys.exit(1 if bad or found < 1200 else 0)
