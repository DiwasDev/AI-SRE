"""Deterministic in-sandbox check script: probes /checkout and runs unittest."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

from app import handle_request


def main() -> int:
    root = Path(__file__).resolve().parent
    status, body, err = handle_request(
        "POST", "/checkout", {"amount_cents": 2500, "quantity": 1}, root / "config.yaml"
    )
    suite = unittest.defaultTestLoader.discover(str(root / "tests"))
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    report = {
        "checkout_status": status,
        "checkout_body": body,
        "error_trace": err or "",
        "tests_passed": result.wasSuccessful() and result.testsRun > 0,
        "tests_run": result.testsRun,
    }
    print(json.dumps(report))
    return 0 if (status == 200 and report["tests_passed"]) else 1


if __name__ == "__main__":
    sys.exit(main())
