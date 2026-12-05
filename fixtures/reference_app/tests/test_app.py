import sys
import tempfile
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from app import handle_request  # noqa: E402


class ReferenceAppTests(unittest.TestCase):
    def test_health_and_checkout_with_valid_config(self) -> None:
        cfg = APP_DIR / "config.yaml"
        status, health, err = handle_request("GET", "/health", None, cfg)
        self.assertEqual((status, health, err), (200, {"status": "ok"}, None))

        status, body, err = handle_request("POST", "/checkout", {"amount_cents": 2000, "quantity": 2}, cfg)
        self.assertEqual(status, 200)
        self.assertIsNone(err)
        self.assertEqual(body, {"currency": "USD", "total": 43.2})

    def test_checkout_rejects_invalid_quantity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.yaml"
            cfg.write_text("currency: USD\ntax_rate: 0.08\nprice_divisor: 100\nmax_items: 2\n", encoding="utf-8")
            status, _, err = handle_request("POST", "/checkout", {"amount_cents": 1000, "quantity": 5}, cfg)
            self.assertEqual(status, 500)
            self.assertIsNotNone(err)


if __name__ == "__main__":
    unittest.main()
