# Product specification — ai-sre

> Status: draft. A coding agent must not implement product code until this specification is approved through Genesis.

## Problem

On-call engineers spend too much incident time manually gathering scattered logs, metrics, and deploy/config history, forming hypotheses, and trial-patching under pressure. In v1, the agent automates bounded read-only investigation and isolated sandbox verification for a simulated e-commerce web app, then gates production application on a single human `Approve` / `Reject` decision.

## Users

- **On-call Engineer (Single Approver):** Triggers or receives the incident report, reviews cited evidence and sandbox test results, and decides `Approve` or `Reject`.

## Functional requirements

- FR-1: Accept an incident trigger for the simulated e-commerce web app (one alert triggers one incident run).
- FR-2: Gather bounded, read-only diagnostic evidence (logs, metrics, and non-secret deploy/config changes) for the affected service.
- FR-3: When telemetry or deploy/config evidence is missing or inconclusive, stop without guessing and report the exact missing evidence.
- FR-4: Propose a diagnosis and candidate fix with cited evidence, apply the fix in an isolated sandbox copy of the app, and verify that the failing behavior is resolved.
- FR-5: On sandbox failure, refine the hypothesis/fix up to a bounded retry limit; if retries exhaust, stop and report the failed attempts.
- FR-6: Present one consolidated report (cited evidence, diagnosis, proposed fix, sandbox result) to a single human approver and wait for `Approve` or `Reject`.
- FR-7: On `Approve`, apply the verified fix directly to the simulated production app and run a short post-apply health check (reporting pass/fail). On `Reject`, stop and hand over to the human.
- FR-8: Save a run trace recording evidence citations, diagnosis, sandbox results, human decision, apply outcome, and health check result.

## Non-functional requirements

- NFR-1: Read-only investigation must strictly exclude secrets and confidential credentials from reads, model prompts, and run traces.
- NFR-2: Sandbox verification must execute in isolation from the simulated production runtime so failed patch attempts never mutate production.
- NFR-3: No unsupervised production mutation: production changes occur only after sandbox verification passes and explicit human `Approve` is recorded.

## Constraints

- Minimal v1 vertical slice anchored to a simulated Python e-commerce web app and demo fault trigger (Python 3.11 local runtime).
- Single-approver gate (`Approve` / `Reject` only); direct apply to the simulated production app without GitHub PRs, CI/CD, gradual rollout, or auto-revert.

## Non-goals

- Alert deduplication, parallel early human notifications, traffic/load impact assessment, and `WaitingForProvider` background polling.
- Two-tier risk-scaled approvers, escalation timeouts, `Revise` feedback loops, and a separate Assisted Mode.
- GitHub PR creation, CI/CD pipelines, gradual/canary rollout, baseline observation windows, and automatic rollback.
- Management ROI/MTTR dashboards, alert-quality scoring, and non-config failure classes (DB crashes, scaling issues, deep code bugs).

## Acceptance criteria

- AC-1: Given a simulated e-commerce app returning HTTP 500s from a bad config change, the agent investigates read-only, diagnoses the cause with cited evidence, verifies the fix in an isolated sandbox, waits for human `Approve`, applies the fix to simulated prod, and passes the post-apply health check.
- AC-2: Given an alert with missing logs or deploy history, the agent stops without guessing, makes no sandbox or production change, and reports the exact missing evidence.
- AC-3: Given human `Reject` at the approval gate, the agent leaves simulated prod unchanged and ends the run as handed over to the human.
- AC-4: Given repeated sandbox failures beyond the retry limit, the agent stops cleanly, leaves simulated prod unchanged, and reports the failed attempts.

## Risks

- Incorrect LLM diagnosis or patch: mitigated by mandatory isolated sandbox verification before human approval and a bounded retry limit.
- Secret exposure in prompts or run traces: mitigated by bounded read-only readers that strip/exclude secrets before analysis or logging.
- Post-apply failure without auto-revert in v1: mitigated by the human approval gate and an immediate post-apply health check that stops and reports failure clearly.

## Open questions

- None for Layer 1 product scope (implementation mechanics for the simulated app, sandbox isolation, and approval prompt will be settled in the Slice 1 planning step before coding).
