#!/usr/bin/env python3
"""Run the repository's deterministic test suite in its local virtualenv."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def main() -> None:
    if not PYTHON.is_file():
        raise SystemExit("Local environment not found. Start once with: python3 scripts/local.py")
    raise SystemExit(subprocess.call(
        [str(PYTHON), "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v"],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": "src"},
    ))


if __name__ == "__main__":
    main()
