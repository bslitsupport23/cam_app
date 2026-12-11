"""Run the LAN Chat test-suite (from anywhere): python lanchat/run_tests.py

Failures are also printed as GitHub annotations when running in CI.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _esc(s: str) -> str:
    return s.replace("%", "%25").replace("\r", "").replace("\n", "%0A")


def main() -> int:
    suite = unittest.defaultTestLoader.discover(str(ROOT / "lanchat" / "tests"), top_level_dir=str(ROOT))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    for kind, items in (("FAIL", result.failures), ("ERROR", result.errors)):
        for test, tb in items:
            body = "\n".join(tb.strip().splitlines()[-25:])[-3500:]
            print(f"::error title=LanChat {kind} {test.id()}::{_esc(body)}")
    print(f"::notice title=LanChat tests::ran={result.testsRun} failures={len(result.failures)} "
          f"errors={len(result.errors)} skipped={len(result.skipped)}")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
