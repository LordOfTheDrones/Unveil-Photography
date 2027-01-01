#!/usr/bin/env bash
# Unveil - Linux installer. Made for Fedora (dnf); also works on Debian/Ubuntu (apt).
#
#   bash install.sh                       install or update
#   PYTHON=python3.13 bash install.sh     use a specific Python version
#
# Installs into ~/.local/share/unveil (program + its own Python environment with
# Qt/PySide6, numpy, OpenCV, rawpy, Pillow), adds "Unveil" to the applications
# menu and two commands: unveil (the program) and ir-hotpixel-fix (command line).
# Only ffmpeg and two small Qt helper libraries are installed system-wide, if missing.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APP="$DATA/unveil"
BIN="$HOME/.local/bin"
DESK="$DATA/applications"
ICONS="$DATA/icons/hicolor/256x256/apps"
PY="${PYTHON:-python3}"
OFFLINE="${UNVEIL_OFFLINE:-0}"          # 1 = skip system packages and downloads (testing)

say()  { printf '\n\033[1;33m== %s\033[0m\n' "$*"; }
warn() { printf '\033[1;31m!! %s\033[0m\n' "$*"; }

command -v "$PY" >/dev/null || { warn "$PY not found. Install Python 3 first (sudo dnf install python3)."; exit 1; }
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' \
    || { warn "Unveil needs Python 3.9 or newer."; exit 1; }
for f in Unveil.pyw engine/ir_hotpixel_fix.py engine/ir_color.py engine/ir_focus.py engine/ir_retouch.py engine/ir_redeye.py engine/ir_tone.py engine/ir_grade.py engine/ir_tiff.py engine/ir_files.py \
         hotpixels_D90.npz icon.png unveil/app.py unveil/core.py unveil/cleaner_logic.py updater/versions.py; do
    [[ -f "$SRC/$f" ]] || { warn "Missing $f next to install.sh - copy the whole folder."; exit 1; }
done

# ------------------------------------------------------------ system packages
# ffmpeg: cleaning videos (sound, MP4). xcb-util-cursor / libxkbcommon-x11: Qt 6
# needs them when it runs under X11/XWayland (Wayland sessions work without).
say "System packages"
if [[ "$OFFLINE" != 1 ]]; then
    if command -v dnf >/dev/null; then
        pk=()
        command -v ffmpeg >/dev/null || pk+=(ffmpeg-free)
        rpm -q xcb-util-cursor >/dev/null 2>&1 || pk+=(xcb-util-cursor)
        rpm -q libxkbcommon-x11 >/dev/null 2>&1 || pk+=(libxkbcommon-x11)
        "$PY" -c 'import venv, ensurepip' 2>/dev/null || pk+=(python3-pip)
        if ((${#pk[@]})); then
            echo "Installing: ${pk[*]} (needs your password)"
            sudo dnf install -y "${pk[@]}" || warn "Some packages didn't install - continuing."
        else
            echo "ffmpeg and the Qt helper libraries are already installed."
        fi
    elif command -v apt-get >/dev/null; then
        pk=()
        command -v ffmpeg >/dev/null || pk+=(ffmpeg)
        pk+=(libxcb-cursor0 libxkbcommon-x11-0 python3-venv)
        echo "Installing (if missing): ${pk[*]} (needs your password)"
        sudo apt-get install -y "${pk[@]}" || warn "Some packages didn't install - continuing."
    else
        warn "Please make sure ffmpeg and the xcb-cursor library are installed."
    fi
fi

# ------------------------------------------------------------- program files
say "Program files -> $APP"
mkdir -p "$APP"
if [[ -f "$APP/hotpixels_D90.npz" ]] && ! cmp -s "$SRC/hotpixels_D90.npz" "$APP/hotpixels_D90.npz"; then
    keep="$APP/hotpixels_D90.before-$(date +%Y%m%d-%H%M%S).npz"
    cp -f "$APP/hotpixels_D90.npz" "$keep"
    echo "Your previous hot-pixel map was kept as $(basename "$keep")"
fi
rm -rf "$APP/unveil"                  # replace the package wholesale (no stale modules)
cp -rf "$SRC/unveil" "$APP/"
find "$APP/unveil" -name '__pycache__' -prune -exec rm -rf {} +
rm -rf "$APP/updater" && cp -rf "$SRC/updater" "$APP/"
rm -rf "$APP/updates"                 # what the updater kept of other versions
rm -f "$APP"/ir_*.py                  # (where they were before 1.25)
rm -rf "$APP/engine"
mkdir -p "$APP/engine" && cp -f "$SRC"/engine/ir_*.py "$APP/engine/"
cp -f "$SRC/Unveil.pyw" "$SRC/hotpixels_D90.npz" "$SRC/icon.png" "$APP/"
[[ -f "$SRC/README-Linux.md" ]] && cp -f "$SRC/README-Linux.md" "$APP/"
[[ -f "$SRC/README.txt" ]] && cp -f "$SRC/README.txt" "$APP/"      # (what is new in each version: Settings > Updates)
# a zip from GitHub says which commit it is; a git folder is asked, if nothing in it was changed
if [[ -e "$SRC/.git" ]] && command -v git >/dev/null && [[ -z "$(git -C "$SRC" status --porcelain 2>&1)" ]]; then
    git -C "$SRC" log -1 --format='%H %cI' > "$APP/unveil/commit.txt" || true
fi
mkdir -p "$APP/Models"                # optional face model files go here (kept on reinstall)
[[ -f "$SRC/Models/README.txt" ]] && cp -f "$SRC/Models/README.txt" "$APP/Models/"
cp -f "$SRC"/Models/*LICENSE.txt "$APP/Models/" 2>/dev/null || true
cp -f "$SRC"/Models/*.onnx "$SRC"/Models/*.npy "$SRC"/Models/*.xml "$APP/Models/" 2>/dev/null || true
if [[ -d "$SRC/Models/blur" ]]; then       # starting blur models (copied into your settings only if missing)
    mkdir -p "$APP/Models/blur" && cp -f "$SRC"/Models/blur/*.json "$APP/Models/blur/" 2>/dev/null || true
fi
if [[ -d "$SRC/tests" ]]; then
    mkdir -p "$APP/tests" && cp -f "$SRC"/tests/run_tests.py "$SRC"/tests/photo_test.py "$APP/tests/"
fi
if [[ -d "$SRC/Actions" ]]; then
    mkdir -p "$APP/Actions"
    cp -f "$SRC"/Actions/* "$APP/Actions/" 2>/dev/null || true
fi

# ------------------------------------------------------ private Python setup
say "Python environment (PySide6/Qt, numpy, OpenCV, rawpy, Pillow) - first time takes a few minutes"
pyver() { "$1" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true; }
if [[ -n "${PYTHON:-}" && -x "$APP/venv/bin/python" && "$(pyver "$PY")" != "$(pyver "$APP/venv/bin/python")" ]]; then
    echo "Changing to Python $(pyver "$PY")"      # asked for with PYTHON=: the old environment is made again
    rm -rf "$APP/venv"
fi
if [[ ! -x "$APP/venv/bin/python" ]]; then
    "$PY" -m venv "$APP/venv"
fi
VPY="$APP/venv/bin/python"
if [[ "$OFFLINE" != 1 ]]; then
    "$VPY" -m pip install --quiet --upgrade pip
    # opencv-python-headless: the full opencv-python bundles its own Qt, which clashes with PySide6
    if ! "$VPY" -m pip install --upgrade PySide6 numpy opencv-python-headless rawpy pillow send2trash; then
        warn "Installing the Python packages failed."
        warn "If PySide6 or rawpy has no build for this Python version yet, install an older Python and use it:"
        warn "    sudo dnf install python3.13 && PYTHON=python3.13 bash install.sh"
        exit 1
    fi
    "$VPY" -m pip install --upgrade pillow-heif || \
        warn "pillow-heif couldn't be installed, so HEIC and HIF photos won't open. Everything else works."
    "$VPY" -m pip uninstall -y opencv-python >/dev/null 2>&1 || true
    # isal saves TIFFs quicker; Unveil works without it
    "$VPY" -m pip install --quiet --upgrade --only-binary=:all: isal || echo "Note: isal has no build for this computer. Saving TIFFs takes a little longer."
fi

# ---------------------------------------------------------------- launchers
say "Launchers"
mkdir -p "$BIN" "$DESK" "$ICONS"
cp -f "$SRC/icon.png" "$ICONS/unveil.png"
cat > "$BIN/unveil" <<EOF
#!/usr/bin/env bash
# Unveil - photos or folders given here open in Develop / Review
exec "$VPY" "$APP/Unveil.pyw" "\$@"
EOF
cat > "$BIN/ir-hotpixel-fix" <<EOF
#!/usr/bin/env bash
# command-line cleaner, e.g.:  ir-hotpixel-fix fix ~/Pictures/D90 --out ~/Pictures/D90-clean --map "$APP/hotpixels_D90.npz"
exec "$VPY" "$APP/engine/ir_hotpixel_fix.py" "\$@"
EOF
cat > "$BIN/unveil-change-version" <<EOF
#!/usr/bin/env bash
# choose another version of Unveil (stable, preview, a feature) without starting Unveil
exec "$VPY" "$APP/updater/change_version.py"
EOF
cat > "$BIN/unveil-self-test" <<EOF
#!/usr/bin/env bash
# checks that Unveil works on this computer (a few minutes; your photos and settings aren't touched)
exec "$VPY" "$APP/tests/run_tests.py" "\$@"
EOF
chmod +x "$BIN/unveil" "$BIN/unveil-change-version" "$BIN/ir-hotpixel-fix" "$BIN/unveil-self-test"
cat > "$DESK/unveil.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Unveil
GenericName=Infrared photo editor
Comment=Clean, review and colour infrared photos
Exec=$BIN/unveil %F
Icon=unveil
Terminal=false
Categories=Graphics;Photography;
MimeType=image/x-nikon-nef;image/x-adobe-dng;image/tiff;image/jpeg;image/png;inode/directory;
Keywords=infrared;IR;hot pixel;NEF;raw;D90;Aerochrome;
StartupWMClass=unveil
EOF
command -v update-desktop-database >/dev/null && update-desktop-database "$DESK" 2>/dev/null || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q "$DATA/icons/hicolor" 2>/dev/null || true
echo "Added \"Unveil\" to the applications menu."
case ":$PATH:" in *":$BIN:"*) ;; *) echo "Note: $BIN is not on your PATH; the menu entry still works." ;; esac

# -------------------------------------------------------------------- checks
say "Check"
"$VPY" - <<'PY'
import importlib
for name in ("PySide6", "numpy", "cv2", "rawpy", "PIL", "pillow_heif", "send2trash"):
    try:
        m = importlib.import_module(name)
        print(f"  {name:11} ok  {getattr(m, '__version__', '')}")
    except Exception as e:
        print(f"  {name:11} MISSING ({e})")
PY
"$VPY" - "$APP" <<'PY' || warn "Unveil's own modules didn't load - see the message above."
import sys
sys.path.insert(0, sys.argv[1])
import unveil.core as core
print(f"  Unveil      ok  {core.VERSION}  (settings in {core.data_dir()})")
PY
if command -v ffmpeg >/dev/null; then
    enc="$(ffmpeg -hide_banner -encoders 2>/dev/null || true)"
    if grep -q ' libx264 ' <<<"$enc"; then
        echo "  ffmpeg   ok  (H.264 via libx264)"
    elif grep -q ' libopenh264 ' <<<"$enc"; then
        echo "  ffmpeg   ok  (MP4 videos use OpenH264; the D90's AVI clips are unaffected)"
    else
        echo "  ffmpeg   ok  (no H.264 encoder: MP4 videos fall back to MPEG-4 part 2)"
    fi
else
    echo "  ffmpeg   missing - cleaned videos are saved without sound"
fi
command -v darktable-cli >/dev/null && echo "  darktable-cli found" || echo "  darktable-cli not found (optional - sudo dnf install darktable)"
command -v gimp >/dev/null && echo "  GIMP found" || echo "  GIMP not found (optional - sudo dnf install gimp, or the Flatpak)"

say "AI features (optional)"
echo "You don't have to install or use any AI in Unveil. This setup hasn't downloaded any AI model."
echo "Unveil asks before it does, the first time you click something that needs one, and"
echo "everything else works without them. They run on this computer: no photo is sent anywhere."

say "Done"
echo "Start it from the applications menu (Unveil) or run: unveil"
echo "Settings, looks and logs: ${XDG_CONFIG_HOME:-$HOME/.config}/ir-hotpixel-cleaner"
if [[ -d "$DATA/ir-hotpixel-cleaner" ]]; then
    echo "The old IR Hotpixel Cleaner is still installed and shares these settings;"
    echo "remove it any time with the old package's uninstall.sh."
fi
