#!/usr/bin/env python3
"""Thin wrapper to run src/main.py without PYTHONPATH."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from main import main  # type: ignore  # noqa: E402


if __name__ == "__main__":
    asyncio.run(main())
