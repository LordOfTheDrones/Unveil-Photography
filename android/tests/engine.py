"""The app's engine on a computer, for the test of the screens (ui/src/test): one call per line on
stdin, {"method", "args"}; one answer per line on stdout. With UNVEIL_RAW_LIB set it reads RAW files with
the app's own rawpy, otherwise with the one that is installed.

    python android/tests/engine.py FOLDER_FOR_THE_EDITS
"""
import base64
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()                            # not this computer's own settings
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(1 if os.environ.get("UNVEIL_RAW_LIB") else len(sys.path), str(ROOT / "android/app/src/main/python"))
out, sys.stdout = sys.stdout, sys.stderr                                      # anything printed stays out of the answers
import unveil_phone as P                                                      # noqa: E402


class Progress:
    """How far a job is, on a line of its own before the answer."""
    def at(self, x):
        print(json.dumps({"progress": x}), file=out, flush=True)


phone = P.Phone(sys.argv[1], ROOT / "hotpixels_D90.npz")
phone.report_to(Progress())


def plain(v):
    if isinstance(v, bytes):
        return {"jpeg": base64.b64encode(v).decode()}
    return [plain(x) for x in v] if isinstance(v, tuple) else v


for line in sys.stdin:
    ask = json.loads(line)
    try:
        answer = {"answer": plain(P.choices() if ask["method"] == "choices" else getattr(phone, ask["method"])(*ask["args"]))}
    except Exception as e:                                                    # noqa: BLE001
        answer = {"error": f"{type(e).__name__}: {e}"}
    print(json.dumps(answer), file=out, flush=True)
