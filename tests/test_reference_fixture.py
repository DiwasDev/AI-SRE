import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "reference_app"
if str(FIXTURE_DIR) not in sys.path:
    sys.path.insert(0, str(FIXTURE_DIR))

from app import handle_request  # noqa: E402


class ReferenceFixtureTests(unittest.TestCase):
    def test_broken_price_divisor_reproduces_http_500_and_valid_recovers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "app"
            shutil.copytree(FIXTURE_DIR, work)

            broken_cfg = work / "config.yaml"
            broken_cfg.write_text(
                "service: checkout-api\ncurrency: USD\ntax_rate: 0.08\nprice_divisor: 0\nmax_items: 20\n",
                encoding="utf-8",
            )
            status, _, trace = handle_request("POST", "/checkout", {"amount_cents": 2500, "quantity": 1}, broken_cfg)
            self.assertEqual(status, 500)
            self.assertIn("ZeroDivisionError", trace or "")

            broken_run = subprocess.run(
                [sys.executable, "verify_sandbox.py"], cwd=work, capture_output=True, text=True, check=False
            )
            self.assertEqual(broken_run.returncode, 1)
            broken_report = json.loads(broken_run.stdout.strip().splitlines()[-1])
            self.assertEqual(broken_report["checkout_status"], 500)

            broken_cfg.write_text(
                "service: checkout-api\ncurrency: USD\ntax_rate: 0.08\nprice_divisor: 100\nmax_items: 20\n",
                encoding="utf-8",
            )
            fixed_run = subprocess.run(
                [sys.executable, "verify_sandbox.py"], cwd=work, capture_output=True, text=True, check=False
            )
            self.assertEqual(fixed_run.returncode, 0)
            fixed_report = json.loads(fixed_run.stdout.strip().splitlines()[-1])
            self.assertEqual(fixed_report["checkout_status"], 200)
            self.assertTrue(fixed_report["tests_passed"])


if __name__ == "__main__":
    unittest.main()
