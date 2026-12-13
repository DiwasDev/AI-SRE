"""Unit tests for the simulated e-commerce app."""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from src.sim_app import seed_scenario, start_server, stop_server


def _request(url: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


class SimAppTests(unittest.TestCase):
    def test_bad_config_returns_500_then_recovers_when_fixed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prod = seed_scenario(Path(tmp), "bad_config")
            server, _, base_url = start_server(prod)
            try:
                status, _ = _request(f"{base_url}/products")
                self.assertEqual(status, 200)

                status, payload = _request(f"{base_url}/checkout", method="POST", body={"items": [{"price": 50.0, "qty": 2}]})
                self.assertEqual(status, 500)
                self.assertIn("checkout failed", payload["error"])

                status, _ = _request(f"{base_url}/health")
                self.assertEqual(status, 500)

                # Apply valid config and verify recovery.
                (prod / "config.json").write_text(
                    json.dumps({"tax_rate": 0.08, "currency": "USD", "max_items": 20}),
                    encoding="utf-8",
                )
                status, health = _request(f"{base_url}/health")
                self.assertEqual(status, 200)
                self.assertEqual(health["status"], "ok")

                status, checkout = _request(f"{base_url}/checkout", method="POST", body={"items": [{"price": 100.0, "qty": 1}]})
                self.assertEqual(status, 200)
                self.assertEqual(checkout["total"], 108.0)
            finally:
                stop_server(server)

    def test_missing_evidence_omits_telemetry_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prod = seed_scenario(Path(tmp), "missing_evidence")
            self.assertTrue((prod / "config.json").exists())
            self.assertTrue((prod / "secrets.env").exists())
            self.assertFalse((prod / "app.log").exists())
            self.assertFalse((prod / "metrics.json").exists())
            self.assertFalse((prod / "deploy_history.json").exists())


if __name__ == "__main__":
    unittest.main()
