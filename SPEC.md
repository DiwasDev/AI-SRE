# Product specification — ai-sre

> Status: draft (Stage 2 minimal update). A coding agent must not implement Stage 2 product code until this specification is approved through Genesis.

## Problem

On-call engineers spend too much incident time manually gathering scattered logs, metrics, and deploy/config history, forming hypotheses, and trial-patching under pressure. Layer 1 built a minimal CLI vertical slice for a simulated e-commerce app; Stage 2 (`artifacts/scope_and_constraints.md`, refined to remove premature complexity) adds a FastAPI HTTP API, YAML config support, Docker packaging + isolated container sandbox option, and simple runtime guardrails (concurrency limit, wall-clock timeout, and max model calls) while keeping the core simple.

## Users

- **On-call Engineer (Single Approver):** Triggers or inspects incidents via the FastAPI HTTP API (`/docs`) or optional CLI, reviews cited evidence and sandbox results, and decides `Approve` or `Reject`.

## Functional requirements

- FR-1: Accept an incident trigger for the simulated e-commerce web app (one alert triggers one incident run).
- FR-2: Gather bounded, read-only diagnostic evidence (logs, metrics, and non-secret deploy/config changes) for the affected service.
- FR-3: When telemetry or deploy/config evidence is missing or inconclusive, stop without guessing and report the exact missing evidence.
- FR-4: Propose a diagnosis and candidate fix with cited evidence, apply the fix in an isolated sandbox copy of the app, and verify that the failing behavior is resolved.
- FR-5: On sandbox failure, refine the hypothesis/fix up to a bounded retry limit; if retries exhaust, stop and report the failed attempts.
- FR-6: Present one consolidated report (cited evidence, diagnosis, proposed fix, sandbox result) to a single human approver and wait for `Approve` or `Reject`.
- FR-7: On `Approve`, apply the verified fix directly to the simulated production app and run a short post-apply health check (reporting pass/fail). On `Reject`, stop and hand over to the human.
- FR-8: Save a run trace recording evidence citations, diagnosis, sandbox results, human decision, apply outcome, and health check result.
- FR-9: Expose incident intake, run status/evidence inspection, and `Approve` / `Reject` decision endpoints via a FastAPI (`Uvicorn` + Pydantic, `/docs`) HTTP API using `asyncio` for non-blocking IO (CLI remains optional).
- FR-10: Use allowlisted non-secret YAML (`config.yaml` via `PyYAML` `safe_load`/`safe_dump`) as the target app config format across the simulated app, investigator, sandbox, and prod apply (replacing `config.json`).
- FR-11: Provide a `Dockerfile` (`python:3.11-slim`) and a pluggable `sandbox_fn` interface supporting both an ephemeral `docker run --rm --network=none` container runner and the offline `tempfile` sandbox runner.
- FR-12: Enforce simple per-run and concurrency guardrails in memory: `asyncio.Semaphore(max_concurrent)` (default `3`, returning busy/`429` or queuing cleanly when full), a single wall-clock `timeout_seconds` per run (stopping cleanly with gathered evidence on timeout), and a `max_model_calls` cap per run.
- FR-13: Report Gemini provider unavailability explicitly in the run status/API response without silent failure.

## Non-functional requirements

- NFR-1: Read-only investigation must strictly exclude secrets, `.env` files, and confidential credentials from reads, model prompts, and run traces (via file allowlisting and `redact_secrets`).
- NFR-2: Sandbox verification must execute in isolation from the simulated production runtime (`--network=none` in Docker mode; isolated temp dir in local mode) so failed patch attempts never mutate production.
- NFR-3: No unsupervised production mutation: production changes occur only after sandbox verification passes and explicit human `Approve` is recorded.
- NFR-4: No database in Stage 2: keep runtime state in memory and run traces in JSON files (`runs/*.json`).

## Constraints

- Python 3.11+ single-org, single-app modular monolith packaged with `Dockerfile`; runtime dependencies limited to `fastapi`, `uvicorn`, `pydantic`, `pyyaml`, and Python stdlib.
- Synthetic fixtures only (`bad_config`, `missing_evidence`).
- Single-approver `Approve` / `Reject` gate; direct apply to simulated prod without GitHub PRs, branches, canary rollouts, or auto-revert.

## Non-goals

- Databases (SQLite/PostgreSQL/ORMs), multi-tenancy (`org_id`), and custom Web UI dashboards.
- GitHub PR creation, branch automation, canary rollouts, baseline hold periods, auto-rollback, and `Revise` loops.
- Monthly spend billing engines, alert deduplication queues, multi-provider LLM failover/circuit breakers, Kubernetes, microservices, custom model training, and live production testing.

## Acceptance criteria

- AC-1: Given a simulated e-commerce app returning HTTP 500s from a bad config change, the agent investigates read-only, diagnoses the cause with cited evidence, verifies the fix in an isolated sandbox, waits for human `Approve`, applies the fix to simulated prod, and passes the post-apply health check.
- AC-2: Given an alert with missing logs or deploy history, the agent stops without guessing, makes no sandbox or production change, and reports the exact missing evidence.
- AC-3: Given human `Reject` at the approval gate, the agent leaves simulated prod unchanged and ends the run as handed over to the human.
- AC-4: Given repeated sandbox failures beyond the retry limit, the agent stops cleanly, leaves simulated prod unchanged, and reports the failed attempts.
- AC-5: FastAPI HTTP API (`/docs`) accepts an alert, runs investigation/sandbox asynchronously, exposes the consolidated report, and completes or rejects on `POST` `Approve` / `Reject`.
- AC-6: YAML (`config.yaml`) bad-config incidents are diagnosed, verified in sandbox, and applied while `secrets.env` and secret patterns remain excluded/redacted.
- AC-7: Guardrails enforce `max_model_calls`, single wall-clock `timeout_seconds` per run, and `max_concurrent` (`3`) concurrency limit, plus explicit error status when Gemini is unavailable.
- AC-8: `Dockerfile` and pluggable `sandbox_fn` support both offline `tempfile` verification and `docker run --rm --network=none` container execution.

## Risks

- Incorrect LLM diagnosis or patch: mitigated by mandatory isolated sandbox verification before human approval and `max_attempts` / `max_model_calls` caps.
- Secret/PII exposure in prompts or run traces: mitigated by file allowlisting and `redact_secrets` scrubbing before prompts or JSON trace writes.
- Stuck or runaway investigations: mitigated by single wall-clock `timeout_seconds` and `max_concurrent` semaphore.

## Open questions

- None for Layer 2 (`artifacts/scope_and_constraints.md`).
