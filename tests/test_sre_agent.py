"""Unit tests for the AI SRE agent covering AC-1 through AC-4 and NFR-1 through NFR-3."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.sim_app import seed_scenario, start_server, stop_server
from src.sre_agent import investigate_readonly, run_incident


class SreAgentTests(unittest.TestCase):
    def test_ac1_happy_path_approve_applies_and_passes_health_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "bad_config")
            runs = root / "runs"
            server, _, base_url = start_server(prod)
            try:
                def fake_diagnose(evidence: dict, failures: list[str]) -> dict:
                    return {
                        "diagnosis": "config.json has invalid string tax_rate '0.08_invalid'",
                        "citations": ["app.log", "deploy_history.json:dep-104"],
                        "proposed_config": {"tax_rate": 0.08, "currency": "USD", "max_items": 20},
                    }

                result = run_incident(
                    alert={"id": "ALT-1", "service": "ecommerce-api", "symptom": "HTTP 500 on /checkout"},
                    prod_dir=prod,
                    runs_dir=runs,
                    diagnose_fn=fake_diagnose,
                    approval_fn=lambda report: "Approve",
                    prod_base_url=base_url,
                )
                self.assertEqual(result["status"], "resolved")
                self.assertTrue(result["applied_to_prod"])
                self.assertTrue(result["health_check"]["passed"])
                self.assertEqual(json.loads((prod / "config.json").read_text())["tax_rate"], 0.08)

                trace_text = Path(result["trace_path"]).read_text(encoding="utf-8")
                self.assertNotIn("sk_live_FAKE_SECRET_999", trace_text)
                self.assertNotIn("prod_db_secret_pw", trace_text)
            finally:
                stop_server(server)

    def test_ac2_missing_evidence_stops_without_sandbox_or_prod_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "missing_evidence")
            before_config = (prod / "config.json").read_text(encoding="utf-8")
            called = False

            def should_not_run(evidence: dict, failures: list[str]) -> dict:
                nonlocal called
                called = True
                return {}

            result = run_incident(
                alert={"id": "ALT-2", "service": "ecommerce-api", "symptom": "HTTP 500"},
                prod_dir=prod,
                runs_dir=root / "runs",
                diagnose_fn=should_not_run,
                approval_fn=lambda report: "Approve",
            )
            self.assertFalse(called)
            self.assertEqual(result["status"], "stopped_missing_evidence")
            self.assertEqual(result["sandbox_attempts"], [])
            self.assertFalse(result["applied_to_prod"])
            self.assertEqual(set(result["missing_evidence"]), {"app.log", "metrics.json", "deploy_history.json"})
            self.assertEqual((prod / "config.json").read_text(encoding="utf-8"), before_config)

    def test_ac3_human_reject_leaves_prod_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "bad_config")
            before_config = (prod / "config.json").read_text(encoding="utf-8")

            result = run_incident(
                alert={"id": "ALT-3", "service": "ecommerce-api", "symptom": "HTTP 500"},
                prod_dir=prod,
                runs_dir=root / "runs",
                diagnose_fn=lambda ev, f: {
                    "diagnosis": "bad tax_rate",
                    "citations": ["app.log"],
                    "proposed_config": {"tax_rate": 0.08, "currency": "USD", "max_items": 20},
                },
                approval_fn=lambda report: "Reject",
            )
            self.assertEqual(result["status"], "rejected_by_human")
            self.assertFalse(result["applied_to_prod"])
            self.assertEqual((prod / "config.json").read_text(encoding="utf-8"), before_config)

    def test_ac4_repeated_sandbox_failures_stop_cleanly_without_prod_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "bad_config")
            before_config = (prod / "config.json").read_text(encoding="utf-8")

            result = run_incident(
                alert={"id": "ALT-4", "service": "ecommerce-api", "symptom": "HTTP 500"},
                prod_dir=prod,
                runs_dir=root / "runs",
                diagnose_fn=lambda ev, f: {
                    "diagnosis": "still invalid",
                    "citations": ["app.log"],
                    "proposed_config": {"tax_rate": "still_bad", "currency": "USD", "max_items": 20},
                },
                approval_fn=lambda report: "Approve",
                max_attempts=2,
            )
            self.assertEqual(result["status"], "stopped_sandbox_failed")
            self.assertEqual(len(result["sandbox_attempts"]), 2)
            self.assertFalse(result["applied_to_prod"])
            self.assertEqual((prod / "config.json").read_text(encoding="utf-8"), before_config)

    def test_nfr1_investigator_never_reads_secrets_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prod = seed_scenario(Path(tmp) / "prod", "bad_config")
            evidence, missing = investigate_readonly(prod)
            self.assertEqual(missing, [])
            serialized = json.dumps(evidence)
            self.assertNotIn("sk_live_FAKE_SECRET_999", serialized)
            self.assertNotIn("prod_db_secret_pw", serialized)


if __name__ == "__main__":
    unittest.main()
