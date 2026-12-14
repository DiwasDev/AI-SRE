"""FastAPI interface for incident runs and human approval."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel

from src.sim_app import seed_scenario
from src.sre_agent import gemini_diagnose, redact_secrets, run_incident, verify_in_sandbox


class IncidentRequest(BaseModel):
    id: str
    service: str
    symptom: str


def create_app(
    prod_dir: Path = Path("sim_prod"),
    runs_dir: Path = Path("runs"),
    diagnose_fn: Callable[[dict[str, Any], list[str]], dict[str, Any]] = gemini_diagnose,
    sandbox_fn: Callable[[dict[str, Any]], tuple[bool, str]] = verify_in_sandbox,
    timeout_seconds: float = 300,
) -> FastAPI:
    app = FastAPI(title="AI SRE", version="1.0.0")
    semaphore = asyncio.Semaphore(3)
    production_lock = threading.Lock()
    state_lock = threading.RLock()
    runs: dict[str, dict[str, Any]] = {}
    decisions: dict[str, str] = {}
    decision_events: dict[str, threading.Event] = {}
    tasks: dict[str, asyncio.Task[None]] = {}

    def store_run(run_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        with state_lock:
            record = dict(runs.get(run_id, {}))
            record.update(updates)
            safe_record = json.loads(redact_secrets(json.dumps(record, indent=2)))
            runs[run_id] = safe_record
            runs_dir.mkdir(parents=True, exist_ok=True)
            (runs_dir / f"{run_id}.json").write_text(
                json.dumps(safe_record, indent=2) + "\n",
                encoding="utf-8",
            )
            return safe_record

    async def execute_run(run_id: str, alert: dict[str, Any]) -> None:
        async with semaphore:
            store_run(run_id, {"status": "running"})
            deadline = time.monotonic() + timeout_seconds
            decision_event = decision_events[run_id]

            def wait_for_approval(report: dict[str, Any]) -> str:
                store_run(run_id, {"status": "awaiting_approval", "report": report})
                remaining = deadline - time.monotonic()
                if remaining > 0 and decision_event.wait(remaining):
                    with state_lock:
                        return decisions.get(run_id, "Reject")
                return "Reject"

            result = await asyncio.to_thread(
                run_incident,
                alert=alert,
                prod_dir=prod_dir,
                runs_dir=runs_dir,
                diagnose_fn=diagnose_fn,
                approval_fn=wait_for_approval,
                sandbox_fn=sandbox_fn,
                timeout_seconds=timeout_seconds,
                run_id=run_id,
            )
            store_run(run_id, result)

    def finish_task(run_id: str, task: asyncio.Task[None]) -> None:
        with state_lock:
            tasks.pop(run_id, None)
            decision_events.pop(run_id, None)
            decisions.pop(run_id, None)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            store_run(run_id, {
                "status": "failed",
                "error": f"{type(error).__name__}: {error}",
            })

    @app.post("/incidents", status_code=status.HTTP_202_ACCEPTED)
    async def create_incident(request: IncidentRequest) -> dict[str, str]:
        with production_lock:
            if not (prod_dir / "config.yaml").exists():
                seed_scenario(prod_dir, "bad_config")
        run_id = f"run-{uuid.uuid4().hex}"
        with state_lock:
            decision_events[run_id] = threading.Event()
        store_run(run_id, {"run_id": run_id, "status": "queued", "alert": request.model_dump()})
        task = asyncio.create_task(execute_run(run_id, request.model_dump()))
        tasks[run_id] = task
        task.add_done_callback(lambda completed: finish_task(run_id, completed))
        return {"run_id": run_id, "status": "queued"}

    @app.get("/runs/{run_id}")
    async def get_run(run_id: str) -> dict[str, Any]:
        with state_lock:
            record = runs.get(run_id)
            if record is None:
                raise HTTPException(status_code=404, detail="run not found")
            return dict(record)

    def record_decision(run_id: str, decision: str) -> dict[str, str]:
        with state_lock:
            record = runs.get(run_id)
            if record is None:
                raise HTTPException(status_code=404, detail="run not found")
            if record.get("status") != "awaiting_approval":
                raise HTTPException(status_code=409, detail="run is not awaiting approval")
            decisions[run_id] = decision
            store_run(run_id, {"status": "decision_received", "human_decision": decision})
            decision_events[run_id].set()
        return {"run_id": run_id, "status": "decision_received", "decision": decision}

    @app.post("/runs/{run_id}/approve")
    async def approve_run(run_id: str) -> dict[str, str]:
        return record_decision(run_id, "Approve")

    @app.post("/runs/{run_id}/reject")
    async def reject_run(run_id: str) -> dict[str, str]:
        return record_decision(run_id, "Reject")

    app.state.runs = runs
    app.state.semaphore = semaphore
    return app


app = create_app()
