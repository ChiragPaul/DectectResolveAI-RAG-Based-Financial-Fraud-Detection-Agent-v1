"""Pytest path setup so backend modules import without installation."""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
for entry in (str(BACKEND_DIR), str(BACKEND_DIR / "scripts")):
    if entry not in sys.path:
        sys.path.insert(0, entry)
