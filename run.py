#!/usr/bin/env python3
"""Start the same controller from Python, without a conversational Codex session."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from mathpaperverifier.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
