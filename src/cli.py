"""Minimal CLI entry point for Layer 1 Slice 1."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

from src.sim_app import seed_scenario, start_server, stop_server
from src.sre_agent import gemini_diagnose, run_incident


def _interactive_approval(report: dict[str, Any]) -> str:
    print("\n=== Incident Report ===")
    print(f"Alert:      {report['alert'].get('id')} - {report['alert'].get('symptom')}")
    print(f"Diagnosis:  {report['diagnosis']}")
    print(f"Citations:  {', '.join(report['citations'])}")
    print(f"Sandbox:    {report['sandbox_result']}")
    print(f"Fix config: {json.dumps(report['proposed_config'])}")
    return input("Decision [Approve/Reject]: ")


def run_cli(
    argv: list[str] | None = None,
    diagnose_fn: Callable[[dict[str, Any], list[str]], dict[str, Any]] = gemini_diagnose,
) -> dict[str, Any]:
    """Run one simulated incident scenario via CLI arguments."""
    parser = argparse.ArgumentParser(description="Minimal AI SRE v1 demo runner")
    parser.add_argument("--scenario", choices=("bad_config", "missing_evidence"), default="bad_config")
    parser.add_argument("--prod-dir", type=Path, default=Path("sim_prod"))
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    parser.add_argument("--decision", choices=("Approve", "Reject"), default=None)
    args = parser.parse_args(argv)

    prod_dir = seed_scenario(args.prod_dir, args.scenario)
    server, _, base_url = start_server(prod_dir)
    try:
        alert = {
            "id": f"ALT-{args.scenario}",
            "service": "ecommerce-api",
            "symptom": "HTTP 500 on POST /checkout and GET /health",
        }
        approval_fn = (lambda _report: args.decision) if args.decision else _interactive_approval
        result = run_incident(
            alert=alert,
            prod_dir=prod_dir,
            runs_dir=args.runs_dir,
            diagnose_fn=diagnose_fn,
            approval_fn=approval_fn,
            prod_base_url=base_url,
        )
        print(f"\nRun status: {result['status']} | Trace: {result.get('trace_path')}")
        return result
    finally:
        stop_server(server)


if __name__ == "__main__":
    run_cli(sys.argv[1:])
