#!/usr/bin/env python3
"""Run the full kanban-ai test suite.

Usage:
    python3 runtests.py [-v]

Adjusts sys.path so the bundled `kanban_ai` package is importable without
requiring `pip install`. Discovers every `test_*.py` under `tests/`.
"""
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT / "skills" / "kanban-ai" / "lib"))

if __name__ == "__main__":
    verbosity = 2 if "-v" in sys.argv else 1
    loader = unittest.TestLoader()
    suite = loader.discover(str(REPO_ROOT / "tests"))
    runner = unittest.TextTestRunner(verbosity=verbosity)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
