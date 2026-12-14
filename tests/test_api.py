"""Tests for incident API intake, approval, persistence, and concurrency."""

from __future__ import annotations

import threading
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.api import create_app
from src.sim_app import load_config, seed_scenario


def _wait_for_status(client: TestClient, run_id: str, expected: str) -> dict:
    for _ in range(300):
        response = client.get(f"/runs/{run_id}")
        if response.status_code == 200 and response.json()["status"] == expected:
            return response.json()
        time.sleep(0.01)
    raise AssertionError(f"run {run_id} did not reach status {expected}")


def _alert(alert_id: str = "ALT-API") -> dict[str, str]:
    return {
        "id": alert_id,
        "service": "ecommerce-api",
        "symptom": "HTTP 500 on /checkout",
    }


class ApiTests(unittest.TestCase):
    def test_docs_and_approved_run_persist_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = root / "prod"
            runs = root / "runs"
            app = create_app(
                prod_dir=prod,
                runs_dir=runs,
                diagnose_fn=lambda evidence, failures: {
                    "diagnosis": "invalid YAML tax_rate",
                    "citations": ["app.log"],
                    "proposed_config": {"tax_rate": 0.08, "currency": "USD", "max_items": 20},
                },
                timeout_seconds=5,
            )

            with TestClient(app) as client:
                self.assertEqual(client.get("/docs").status_code, 200)
                response = client.post("/incidents", json=_alert())
                self.assertEqual(response.status_code, 202)
                run_id = response.json()["run_id"]
                waiting = _wait_for_status(client, run_id, "awaiting_approval")
                self.assertEqual(waiting["report"]["diagnosis"], "invalid YAML tax_rate")

                decision = client.post(f"/runs/{run_id}/approve")
                self.assertEqual(decision.status_code, 200)
                final = _wait_for_status(client, run_id, "resolved")

            self.assertTrue(final["applied_to_prod"])
            self.assertEqual(load_config(prod)["tax_rate"], 0.08)
            trace_path = runs / f"{run_id}.json"
            self.assertTrue(trace_path.exists())
            trace_text = trace_path.read_text(encoding="utf-8")
            self.assertNotIn("sk_live_FAKE_SECRET_999", trace_text)
            self.assertNotIn("prod_db_secret_pw", trace_text)

    def test_reject_leaves_production_config_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "bad_config")
            before_config = (prod / "config.yaml").read_text(encoding="utf-8")
            app = create_app(
                prod_dir=prod,
                runs_dir=root / "runs",
                diagnose_fn=lambda evidence, failures: {
                    "diagnosis": "invalid tax_rate",
                    "citations": ["app.log"],
                    "proposed_config": {"tax_rate": 0.08},
                },
                timeout_seconds=5,
            )

            with TestClient(app) as client:
                run_id = client.post("/incidents", json=_alert()).json()["run_id"]
                _wait_for_status(client, run_id, "awaiting_approval")
                self.assertEqual(client.post(f"/runs/{run_id}/reject").status_code, 200)
                final = _wait_for_status(client, run_id, "rejected_by_human")

            self.assertFalse(final["applied_to_prod"])
            self.assertEqual((prod / "config.yaml").read_text(encoding="utf-8"), before_config)

    def test_missing_evidence_is_visible_as_final_run_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "missing_evidence")
            app = create_app(prod_dir=prod, runs_dir=root / "runs", timeout_seconds=5)

            with TestClient(app) as client:
                run_id = client.post("/incidents", json=_alert()).json()["run_id"]
                final = _wait_for_status(client, run_id, "stopped_missing_evidence")

            self.assertEqual(
                set(final["missing_evidence"]),
                {"app.log", "metrics.json", "deploy_history.json"},
            )

    def test_semaphore_queues_runs_after_three_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prod = seed_scenario(root / "prod", "bad_config")
            active_lock = threading.Lock()
            release_diagnosis = threading.Event()
            three_active = threading.Event()
            active = 0
            peak_active = 0

            def diagnose(evidence: dict, failures: list[str]) -> dict:
                nonlocal active, peak_active
                with active_lock:
                    active += 1
                    peak_active = max(peak_active, active)
                    if peak_active == 3:
                        three_active.set()
                release_diagnosis.wait(2)
                with active_lock:
                    active -= 1
                return {
                    "diagnosis": "invalid tax_rate",
                    "citations": ["app.log"],
                    "proposed_config": {"tax_rate": 0.08},
                }

            app = create_app(
                prod_dir=prod,
                runs_dir=root / "runs",
                diagnose_fn=diagnose,
                timeout_seconds=5,
            )

            with TestClient(app) as client:
                run_ids = [
                    client.post("/incidents", json=_alert(f"ALT-{index}")).json()["run_id"]
                    for index in range(4)
                ]
                self.assertTrue(three_active.wait(1))
                self.assertEqual(client.get(f"/runs/{run_ids[3]}").json()["status"], "queued")
                release_diagnosis.set()

                for run_id in run_ids[:3]:
                    _wait_for_status(client, run_id, "awaiting_approval")
                    self.assertEqual(client.post(f"/runs/{run_id}/reject").status_code, 200)
                _wait_for_status(client, run_ids[3], "awaiting_approval")
                self.assertEqual(client.post(f"/runs/{run_ids[3]}/reject").status_code, 200)

            self.assertEqual(peak_active, 3)


if __name__ == "__main__":
    unittest.main()
