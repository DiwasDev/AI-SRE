"""Unit tests for the AI SRE agent covering AC-1 through AC-4 and NFR-1 through NFR-3."""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
import urllib.error
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch

from src.sim_app import load_config, seed_scenario, start_server, stop_server
from src.sre_agent import (
    GeminiProviderError,
    docker_sandbox_runner,
    gemini_diagnose,
    investigate_readonly,
    run_incident,
)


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
                        "diagnosis": "config.yaml has invalid string tax_rate '0.08_invalid'",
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
                self.assertTrue((prod / "config.yaml").exists())
                self.assertFalse((prod / "config.json").exists())

                trace_text = Path(result["trace_path"]).read_text(encoding="utf-8")
                self.assertNotIn("sk_live_FAKE_SECRET_999", trace_text)
                self.assertNotIn("prod_db_secret_pw", trace_text)
            finally:
                stop_server(server)

    def test_ac2_missing_evidence_stops_without_sandbox_or_prod_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "missing_evidence")
            before_config = (prod / "config.yaml").read_text(encoding="utf-8")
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
            self.assertEqual((prod / "config.yaml").read_text(encoding="utf-8"), before_config)

    def test_ac3_human_reject_leaves_prod_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "bad_config")
            before_config = (prod / "config.yaml").read_text(encoding="utf-8")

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
            self.assertEqual((prod / "config.yaml").read_text(encoding="utf-8"), before_config)

    def test_ac4_repeated_sandbox_failures_stop_cleanly_without_prod_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "bad_config")
            before_config = (prod / "config.yaml").read_text(encoding="utf-8")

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
            self.assertEqual((prod / "config.yaml").read_text(encoding="utf-8"), before_config)

    def test_run_incident_uses_injected_sandbox_runner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "bad_config")
            called_with: list[dict] = []

            def sandbox_fn(config: dict) -> tuple[bool, str]:
                called_with.append(config)
                return True, "mock sandbox passed"

            result = run_incident(
                alert={"id": "ALT-5", "service": "ecommerce-api", "symptom": "HTTP 500"},
                prod_dir=prod,
                runs_dir=root / "runs",
                diagnose_fn=lambda ev, f: {
                    "diagnosis": "bad tax_rate",
                    "citations": ["app.log"],
                    "proposed_config": {"tax_rate": 0.08, "currency": "USD", "max_items": 20},
                },
                approval_fn=lambda report: "Reject",
                sandbox_fn=sandbox_fn,
            )
            self.assertEqual(result["status"], "rejected_by_human")
            self.assertEqual(called_with, [{"tax_rate": 0.08, "currency": "USD", "max_items": 20}])

    def test_default_model_call_budget_allows_five_attempts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "bad_config")
            calls = 0

            def diagnose(evidence: dict, failures: list[str]) -> dict:
                nonlocal calls
                calls += 1
                return {"diagnosis": "still invalid", "proposed_config": {"tax_rate": "bad"}}

            result = run_incident(
                alert={"id": "ALT-6", "service": "ecommerce-api", "symptom": "HTTP 500"},
                prod_dir=prod,
                runs_dir=root / "runs",
                diagnose_fn=diagnose,
                approval_fn=lambda report: "Reject",
                sandbox_fn=lambda config: (False, "sandbox failed"),
            )

            self.assertEqual(calls, 5)
            self.assertEqual(result["model_calls"], 5)
            self.assertEqual(len(result["sandbox_attempts"]), 5)
            self.assertEqual(result["status"], "stopped_sandbox_failed")

    def test_max_model_calls_stops_additional_attempts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "bad_config")
            calls = 0

            def diagnose(evidence: dict, failures: list[str]) -> dict:
                nonlocal calls
                calls += 1
                return {"diagnosis": "still invalid", "proposed_config": {"tax_rate": "bad"}}

            result = run_incident(
                alert={"id": "ALT-7", "service": "ecommerce-api", "symptom": "HTTP 500"},
                prod_dir=prod,
                runs_dir=root / "runs",
                diagnose_fn=diagnose,
                approval_fn=lambda report: "Reject",
                max_attempts=5,
                max_model_calls=2,
                sandbox_fn=lambda config: (False, "sandbox failed"),
            )

            self.assertEqual(calls, 2)
            self.assertEqual(result["model_calls"], 2)
            self.assertEqual(result["status"], "stopped_max_model_calls")

    def test_timeout_stops_before_sandbox_or_production_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "bad_config")
            before_config = (prod / "config.yaml").read_text(encoding="utf-8")
            sandbox_called = False

            def slow_diagnose(evidence: dict, failures: list[str]) -> dict:
                time.sleep(0.15)
                return {"diagnosis": "late", "proposed_config": {"tax_rate": 0.08}}

            def sandbox_fn(config: dict) -> tuple[bool, str]:
                nonlocal sandbox_called
                sandbox_called = True
                return True, "sandbox passed"

            result = run_incident(
                alert={"id": "ALT-8", "service": "ecommerce-api", "symptom": "HTTP 500"},
                prod_dir=prod,
                runs_dir=root / "runs",
                diagnose_fn=slow_diagnose,
                approval_fn=lambda report: "Approve",
                timeout_seconds=0.1,
                sandbox_fn=sandbox_fn,
            )

            self.assertEqual(result["status"], "stopped_timeout")
            self.assertFalse(sandbox_called)
            self.assertFalse(result["applied_to_prod"])
            self.assertEqual((prod / "config.yaml").read_text(encoding="utf-8"), before_config)

    def test_gemini_provider_error_is_reported_in_run_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "bad_config")

            def unavailable(evidence: dict, failures: list[str]) -> dict:
                raise GeminiProviderError("provider_unavailable", "Gemini unavailable (HTTP 503)")

            result = run_incident(
                alert={"id": "ALT-9", "service": "ecommerce-api", "symptom": "HTTP 500"},
                prod_dir=prod,
                runs_dir=root / "runs",
                diagnose_fn=unavailable,
            )

            self.assertEqual(result["status"], "provider_unavailable")
            self.assertEqual(result["error"], "Gemini unavailable (HTTP 503)")
            self.assertEqual(result["model_calls"], 1)
            self.assertFalse(result["applied_to_prod"])

    def test_gemini_diagnose_sanitizes_provider_outage(self) -> None:
        with (
            patch("src.sre_agent.load_env_key", return_value="placeholder-key"),
            patch("src.sre_agent.urllib.request.urlopen") as mock_urlopen,
        ):
            mock_urlopen.side_effect = urllib.error.HTTPError(
                "https://provider.invalid/?key=placeholder-key",
                503,
                "Unavailable",
                Message(),
                fp=None,
            )

            with self.assertRaisesRegex(GeminiProviderError, "Gemini unavailable \\(HTTP 503\\)") as caught:
                gemini_diagnose({}, [])

            self.assertNotIn("placeholder-key", str(caught.exception))

    @patch("src.sre_agent.subprocess.run")
    def test_docker_sandbox_runner_builds_isolated_command(self, mock_run) -> None:
        mock_run.return_value = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="GET /health -> 200, POST /checkout -> 200",
            stderr="",
        )
        proposed_config = {"tax_rate": 0.08, "currency": "USD", "max_items": 20}

        def verify_mount(
            command: list[str],
            capture_output: bool,
            text: bool,
            timeout: int,
        ) -> subprocess.CompletedProcess:
            mount = command[command.index("--mount") + 1]
            source = Path(mount.split(",source=", 1)[1].split(",target=", 1)[0])
            self.assertEqual(load_config(source), proposed_config)
            self.assertTrue(capture_output)
            self.assertTrue(text)
            self.assertEqual(timeout, 30)
            return mock_run.return_value

        mock_run.side_effect = verify_mount
        passed, detail = docker_sandbox_runner(proposed_config)

        self.assertTrue(passed)
        self.assertIn("GET /health -> 200", detail)
        command = mock_run.call_args.args[0]
        self.assertEqual(command[1:4], ["run", "--rm", "--network=none"])
        self.assertIn("--mount", command)
        self.assertEqual(command[-2], "-c")
        self.assertIn("start_server", command[-1])
        self.assertTrue(mock_run.call_args.kwargs["capture_output"])
        self.assertTrue(mock_run.call_args.kwargs["text"])
        self.assertEqual(mock_run.call_args.kwargs["timeout"], 30)

    @patch("src.sre_agent.subprocess.run")
    def test_docker_sandbox_runner_reports_container_failure(self, mock_run) -> None:
        mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="invalid config")

        passed, detail = docker_sandbox_runner({"tax_rate": "bad"})

        self.assertFalse(passed)
        self.assertEqual(detail, "invalid config")

    def test_nfr1_investigator_never_reads_secrets_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prod = seed_scenario(Path(tmp) / "prod", "bad_config")
            evidence, missing = investigate_readonly(prod)
            self.assertEqual(missing, [])
            self.assertEqual(evidence["config.yaml"]["tax_rate"], "0.08_invalid")
            serialized = json.dumps(evidence)
            self.assertNotIn("sk_live_FAKE_SECRET_999", serialized)
            self.assertNotIn("prod_db_secret_pw", serialized)


if __name__ == "__main__":
    unittest.main()
