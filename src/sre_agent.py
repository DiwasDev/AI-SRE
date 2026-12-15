"""Minimal AI SRE agent for Layer 1 Slice 1."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import yaml

from src.sim_app import save_config, start_server, stop_server

ALLOWED_EVIDENCE_FILES = ("config.yaml", "app.log", "metrics.json", "deploy_history.json")
REQUIRED_TELEMETRY_FILES = ("app.log", "metrics.json", "deploy_history.json")
SECRET_PATTERN = re.compile(r"(sk_live_[A-Za-z0-9_]+|AIza[A-Za-z0-9_\-]+|password\s*=\s*\S+)", re.IGNORECASE)


class GeminiProviderError(RuntimeError):
    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


def redact_secrets(text: str) -> str:
    """Redact accidental secret patterns before prompts or run traces."""
    return SECRET_PATTERN.sub("[REDACTED]", text)


def load_env_key(key: str = "GEMINI_API_KEY", env_path: Path = Path(".env")) -> str:
    """Read a key from os.environ or .env without logging or storing it."""
    if os.environ.get(key):
        return os.environ[key].strip()
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip().strip('"').strip("'")
    raise RuntimeError(f"missing {key} in environment or {env_path}")


def investigate_readonly(prod_dir: Path, max_log_lines: int = 50) -> tuple[dict[str, Any], list[str]]:
    """Gather bounded, secret-free diagnostic evidence from prod_dir."""
    missing: list[str] = []
    evidence: dict[str, Any] = {}

    for name in ALLOWED_EVIDENCE_FILES:
        path = prod_dir / name
        if not path.exists():
            if name in REQUIRED_TELEMETRY_FILES:
                missing.append(name)
            continue
        raw = path.read_text(encoding="utf-8").strip()
        if not raw:
            if name in REQUIRED_TELEMETRY_FILES:
                missing.append(f"{name} (empty)")
            continue
        if name == "app.log":
            lines = raw.splitlines()[-max_log_lines:]
            evidence[name] = [redact_secrets(line) for line in lines]
        elif name == "config.yaml":
            evidence[name] = yaml.safe_load(redact_secrets(raw))
        else:
            evidence[name] = json.loads(redact_secrets(raw))

    return evidence, missing


def gemini_diagnose(
    evidence: dict[str, Any],
    previous_failures: list[str],
    timeout: float = 30,
) -> dict[str, Any]:
    """Call Gemini REST API via stdlib urllib to diagnose config issues."""
    api_key = load_env_key("GEMINI_API_KEY")
    prompt = (
        "You are an AI SRE investigating HTTP 500s on a Python e-commerce service.\n"
        "Return ONLY valid JSON with keys: diagnosis (string), citations (list of strings), "
        "proposed_config (object matching config.yaml).\n"
        f"Evidence:\n{json.dumps(evidence, indent=2)}\n"
    )
    if previous_failures:
        prompt += f"\nPrevious sandbox verification failures:\n{json.dumps(previous_failures, indent=2)}\n"

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={api_key}"
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (408, 429) or exc.code >= 500:
            raise GeminiProviderError("provider_unavailable", f"Gemini unavailable (HTTP {exc.code})") from exc
        raise GeminiProviderError("provider_error", f"Gemini request failed (HTTP {exc.code})") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise GeminiProviderError("provider_unavailable", "Gemini unavailable (network request failed)") from exc
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)


def _probe_app(base_url: str) -> tuple[bool, str]:
    """Hit /health and /checkout on base_url and return (ok, detail)."""
    try:
        with urllib.request.urlopen(f"{base_url}/health", timeout=3) as resp:
            if resp.status != 200:
                return False, f"GET /health returned {resp.status}"
        req = urllib.request.Request(
            f"{base_url}/checkout",
            data=json.dumps({"items": [{"price": 100.0, "qty": 1}]}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            if resp.status != 200:
                return False, f"POST /checkout returned {resp.status}"
        return True, "GET /health -> 200, POST /checkout -> 200"
    except urllib.error.HTTPError as err:
        return False, f"HTTP {err.code}: {err.read().decode('utf-8', errors='replace')}"
    except Exception as exc:
        return False, str(exc)


def verify_in_sandbox(proposed_config: dict[str, Any]) -> tuple[bool, str]:
    """Test proposed_config in an isolated TemporaryDirectory without touching prod."""
    with tempfile.TemporaryDirectory(prefix="ai_sre_sandbox_") as tmp:
        sandbox_dir = Path(tmp)
        save_config(sandbox_dir, proposed_config)
        server, _, base_url = start_server(sandbox_dir)
        try:
            return _probe_app(base_url)
        finally:
            stop_server(server)


def _docker_command(sandbox_dir: Path) -> list[str]:
    script = (
        "from pathlib import Path\n"
        "from src.sim_app import start_server, stop_server\n"
        "from src.sre_agent import _probe_app\n"
        "server, _, base_url = start_server(Path('/sandbox'))\n"
        "try:\n"
        "    ok, detail = _probe_app(base_url)\n"
        "    print(detail)\n"
        "    raise SystemExit(0 if ok else 1)\n"
        "finally:\n"
        "    stop_server(server)\n"
    )
    return [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "--mount",
        f"type=bind,source={sandbox_dir.resolve()},target=/sandbox",
        "ai-sre:latest",
        "python",
        "-c",
        script,
    ]


def docker_sandbox_runner(proposed_config: dict[str, Any]) -> tuple[bool, str]:
    """Verify proposed_config in an isolated, network-disabled Docker container."""
    with tempfile.TemporaryDirectory(prefix="ai_sre_docker_sandbox_") as tmp:
        sandbox_dir = Path(tmp)
        save_config(sandbox_dir, proposed_config)
        try:
            result = subprocess.run(_docker_command(sandbox_dir), capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            return False, "Docker sandbox timed out after 30 seconds"
        detail = (result.stdout + result.stderr).strip()
        return result.returncode == 0, detail or f"Docker exited with status {result.returncode}"


def post_apply_health_check(prod_dir: Path, prod_base_url: str | None = None) -> tuple[bool, str]:
    """Run a short health check against simulated prod after applying the fix."""
    if prod_base_url:
        return _probe_app(prod_base_url)
    server, _, base_url = start_server(prod_dir)
    try:
        return _probe_app(base_url)
    finally:
        stop_server(server)


def _save_trace(runs_dir: Path, trace: dict[str, Any]) -> Path:
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / f"{trace['run_id']}.json"
    safe_json = redact_secrets(json.dumps(trace, indent=2) + "\n")
    path.write_text(safe_json, encoding="utf-8")
    return path


def run_incident(
    alert: dict[str, Any],
    prod_dir: Path,
    runs_dir: Path = Path("runs"),
    diagnose_fn: Callable[[dict[str, Any], list[str]], dict[str, Any]] = gemini_diagnose,
    approval_fn: Callable[[dict[str, Any]], str] | None = None,
    max_attempts: int = 5,
    prod_base_url: str | None = None,
    sandbox_fn: Callable[[dict[str, Any]], tuple[bool, str]] = verify_in_sandbox,
    max_model_calls: int = 5,
    timeout_seconds: float = 300,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Execute one bounded AI SRE incident run from alert to health check & trace."""
    if max_model_calls < 0:
        raise ValueError("max_model_calls cannot be negative")
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")

    deadline = time.monotonic() + timeout_seconds
    run_id = run_id or datetime.now(timezone.utc).strftime("run-%Y%m%dT%H%M%SZ")
    trace: dict[str, Any] = {
        "run_id": run_id,
        "alert": alert,
        "status": "started",
        "timeout_seconds": timeout_seconds,
        "max_model_calls": max_model_calls,
        "model_calls": 0,
        "evidence": {},
        "missing_evidence": [],
        "sandbox_attempts": [],
        "human_decision": None,
        "applied_to_prod": False,
        "health_check": None,
    }

    def stop_run(status: str, error: str) -> dict[str, Any]:
        trace["status"] = status
        trace["error"] = error
        trace["trace_path"] = str(_save_trace(runs_dir, trace))
        return trace

    evidence, missing = investigate_readonly(prod_dir)
    trace["evidence"] = evidence
    trace["missing_evidence"] = missing
    if missing:
        trace["status"] = "stopped_missing_evidence"
        trace["trace_path"] = str(_save_trace(runs_dir, trace))
        return trace
    if time.monotonic() >= deadline:
        return stop_run("stopped_timeout", f"run exceeded timeout_seconds={timeout_seconds}")

    failures: list[str] = []
    passed_proposal: dict[str, Any] | None = None
    for attempt_num in range(1, max_attempts + 1):
        if time.monotonic() >= deadline:
            return stop_run("stopped_timeout", f"run exceeded timeout_seconds={timeout_seconds}")
        if trace["model_calls"] >= max_model_calls:
            return stop_run("stopped_max_model_calls", "max_model_calls limit reached")

        trace["model_calls"] += 1
        try:
            if diagnose_fn is gemini_diagnose:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return stop_run("stopped_timeout", f"run exceeded timeout_seconds={timeout_seconds}")
                proposal = gemini_diagnose(
                    evidence,
                    failures,
                    timeout=min(30, remaining),
                )
            else:
                proposal = diagnose_fn(evidence, failures)
        except GeminiProviderError as exc:
            if time.monotonic() >= deadline:
                return stop_run("stopped_timeout", f"run exceeded timeout_seconds={timeout_seconds}")
            return stop_run(exc.status, str(exc))

        if time.monotonic() >= deadline:
            return stop_run("stopped_timeout", f"run exceeded timeout_seconds={timeout_seconds}")

        ok, detail = sandbox_fn(proposal["proposed_config"])
        trace["sandbox_attempts"].append({
            "attempt": attempt_num,
            "diagnosis": proposal.get("diagnosis", ""),
            "citations": proposal.get("citations", []),
            "proposed_config": proposal["proposed_config"],
            "passed": ok,
            "detail": detail,
        })
        if time.monotonic() >= deadline:
            return stop_run("stopped_timeout", f"run exceeded timeout_seconds={timeout_seconds}")
        if ok:
            passed_proposal = proposal
            break
        failures.append(f"Attempt {attempt_num}: {detail}")

    if passed_proposal is None:
        trace["status"] = "stopped_sandbox_failed"
        trace["trace_path"] = str(_save_trace(runs_dir, trace))
        return trace

    report = {
        "alert": alert,
        "citations": passed_proposal.get("citations", []),
        "diagnosis": passed_proposal.get("diagnosis", ""),
        "proposed_config": passed_proposal["proposed_config"],
        "sandbox_result": trace["sandbox_attempts"][-1]["detail"],
    }
    if time.monotonic() >= deadline:
        return stop_run("stopped_timeout", f"run exceeded timeout_seconds={timeout_seconds}")
    raw_decision = approval_fn(report) if approval_fn else input("Decision [Approve/Reject]: ")
    decision = "Approve" if raw_decision.strip().lower() == "approve" else "Reject"
    trace["human_decision"] = decision

    if time.monotonic() >= deadline:
        return stop_run("stopped_timeout", f"run exceeded timeout_seconds={timeout_seconds}")
    if decision != "Approve":
        trace["status"] = "rejected_by_human"
        trace["trace_path"] = str(_save_trace(runs_dir, trace))
        return trace

    save_config(prod_dir, passed_proposal["proposed_config"])
    trace["applied_to_prod"] = True
    hc_ok, hc_detail = post_apply_health_check(prod_dir, prod_base_url=prod_base_url)
    trace["health_check"] = {"passed": hc_ok, "detail": hc_detail}
    if time.monotonic() >= deadline:
        return stop_run("stopped_timeout", f"run exceeded timeout_seconds={timeout_seconds}")
    trace["status"] = "resolved" if hc_ok else "post_apply_health_check_failed"
    trace["trace_path"] = str(_save_trace(runs_dir, trace))
    return trace
