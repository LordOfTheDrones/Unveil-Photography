"""Unveil: clean, review and colour infrared photos."""
import sys
from pathlib import Path

# The image processing (ir_*.py) is in engine/. First in line, so that the copies an Unveil before 1.25
# had next to Unveil.pyw are never used when a new version was unpacked over it.
ENGINE = Path(__file__).resolve().parent.parent / "engine"
if sys.path[:1] != [str(ENGINE)]:
    sys.path.insert(0, str(ENGINE))
