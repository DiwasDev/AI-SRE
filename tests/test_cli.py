"""End-to-end CLI tests for Layer 1 Slice 1."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.cli import run_cli


class CliTests(unittest.TestCase):
    def test_cli_bad_config_approve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run_cli(
                [
                    "--scenario", "bad_config",
                    "--prod-dir", str(root / "prod"),
                    "--runs-dir", str(root / "runs"),
                    "--decision", "Approve",
                ],
                diagnose_fn=lambda ev, f: {
                    "diagnosis": "Invalid tax_rate in config.json",
                    "citations": ["app.log", "deploy_history.json"],
                    "proposed_config": {"tax_rate": 0.08, "currency": "USD", "max_items": 20},
                },
            )
            self.assertEqual(result["status"], "resolved")
            self.assertTrue(Path(result["trace_path"]).exists())

    def test_cli_missing_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run_cli(
                [
                    "--scenario", "missing_evidence",
                    "--prod-dir", str(root / "prod"),
                    "--runs-dir", str(root / "runs"),
                    "--decision", "Approve",
                ],
                diagnose_fn=lambda ev, f: {},
            )
            self.assertEqual(result["status"], "stopped_missing_evidence")
            self.assertFalse(result["applied_to_prod"])


if __name__ == "__main__":
    unittest.main()
