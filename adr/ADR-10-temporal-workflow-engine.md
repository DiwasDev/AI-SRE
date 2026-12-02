# ADR-10: Temporal as the Durable Workflow Engine (Replaces PostgreSQL Orchestrator)

## Status
Accepted — overrides previous ADR-10 (PostgreSQL-Backed Job Queue with SKIP LOCKED).

## Context (First Principles)

Investigations can run for several minutes to 2 hours and must survive worker process crashes without losing progress. The platform's investigation pipeline is a multi-step, long-running workflow:
evidence collection → hypothesis generation → sandbox verification → human approval wait → canary rollout → recovery verification.

A previous decision (now superseded) proposed implementing durable execution via manual PostgreSQL checkpoints + a heartbeat sweeper + SKIP LOCKED job dispatch. While that approach would have worked, it requires:
- Writing and maintaining custom checkpoint serialization for every pipeline step.
- Writing and maintaining a heartbeat sweeper daemon.
- Writing and maintaining idempotency tokens for every state-mutating operation.
- Writing crash-recovery resume logic by hand.

Temporal provides all of these capabilities as a platform primitive, without custom code per step.

## Decision

**Adopt Temporal as the durable workflow engine for all investigation lifecycle orchestration.**

### What Temporal replaces
- The manual PostgreSQL `SKIP LOCKED` job queue for worker dispatch.
- The manual heartbeat + sweeper daemon for crash detection.
- The manual per-step checkpoint writes to PostgreSQL.
- The manual idempotency token management for sandbox and CI/CD calls.

### What Temporal provides
1. **Durable Execution:** Every activity (evidence collection, model call, sandbox run, canary trigger) is recorded in Temporal's append-only event history. If a worker crashes mid-step, a new worker replays the history and resumes from the last completed activity — no manual checkpoint code required.
2. **Task Queues:** Temporal task queues replace the `SKIP LOCKED` dispatch mechanism. Workers poll the Temporal task queue; the platform enforces the 3-slot concurrency ceiling via Temporal worker concurrency settings.
3. **Built-in Retry Policies:** Activity-level retry policies with configurable backoff replace manual retry loops. Applies to model calls (3 primary retries + 2 secondary failovers per Layer 4 § 4.31), sandbox runs, and CI/CD triggers.
4. **Idempotency:** Temporal workflow and activity IDs are stable across retries. Duplicate workflow execution is prevented by stable `workflow_id` keyed on `incident_id`.
5. **Timers and Signals:** Temporal timers replace manual TTL enforcement (1-hour approval TTL, 2-hour investigation ceiling, 15-minute diagnostic ceiling). Human approval is modelled as a Temporal Signal — the workflow parks itself and resumes when the engineer approves or the timer fires.
6. **Visibility:** Temporal Web UI provides workflow execution history, activity status, and failure traces — a debugging surface the custom PostgreSQL approach did not provide.

### Concurrency governance (unchanged limits, new mechanism)
- 3 active investigation slots → enforced via Temporal worker `max_concurrent_workflow_task_executors = 3`.
- 20-incident queue cap → enforced at API intake: reject new incidents when Temporal task queue depth exceeds 20 (queried via Temporal SDK before accepting intake).
- Starvation alert → retained: if an incident waits > 10 minutes, the platform emits an alert via OpenTelemetry metric.

### PostgreSQL role (unchanged for state and audit)
PostgreSQL continues to own:
- The canonical incident record and status (source of truth for dashboard reads).
- The append-only `incident_timeline` audit ledger (all events committed by Temporal activities).
- Artifact metadata and evidence references.

Temporal owns workflow execution state; PostgreSQL owns business-domain state. These are complementary, not competing.

## Infrastructure
- Temporal server runs as an additional Docker Compose service in the development environment.
- Temporal requires its own backing store; for the MVP, Temporal is configured with PostgreSQL as its persistence backend (single shared PostgreSQL instance, separate schema).
- Production deployment: managed Temporal Cloud or self-hosted Temporal server with the existing managed PostgreSQL instance.

## Overrides & Traceability
- **Supersedes:** ADR-10 (PostgreSQL-Backed Job Queue with SKIP LOCKED) — deleted.
- **Updates:** Layer 6 Q6.4, Q6.11, Q6.26 — workflow orchestration responsibility moves from custom PostgreSQL orchestrator to Temporal.
- **Consistent with:** Layer 4 § 4.17 (crash recovery), § 4.20 (execution timeouts), § 4.22 (concurrency limits), § 4.32 (approval TTL), ADR-08 (modular monolith — Temporal is a backing service, not a new microservice).

## Consequences
- **Positive:** Durable execution, crash recovery, idempotency, and timeout enforcement are platform primitives — zero custom code per step. Temporal Web UI provides operational visibility into workflow state.
- **Negative:** Temporal server is an additional operational dependency. The MVP Docker Compose file gains a Temporal service (and its own PostgreSQL schema). Engineers must learn Temporal SDK concepts (workflows, activities, signals, task queues).
- **Migration:** No data migration required — this is a greenfield platform. The Layer 6 conversation log Q6.11 entry is updated to reflect Temporal as the approved workflow orchestrator.
