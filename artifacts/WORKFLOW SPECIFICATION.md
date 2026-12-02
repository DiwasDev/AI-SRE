# AI SRE Platform — Artifact 8: Workflow Specification

**Layer 8 — Distributed Workflows and State Machines** · Built from [Artifact 6: System Architecture](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/system_architecture.md) and [Artifact 7: Data & Interface Specification](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/data_and_interface_specification.md) · *Compiled from [Artifact 4: FR & NFR](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/functional_and_non_functional_requirements.md), [ADRs 08–14](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/adr/README.md), and the approved [Layer 8 Conversation Log](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/conversation%20log/layer_8_conversation_log.md).*

---

## Executive Summary & Deliverable Traceability

Ordinary Python functions, background threads, and HTTP handlers lose in-flight state on crashes, deployments, or proxy timeouts. Layer 8 operationalizes [ADR-10](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/adr/ADR-10-temporal-workflow-engine.md) and [ADR-14](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/adr/ADR-14-canonical-9-state-incident-lifecycle-reconciliation.md) by separating **deterministic workflow orchestration** (Temporal `IncidentInvestigationWorkflow`, zero I/O, zero secrets) from **non-deterministic external Activities** (`worker` and `executor` processes) and **canonical business truth** (PostgreSQL `incidents`, `approvals`, `execution_outcomes`, `incident_timeline`).

```mermaid
flowchart LR
    A6["Artifact 6: System Architecture<br/>(3 Processes, Temporal, Trust Zones)"] --> A8["Artifact 8: Workflow Specification<br/>(Temporal Workflow, State Machine, Retries, Reconciliation)"]
    A7["Artifact 7: Data & Interface Spec<br/>(24 Tables, OCC, Outbox, CloudEvents)"] --> A8
    style A6 fill:#dbeafe,stroke:#1d4ed8,color:#000
    style A7 fill:#fef3c7,stroke:#b45309,color:#000
    style A8 fill:#dcfce7,stroke:#15803d,color:#000
```

| Section | Required Deliverable | Layer 8 Questions Covered |
| :--- | :--- | :--- |
| **[§ 8.1](#81-temporal-workflow-definition)** | Temporal workflow definition | Q8.1, Q8.2, Q8.3, Q8.10, Q8.12, Q8.13, Q8.14, Q8.15 |
| **[§ 8.2](#82-activity-inventory)** | Activity inventory | Q8.10, Q8.15, Q8.16, Q8.24 |
| **[§ 8.3](#83-state-machine-diagram)** | State machine diagram | Q8.25, Q8.26, Q8.30, Q8.31, Q8.35, Q8.36 |
| **[§ 8.4](#84-state-transition-table)** | State transition table | Q8.25–Q8.39 |
| **[§ 8.5](#85-retry-and-timeout-policies)** | Retry and timeout policies | Q8.17, Q8.18, Q8.40–Q8.45 |
| **[§ 8.6](#86-approval-wait-design)** | Approval wait design | Q8.19, Q8.20, Q8.21, Q8.29, Q8.30, Q8.31 |
| **[§ 8.7](#87-cancellation-behavior)** | Cancellation behavior | Q8.22, Q8.36, Q8.37 |
| **[§ 8.8](#88-replay-strategy)** | Replay strategy | Q8.4–Q8.9, Q8.23, Q8.24 |
| **[§ 8.9](#89-reconciliation-strategy)** | Reconciliation strategy | Q8.11, Q8.32–Q8.34, Q8.45, Q8.47, Q8.48 |
| **[§ 8.10](#810-failure-scenarios)** | Failure scenarios (+ Assumptions Register) | Q8.38, Q8.40–Q8.48 |

---

## 8.1 Temporal Workflow Definition

*Covers: Q8.1–Q8.3, Q8.10, Q8.12–Q8.15 · Integrates: ADR-08, ADR-10, Layer 7 § 7.7*

### Runtime & Task Queue Architecture

`api`, `worker`, and `executor` never call one another over HTTP/RPC. `api` commits `incidents` + `outbox_events` to PostgreSQL within `p95 <= 500 ms` (`200 OK`); the **Outbox Dispatcher (`SKIP LOCKED`)** starts `IncidentInvestigationWorkflow` deterministically with `workflow_id = "inc-{incident_id}"`. Two privilege-separated Temporal Task Queues enforce `ADR-08`:

* **`investigation-tasks`**: Long-polled by `worker` containers (holds LLM keys & read-only telemetry tokens; `max_concurrent_workflow_task_executors = 3` globally across active investigation slots).
* **`release-tasks`**: Long-polled exclusively by `executor` (`AI Deployment Executor`, holds exclusive production CI/CD deploy token).

```mermaid
flowchart TB
    API["api (FastAPI)<br/>POST /incidents -> 200 OK <= 500ms"] -->|"1. Same ACID TX"| PG[("PostgreSQL<br/>incidents + outbox_events")]
    PG -->|"2. Outbox Dispatcher<br/>StartWorkflow('inc-{id}')"| TEMP["Temporal Server<br/>Event History + Timers + Signals"]

    TEMP -->|"Queue: investigation-tasks"| WORK["worker (Max 3 Active Slots)<br/>Evidence, Diagnosis, Sandbox, Notify"]
    TEMP -->|"Queue: release-tasks"| EXEC["executor (Exclusive Prod Token)<br/>Verify H_0 -> Canary -> Probe -> Rollback"]

    API -->|"3. Signal: approve / reject / cancel"| TEMP
    WORK -->|"OCC state_version + timeline"| PG
    EXEC -->|"outcomes + verification"| PG
```

### Canonical Workflow Contract (`IncidentInvestigationWorkflow`)

| Property | Specification | Purpose |
| :--- | :--- | :--- |
| **Workflow Type** | `IncidentInvestigationWorkflow` | Single durable orchestrator per unique/reopened incident |
| **Workflow ID** | `"inc-{incident_id}"` (`incidents.temporal_workflow_id`) | Prevents duplicate workflow execution (`WorkflowExecutionAlreadyStarted`) |
| **Workflow Execution Timeout** | `2 hours` hard ceiling (`FR/NFR § 4.20`) + cleanup grace | Forces automated handover (`Inconclusive`) if overall SLA expires |
| **Signals** | `human_approval_decision(ApprovalSignalPayload)`<br/>`cancel_requested(CancelSignalPayload)` | Wakes parked workflow on `POST /approve`, `/reject`, or `/cancel` |
| **Queries** | `get_workflow_progress() -> WorkflowProgressView` | Read-only debugging surface (UI reads PostgreSQL `incidents`, never Temporal) |

### Deterministic Workflow Control-Flow Shape

```python
@workflow.defn
class IncidentInvestigationWorkflow:
    def __init__(self) -> None:
        self._approval_signal: ApprovalSignalPayload | None = None
        self._cancel_signal: CancelSignalPayload | None = None

    @workflow.signal
    def human_approval_decision(self, payload: ApprovalSignalPayload) -> None:
        self._approval_signal = payload

    @workflow.signal
    def cancel_requested(self, payload: CancelSignalPayload) -> None:
        self._cancel_signal = payload

    @workflow.run
    async def run(self, inp: IncidentWorkflowInput) -> WorkflowOutcome:
        deadline_at = workflow.now() + timedelta(hours=2)  # Hard 2h overall SLA
        loops = 0

        try:
            await workflow.execute_activity(
                claim_incident_slot, inp.incident_id,
                task_queue="investigation-tasks", ...
            )

            while loops < 3 and workflow.now() < deadline_at:
                self._approval_signal = None
                diag = await self._run_triage_and_diagnosis(inp, deadline_at)
                if diag.status == "INCONCLUSIVE":
                    return await self._handover_inconclusive(inp.incident_id, diag.reason)

                sandbox = await workflow.execute_activity(
                    run_sandbox_verification, SandboxInput(...),
                    task_queue="investigation-tasks", ...
                )
                if sandbox.status != "PASSED":
                    return await self._handover_inconclusive(inp.incident_id, "SANDBOX_FAILED")

                # Park cleanly with 0 Python RAM/threads until Signal or Timer
                decision = await self._wait_for_human_gate(inp.incident_id, deadline_at)
                if decision.outcome == "EXPIRED":
                    return await self._handover_inconclusive(inp.incident_id, "APPROVAL_EXPIRED")

                if decision.outcome == "REJECTED":
                    loops += 1
                    if loops >= 3:
                        return await self._handover_inconclusive(inp.incident_id, "MAX_REJECTIONS")
                    continue  # Layer 7 Q7.33 loop back to Investigating

                # Approved -> route strictly to privileged executor queue
                deploy = await workflow.execute_activity(
                    execute_canary_release, DeployInput(approval_id=decision.approval_id, ...),
                    task_queue="release-tasks", ...
                )
                if deploy.status == "INVALIDATED_DRIFT":
                    loops += 1
                    continue  # Re-investigate once if within $20 / 500k / 2h caps
                if deploy.status == "ORPHANED_AMBIGUOUS":
                    return await self._handover_inconclusive(inp.incident_id, "AMBIGUOUS_DEPLOY")

                verify = await workflow.execute_activity(
                    verify_canary_recovery, VerifyInput(...),
                    task_queue="investigation-tasks", ...
                )
                if verify.verdict == "DEGRADED":
                    await workflow.execute_activity(
                        execute_rollback, RollbackInput(...),
                        task_queue="release-tasks", ...
                    )
                    return await self._handover_inconclusive(inp.incident_id, "ROLLBACK_AFTER_DEGRADATION")

                return await workflow.execute_activity(
                    close_incident_and_audit, inp.incident_id,
                    task_queue="investigation-tasks", ...
                )

            return await self._handover_inconclusive(inp.incident_id, "INCIDENT_CAP_REACHED")

        except workflow.CancelledError:
            with workflow.asyncio.CancelledError():  # Cleanup inside shielded block
                await workflow.shield(self._handle_cancellation(inp.incident_id))
            raise
```

---

## 8.2 Activity Inventory

*Covers: Q8.10, Q8.15, Q8.16, Q8.24 · All external I/O, PostgreSQL writes, LLM calls, Docker runs, and CI/CD triggers live inside Activities.*

| Activity Name | Task Queue | Process Host | Primary Inputs / Outputs | PostgreSQL Tables & Artifacts | Idempotency & Blast-Radius Tier |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`claim_incident_slot`** | `investigation-tasks` | `worker` | `incident_id` → `SlotClaimed` | `incidents` (`Detected`→`Notified`), `incident_timeline` | `IDEMPOTENT` (OCC `state_version` + `Notified` check) |
| **`enrich_missing_context`** | `investigation-tasks` | `worker` | `incident_id` → `EnrichResult` | `incidents` (`needs_info`), `artifacts`, `incident_timeline` | `IDEMPOTENT` (read-only CI/CD + `state_version` OCC) |
| **`collect_evidence_round`** | `investigation-tasks` | `worker` | `incident_id`, `round (1\|2)` → `EvidenceBatchRef` *(IDs & status only; full data saved in PG/Artifacts)* | `evidence_records`, `artifacts`, `incident_timeline` | `IDEMPOTENT` (keyed by `incident_id` + `round` + `source`) |
| **`generate_and_review_diagnosis`** | `investigation-tasks` | `worker` | `incident_id`, `evidence_ids[]`, `logical_call_id` → `DiagnosisResult` *(reads full evidence from PG/Artifacts)* | `hypotheses`, `diagnoses`, `model_attempts`, `budget_reservations`, `incident_budgets`, `artifacts` | `NON_IDEMPOTENT` (**Low-Weight Non-Prod**; reconciles via `logical_call_id` in `model_attempts` first) |
| **`formulate_patch_diff`** | `investigation-tasks` | `worker` | `diagnosis_id`, `logical_call_id` → `PatchPackage` | `proposed_actions`, `action_operations`, `patches`, `model_attempts`, `artifacts` | `NON_IDEMPOTENT` (**Low-Weight Non-Prod**; checks `logical_call_id` + `attempt_number`) |
| **`run_sandbox_verification`** | `investigation-tasks` | `worker` | `patch_id` → `SandboxResult` | `patches` (`sandbox_status`), `artifacts`, `incident_timeline` | `NON_IDEMPOTENT` (**Low-Weight Non-Prod**; disposable container destroyed & recreated cleanly) |
| **`publish_approval_dossier`** | `investigation-tasks` | `worker` | `incident_id`, `patch_id` → `DossierRef` | `incidents` (`AwaitingDeployApproval`), `outbox_events` (Slack), `artifacts` | `IDEMPOTENT` (OCC + `processed_events` inbox on Slack) |
| **`execute_canary_release`** | `release-tasks` | `executor` | `approval_id`, `operation_id` → `DeployOutcome` | `approvals` (read $H_0$/TTL), `execution_attempts`, `execution_outcomes`, `action_operations` | `IDEMPOTENT` (if CI/CD honors `idempotency_key`) or **`NON_IDEMPOTENT` High-Weight Prod** (strict At-Most-Once on `AMBIGUOUS`) |
| **`probe_external_deployment`** | `release-tasks` | `executor` | `attempt_id`, `idempotency_key` → `ProbeVerdict` | `execution_attempts` (`external_probe_status`), `execution_outcomes` | `IDEMPOTENT` (read-only CI/CD status query) |
| **`verify_canary_recovery`** | `investigation-tasks` | `worker` | `incident_id`, `outcome_id` → `VerificationVerdict` | `verification_records`, `evidence_records`, `incident_timeline` | `IDEMPOTENT` (read-only baseline metric query `15–30m`) |
| **`execute_rollback`** | `release-tasks` | `executor` | `incident_id`, `rollback_ref` → `RollbackOutcome` | `proposed_actions` (`ROLLED_BACK`), `execution_attempts`, `execution_outcomes` | **`NON_IDEMPOTENT` High-Weight Prod** (bounded probes first; escalate human on `AMBIGUOUS`) |
| **`close_or_handover_incident`** | `investigation-tasks` | `worker` | `incident_id`, `terminal_state`, `reason` → `Done` | `incidents` (`Closed`\|`Inconclusive`\|`Cancelled`), `outbox_events`, `incident_timeline` | `IDEMPOTENT` (OCC `state_version` + `outbox_events`) |
| **`dispatch_notification`** | `investigation-tasks` | `worker` | `event_id`, `channel`, `message` → `Sent` | `outbox_events`, `processed_events` | `NON_IDEMPOTENT` (**Low-Weight Non-Prod**; guarded by `processed_events` inbox) |

> [!NOTE]
> **Why `collect_evidence_round` passes `EvidenceBatchRef` (pointers) instead of raw evidence through Temporal (Claim-Check Pattern):** The LLM still receives the **full sanitized evidence** (up to the `100,000` input-token per-call limit). However, passing megabytes of logs, stack traces, and diffs directly as Temporal Activity return values would hit Temporal's payload size limits and bloat Event History during replays. Instead, `collect_evidence_round` writes the full telemetry to PostgreSQL (`evidence_records`) and `ArtifactStorage` (`artifacts`), returns only lightweight `evidence_ids[]` + status pointers to Temporal, and `generate_and_review_diagnosis` loads the full evidence directly from PostgreSQL/`ArtifactStorage` before calling `Model Gateway`.

---

## 8.3 State Machine Diagram

*Covers: Q8.25, Q8.26, Q8.30, Q8.31, Q8.35, Q8.36 · Reconciles: ADR-14 + Layer 7 Q7.33 (`rejection_loops < 3`)*

```mermaid
stateDiagram-v2
    [*] --> Detected: POST /incidents (200 OK <= 500ms, Dedup Pass)

    Detected --> Notified: Worker claims slot (<= 3 active)
    Notified --> Investigating: Start Round 1/2 evidence (or auto-enrich)

    Investigating --> DiagnosisProposed: >=1 Artifact + ADR-11 Rules + 1 Active Diagnosis
    DiagnosisProposed --> SandboxTesting: Formulate patch diff & action operations

    SandboxTesting --> AwaitingDeployApproval: All 4 sandbox steps pass (PASSED)
    SandboxTesting --> Inconclusive: Sandbox fail (3 attempts) or 15m timeout

    AwaitingDeployApproval --> Deployed: Peer Approve + H_live == H_0 + TTL <= 1h
    AwaitingDeployApproval --> Investigating: Reject (Q7.33: loops < 3 & within caps)
    AwaitingDeployApproval --> Inconclusive: 1h TTL expired OR 3rd reject OR H_0 drift past caps

    Deployed --> Verifying: Canary active (CONFIRMED_ALREADY_RAN / SUCCEEDED)
    Deployed --> Inconclusive: ORPHANED_AMBIGUOUS after bounded probes

    Verifying --> Closed: Baseline held 15-30m (PASSED)
    Verifying --> Deployed: DEGRADED -> Trigger compensating ROLLBACK
    note right of Verifying: After DEGRADED rollback completes,<br/>transition to Inconclusive handover

    Investigating --> Inconclusive: 15m diagnosis / $20 / 500k cap / missing info 5m timeout
    DiagnosisProposed --> Inconclusive: Budget/time cap reached

    Detected --> Cancelled: Cancel (pre-prod)
    Notified --> Cancelled: Cancel (pre-prod)
    Investigating --> Cancelled: Cancel (pre-prod)
    DiagnosisProposed --> Cancelled: Cancel (pre-prod)
    SandboxTesting --> Cancelled: Cancel (destroy sandbox)
    AwaitingDeployApproval --> Cancelled: Cancel (pre-prod)
    Deployed --> Cancelled: SOFT (rollback + verify) or HARD (revoke + honest outcome)
    Verifying --> Cancelled: SOFT (rollback + verify) or HARD (revoke + honest outcome)

    Closed --> Recurred: Matching alert within 30m dedup window
    Recurred --> Investigating: Reopen context & resume triage

    Inconclusive --> [*]: Handover dossier committed & slot freed
    Cancelled --> [*]: Audit committed & slot freed
    Closed --> [*]: Concurrency slot freed
```

---

## 8.4 State Transition Table

*Covers: Q8.25–Q8.39 · Enforced by PostgreSQL OCC (`WHERE incident_id = :id AND state = :from_state AND state_version = :expected_version`)*

| From State | Trigger / Event | Guards & Preconditions | DB & Workflow Side Effects | To State |
| :--- | :--- | :--- | :--- | :--- |
| *(None)* | `POST /api/v1/incidents` | 5 mandatory fields valid; no active match in 30m dedup (`uq_incidents_active_dedup`); queue `< 20` | Insert `incidents` (`state='Detected'`, `state_version=1`) + `outbox_events(PENDING)` in 1 TX | `Detected` |
| `Detected` | `claim_incident_slot` | Active investigations `< 3`; incident not `Cancelled` | OCC update `state_version += 1`; append `incident_timeline` | `Notified` |
| `Notified` | `collect_evidence_round` | Optional enrichment resolved (or `needs_info` resolved `< 5m`) | Start Round 1 (`<= 60s`) & Round 2 (`<= 3m`) telemetry; `state_version += 1` | `Investigating` |
| `Investigating` | `generate_and_review_diagnosis` | `>= 1` timestamped `evidence_records`; 1 non-`OTHER_UNKNOWN` diagnosis (`uq_diagnoses_one_active`); `ADR-11` rules (`±30s` + symbols); `>= 60%` conf; `<= 15m` / `\$20` / `500k` | Commit `hypotheses`, `diagnoses (is_active=TRUE)`, `model_attempts`, `incident_timeline` | `DiagnosisProposed` |
| `DiagnosisProposed` | `formulate_patch_diff` | `proposed_actions` + `action_operations` created; `patches` created | Transition to sandbox execution; `state_version += 1` | `SandboxTesting` |
| `SandboxTesting` | `run_sandbox_verification` (`PASSED`) | All 4 deterministic sandbox steps exit `0` (`patches.sandbox_status = 'PASSED'`) | Commit `patches`, `artifacts`, `proposed_actions.status = 'AWAITING_APPROVAL'`, emit Slack dossier | `AwaitingDeployApproval` |
| `AwaitingDeployApproval` | `human_approval_decision` (`APPROVED`) | RBAC `Approver`/`Admin`; `approver != deploy_author`; `patch_sha256` & `state_version` match; `executor` confirms `now() <= expires_at` (`1h`) & `H_live == H_0` | Immutable `approvals(APPROVED)`, `proposed_actions` (`APPROVED`→`EXECUTING`), `execution_attempts` | `Deployed` |
| `AwaitingDeployApproval` | `human_approval_decision` (`REJECTED`) | `incidents.rejection_loops < 3` AND remaining `\$20 / 500k / 2h` caps sufficient (`Layer 7 Q7.33`) | Immutable `approvals(REJECTED)`, `proposed_actions(REJECTED)`, `rejection_loops += 1` | `Investigating` |
| `AwaitingDeployApproval` | `1h` TTL expired OR 3rd rejection OR `H_live != H_0` (past caps) | Timer fired or `rejection_loops == 3` | Immutable `approvals(EXPIRED/INVALIDATED)`, `proposed_actions(FAILED)`, handover dossier, free slot | `Inconclusive` |
| `Deployed` | `execute_canary_release` / `probe_external_deployment` | `execution_outcomes(ACCEPTED_ASYNC\|SUCCEEDED)` or `CONFIRMED_ALREADY_RAN` | `execution_outcomes` committed; start 15–30m observation window | `Verifying` |
| `Deployed` | Bounded probes exhausted (`AMBIGUOUS` / `NON_IDEMPOTENT` prod) | 3 `PROBE_EXTERNAL` attempts remain `AMBIGUOUS` | Mark `execution_attempts` & `action_operations` = `ORPHANED_AMBIGUOUS`, page human | `Inconclusive` |
| `Verifying` | `verify_canary_recovery` (`PASSED`) | 5xx error rate & `p50/p95/p99` latency within `<= 5%` of baseline for `15–30m` | `verification_records(PASSED)`, `proposed_actions(SUCCEEDED)`, free slot | `Closed` |
| `Verifying` | `verify_canary_recovery` (`DEGRADED`) | 5xx or latency `> 5%` degraded | `verification_records(DEGRADED, rollback_triggered=TRUE)` → `execute_rollback` (`ROLLED_BACK`) → handover | `Deployed` *(rollback)* → `Inconclusive` |
| `Investigating` / `SandboxTesting` | Cap/Timeout/Missing Info | `> 15m` triage, `\$20`/`500k`/`50` cap, `> 2h` ceiling, 3 sandbox fails, or 5m `needs_info` timeout | Commit partial findings + handover dossier; release slot | `Inconclusive` |
| `Detected`..`AwaitingDeployApproval` | `POST /cancel` (`SOFT`\|`HARD`) | `Approver` or `Admin` RBAC | Destroy sandbox, release `budget_reservations`, commit `incident_timeline`, free slot | `Cancelled` |
| `Deployed`..`Verifying` | `POST /cancel` (`SOFT`\|`HARD`) | `Approver` (`SOFT`) or `Admin` (`HARD`) | `SOFT`: compensating `ROLLBACK` + verify; `HARD`: revoke tokens, keep `ORPHANED_AMBIGUOUS` honest, page human | `Cancelled` |
| `Closed` | Matching alert within `30m` | Composite key `<org, service, sig, env>` matches closed incident `<= 30m` | Reopen incident record, increment `occurrence_count`, attach raw alert | `Recurred` → `Investigating` |

> [!CAUTION]
> **Forbidden Transitions:** Any stale worker update whose `state_version` does not match PostgreSQL (e.g., `worker-1` trying to write `DiagnosisProposed` after `api` committed `Cancelled` or after `worker-2` took over) updates **`0` rows** and aborts immediately without modifying `incidents` or emitting `outbox_events`.

---

## 8.5 Retry and Timeout Policies

*Covers: Q8.17, Q8.18, Q8.40–Q8.45 · Centralizes retry ownership to eliminate multiplicative retry amplification (`Q8.43–Q8.44`).*

### 1. Centralized Single-Owner Retry Rule (Zero Retry Amplification)

If the API, Temporal Activity, `Model Gateway`, and vendor HTTP SDK each retried `3` times independently, a single failure would multiply into $4 \times 5 \times 4 = 80$ requests, tripping provider `429` limits and exhausting our `50`-call / `$20` incident budget. Ownership is strictly partitioned:

| Layer | Retry Owner For | Configuration | Explicit Ban |
| :--- | :--- | :--- | :--- |
| **Vendor HTTP SDKs (`AnthropicAdapter`, `OpenAIAdapter`)** | **Nothing** | `max_retries = 0` | Forbidden from silent internal retries |
| **`Model Gateway` (`worker`)** | **LLM vendor outages & schema errors** | `3` primary Claude attempts (with error-conditioned schema feedback) + `2` OpenAI GPT-4o failover attempts, tracked in `model_attempts (1..5)` | Bound by `incident_budgets` (`\$20`, `500k` tokens, `50` calls) |
| **Temporal Activity `RetryPolicy`** | **Worker crashes & transient infra drops only** | Exponential backoff (`backoff_coefficient = 2.0` + jitter) | Marks `ProviderExhaustedError`, `BudgetExceededError`, `SecretBlockedError`, `AuthError (401/403)`, `FingerprintMismatchError` as **`non_retryable_error_types`** |

### 2. Activity Timeout & Retry Policy Matrix

| Activity | `ScheduleToStart` | `StartToClose` (1 Attempt) | `ScheduleToClose` (All Retries) | `HeartbeatTimeout` | `RetryPolicy` (`max_attempts` / Backoff) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `claim_incident_slot` | `10 min` *(starvation alert)* | `10s` | `60s` | `None` | `3` attempts (`initial=1s`, `backoff_coefficient=2.0`) |
| `collect_evidence_round` (R1) | `2 min` | `65s` *(60s SLA + buffer)* | `3 min` | `30s` | `2` attempts (`initial=2s`, `backoff_coefficient=2.0`) |
| `collect_evidence_round` (R2) | `2 min` | `3.5 min` *(3m SLA + buffer)* | `6 min` | `30s` | `2` attempts (`initial=2s`, `backoff_coefficient=2.0`) |
| `generate_and_review_diagnosis` | `2 min` | `11 min` *(covers up to 5×2m Gateway calls)* | `15 min` *(triage ceiling)* | `30s` | `2` attempts (crash retry only; `ProviderExhausted` non-retryable) |
| `formulate_patch_diff` | `1 min` | `4 min` | `6 min` | `30s` | `2` attempts (crash retry only) |
| `run_sandbox_verification` | `2 min` | `15 min` *(30m container TTL)* | `20 min` | **`60s`** | `2` attempts (`5s`; crash retry only; test failure returns `FAILED`) |
| `execute_canary_release` | `1 min` | `60s` | `2 min` | `20s` | **`1` attempt** on `NON_IDEMPOTENT` *(reconciled via `probe_external_deployment`)*; `3` on `IDEMPOTENT` |
| `probe_external_deployment` | `30s` | `15s` | `60s` | `None` | **`3` attempts with time gaps (`2s -> 4s -> 8s`)** |
| `verify_canary_recovery` | `1 min` | `32 min` *(15–30m check + buffer)* | `35 min` | **`60s`** | `2` attempts (`10s`; crash retry) |
| `execute_rollback` | `30s` | `60s` | `3 min` | `20s` | Probe-first on timeout; page human immediately if `AMBIGUOUS` |

### 3. Two-Tier Blast-Radius Retry Matrix (`Q8.41`, `Q8.45`)

Even when an operation is classified `NON_IDEMPOTENT` and its outcome is `AMBIGUOUS` after probing, retry risk depends on **production blast radius**:

| Idempotency & Blast-Radius Class | Examples in AI SRE Platform | Behavior After Timeout + Bounded Probes (`AMBIGUOUS`) | Delivery Guarantee |
| :--- | :--- | :--- | :--- |
| **`IDEMPOTENT`** | Telemetry reads, `probe_external_deployment`, PostgreSQL OCC writes, CI/CD deploy with honored `idempotency_key` | Safe to retry with exponential backoff using the same `idempotency_key` (after $H_{\text{live}} == H_0$ & TTL check for deploys) | **At-Least-Once** *(Effectively-Once)* |
| **`NON_IDEMPOTENT` — High Weight (Prod-Mutating)** | Production CI/CD canary deploy (without idempotent API), Alembic prod DB migration, production rollback | **Strict Halt:** Never auto-retry; mark `ORPHANED_AMBIGUOUS` and escalate immediately to human on-call | **At-Most-Once** *(Automatic)* |
| **`NON_IDEMPOTENT` — Low Weight (Non-Prod / Disposable)** | Slack alert notifications, LLM inference calls (within `\$20`/`50`-call caps), spinning up a disposable Docker sandbox container | **Bounded Retry Allowed:** Log ambiguity in `incident_timeline` / `model_attempts`, clean up local container if needed, and perform bounded retry so triage does not stall | **At-Least-Once** *(Risk-Accepted)* |

---

## 8.6 Approval Wait Design

*Covers: Q8.19–Q8.21, Q8.29–Q8.31 · Integrates: ADR-12, Layer 7 Q7.32–Q7.33*

### Zero-Process Parking & Signal/Timer Race

Temporal workflows **never poll** PostgreSQL every 5 minutes and never hold a Python thread while waiting for a human. When `IncidentInvestigationWorkflow` reaches `AwaitingDeployApproval`, it registers a **durable server-side timer** (`30m` reminder + `1h` TTL, bounded by the `2h` overall incident deadline) inside `workflow.wait_condition(...)` and **evicts from Python RAM** (`0` CPU, `0` worker threads consumed).

```mermaid
sequenceDiagram
    participant WF as IncidentInvestigationWorkflow (Evicted from RAM)
    participant T as Temporal Server (DB Timers)
    participant API as api (POST /approve | /reject)
    participant PG as PostgreSQL (approvals + incidents)
    participant EX as executor (release-tasks)

    WF->>T: Wait for Signal(human_approval_decision) OR Timer(30m / 1h)
    Note over WF: 0 Python threads / 0 polling loops used

    alt 30m Elapsed (Still Waiting)
        T-->>WF: 30m TimerFired -> Send reminder notification, keep waiting
    else Peer Approver Clicks Approve (< 1h)
        API->>PG: Check RBAC != deploy_author, patch_sha256, state_version -> Insert APPROVED + H_0 + expires_at
        API->>T: Signal("human_approval_decision", APPROVED, approval_id)
        T-->>WF: Wake workflow -> Schedule execute_canary_release on release-tasks
        EX->>PG: Re-verify APPROVED, now <= expires_at, H_live == H_0 (Fail-Closed!)
        EX->>EX: Trigger 10% Canary
    else Peer Approver Clicks Reject
        API->>PG: Insert REJECTED (category, reason)
        API->>T: Signal("human_approval_decision", REJECTED)
        T-->>WF: If rejection_loops < 3 & within caps -> Loop to Investigating; else Inconclusive
    else 1h TTL Expires Unanswered
        T-->>WF: 1h TimerFired -> Insert EXPIRED in approvals -> Inconclusive handover & free slot
    end
```

### Approval Expiry & Dual Validity Alignment (`Q8.20` Decision)

* **Both Time Expiry (`1h` TTL / `2h` Ceiling) AND State Fingerprint ($H_{\text{live}} == H_0$) are enforced:** Because `FR/NFR § 4.34` reserves one of only **3 active concurrency slots** until closure/handover, removing time expiry would let unanswered approvals deadlock platform capacity indefinitely and authorize stale deploys across shift changes.
* **Expiry vs. Drift Outcomes:**
  * **1h TTL Expiry (`EXPIRED`):** Transitions `incidents.state` → **`Inconclusive`** (`ADR-14`), dispatches the handover dossier to on-call, and frees the concurrency slot.
  * **$H_{\text{live}} \neq H_0$ Drift (`INVALIDATED`):** `executor` aborts fail-closed (`ADR-12`) and loops back to re-investigate against the new commit/environment if within `$20 / 500k / 2h` caps (otherwise escalates as `Inconclusive`).

---

## 8.7 Cancellation Behavior

*Covers: Q8.22, Q8.36, Q8.37 · Integrates: FR/NFR § 4.14, Layer 7 Q7.34*

`POST /api/v1/incidents/{id}/cancel` (`CancelRequest.mode`: `"SOFT"` default for `Approver`/`Admin`, `"HARD"` emergency kill switch for `Admin`) synchronously commits `incidents.state = 'Cancelled'` (`state_version` OCC) in PostgreSQL (`202 Accepted`)—immediately blocking any late `worker` writes—and signals/cancels the Temporal workflow.

| Scenario | Cancel Mode | Behavior & Cleanup Guarantees | External Production State Truth |
| :--- | :--- | :--- | :--- |
| **Pre-Deployment** (`Detected` .. `AwaitingDeployApproval`) | `SOFT` or `HARD` | Immediate transition → `Cancelled`; destroy ephemeral Docker sandbox container; settle/release open `budget_reservations`; append `incident_timeline`; release concurrency slot. | Zero prod impact (`0` external writes started). |
| **Post-Deployment** (`Deployed` / `Verifying`) | **`SOFT`** *(Graceful)* | Finish/abort current forward step at safe checkpoint (`<= 5s`); dispatch compensating **`execute_rollback`** to `rollback_ref`; verify rollback stability; append `incident_timeline`; release slot. | `execution_outcomes` records `ROLLED_BACK` **only after** rollback actually executes and verifies (if rollback fails → page on-call!). |
| **Post-Deployment** (`Deployed` / `Verifying`) | **`HARD`** *(Emergency Kill Switch)* | Immediately revoke/block CI/CD & LLM tokens; terminate running activities and sandboxes without waiting for checkpoints; halt all forward and automated calls. | **Never pretends prod is clean:** preserves `execution_outcomes` honestly (`DISPATCHED` / `ORPHANED_AMBIGUOUS`) and pages on-call for manual prod inspection. |

---

## 8.8 Replay Strategy

*Covers: Q8.4–Q8.9, Q8.23, Q8.24 · Ensures crash survival and zero-downtime code deployments.*

### 1. How Event-Sourced Replay Works (No LLM Re-Invocation)

When a `worker` crashes (`SIGKILL`/OOM) or restarts during deployment, Temporal does **not** discard progress and does **not** re-feed history into Claude/GPT-4o. A standby `worker` fetches Temporal's append-only Event History for `inc-{incident_id}` and re-executes `IncidentInvestigationWorkflow.run()` from line 1:

```mermaid
sequenceDiagram
    participant T as Temporal Server (History)
    participant W2 as Standby worker-2 (SDK)
    participant ACT as External I/O (LLM / Sandbox)

    Note over T: Recorded History: [1] claim_slot, [2] collect_evidence=E1, [3] diagnosis=D1
    W2->>T: Poll WorkflowTask for inc-123
    T-->>W2: Return Event History [1, 2, 3]
    W2->>W2: Replay line 1: claim_slot -> History[1] -> Return cached result (0 I/O)
    W2->>W2: Replay collect_evidence -> History[2] -> Return E1 (0 I/O)
    W2->>W2: Replay diagnosis -> History[3] -> Return D1 (0 LLM cost!)
    W2->>ACT: run_sandbox_verification(D1) -> NOT in history -> Execute live Sandbox!
```

### 2. Strict Workflow Determinism Rules (`Q8.9`)

To prevent **Temporal Non-Determinism Errors** during replay, `IncidentInvestigationWorkflow` code must obey five invariants:
1. **Zero direct I/O:** No SQLAlchemy calls, HTTP requests, Anthropic/OpenAI SDKs, filesystem reads, or Docker commands in workflow files (enforced by CI/sandbox). All I/O lives in Activities.
2. **Deterministic Clock:** Use `workflow.now()` (never `datetime.now()` or `time.time()`).
3. **Deterministic Randomness/IDs:** Use `workflow.uuid4()` / `workflow.random()` (or generate UUIDs inside Activities, such as `logical_call_id` derived from `workflow_id` + `activity_id`).
4. **Deterministic Iteration & No Shared Mutable Globals:** Never branch workflow command order on unordered sets or module-level mutable state.
5. **Safe Live Code Versioning (`Q8.23`):** Never alter the sequence of activities/timers for active workflows without `workflow.patched("<patch-id>")` (or Worker Build-ID Versioning). Because our overall workflow deadline is **`2 hours`** (`FR/NFR § 4.20`), legacy branches drain rapidly and are retired cleanly via `workflow.deprecate_patch("<patch-id>")`. CI runs **`temporalio.testing.Replayer`** against captured production Event Histories before any workflow PR merges.

### 3. Engine History vs. Business Timeline Separation (`Q8.24`)

* **Temporal Event History** (separate PostgreSQL schema, Temporal Web UI): internal engine events (`WorkflowTaskScheduled`, `ActivityTaskCompleted`, `TimerFired`, `MarkerRecorded`) used strictly for replay and operational debugging.
* **PostgreSQL `incident_timeline`** (+ `model_attempts`, `execution_attempts`, `execution_outcomes`, `approvals`): immutable (`BEFORE UPDATE OR DELETE` trigger), RBAC-checked, sanitized business milestones (`sequence_number 1..N`, `actor`, `step_duration_ms`, `step_cost_usd`, `artifact_ids[]`) powering `GET /timeline` and SSE `/timeline/stream`.

---

## 8.9 Reconciliation Strategy

*Covers: Q8.11, Q8.32–Q8.34, Q8.45, Q8.47, Q8.48 · Bridges local PostgreSQL truth, Temporal crashes, and uncertain external writes.*

### 1. API-to-Temporal Intake Reconciliation (`Q8.47`, Layer 7 § 7.7)

* `POST /api/v1/incidents` commits `incidents` + `outbox_events(PENDING, TEMPORAL_START)` in **one ACID PostgreSQL transaction** (`<= 500 ms`).
* The **Outbox Dispatcher (`FOR UPDATE SKIP LOCKED`)** calls `StartWorkflow(workflow_id="inc-{incident_id}")`.
* On Temporal outage or Dispatcher crash: Dispatcher retries with `4s -> 8s -> 16s` backoff (alerting on-call past `15s` SLA); if Temporal returns `WorkflowExecutionAlreadyStarted`, Dispatcher treats it as `DELIVERED` cleanly.

### 2. LLM Call Crash-Window Reconciliation (`Q8.11`)

* Before calling Anthropic/OpenAI, `Model Gateway` acquires a `3-minute` hold in `budget_reservations` keyed by a **deterministic `logical_call_id`** (derived from `workflow_id` + `activity_id`, identical across Temporal retries).
* On Temporal activity retry after a worker crash:
  1. Activity checks `model_attempts` for `(logical_call_id, outcome_status = 'SUCCEEDED')`. If already committed before the crash, **return the stored diagnosis/patch immediately without re-calling the LLM**.
  2. If crashed *before* committing `model_attempts`, the orphaned `3m` `budget_reservations` hold auto-expires (`EXPIRED`, never leaking `$20` budget) and a fresh attempt executes within the `3+2` / `50`-call caps.

### 3. Production Write Timeout Reconciliation: Bounded Probes Before `ORPHANED_AMBIGUOUS` (`Q8.33`, `Q8.34`, `Q8.48`)

```mermaid
flowchart TD
    TO["execute_canary_release<br/>Times Out or Worker Crashes"] --> KEEP["Keep Attempt = DISPATCHED<br/>Log execution_outcomes(TIMED_OUT)"]
    KEEP --> PROBE["Run Bounded PROBE_EXTERNAL Retries<br/>(3 Probes with Time Gaps: 2s -> 4s -> 8s)<br/>Query CI/CD by idempotency_key / ref"]
    PROBE --> VER{"Probe Verdict?"}
    VER -->|"CONFIRMED_ALREADY_RAN"| ADOPT["Log TERMINAL Outcome<br/>Advance to Verifying (15-30m)"]
    VER -->|"CONFIRMED_NOT_RUN"| CHK{"idempotency_mode == IDEMPOTENT<br/>AND H_live == H_0 AND TTL <= 1h?"}
    CHK -->|Yes| RETRY["Issue Attempt #N+1<br/>(Reuse Same idempotency_key)"]
    CHK -->|No| FREEZE
    VER -->|"Still Unresolved After 3 Probes"| ORPH["Mark Attempt & Operation:<br/>ORPHANED_AMBIGUOUS"]
    ORPH --> TIER{"Blast Radius?"}
    TIER -->|"High-Weight Prod Write"| FREEZE["Freeze Auto-Retry (At-Most-Once)<br/>Transition Inconclusive + Page On-Call"]
    TIER -->|"Low-Weight Non-Prod"| LOW["Log Ambiguity + Bounded Retry<br/>(Slack / LLM / Sandbox)"]
```

---

## 8.10 Failure Scenarios

*Covers: Q8.38, Q8.40–Q8.48 · Operational playbook for distributed failures.*

| Failure Scenario | Immediate Impact | Detection Mechanism | Recovery & System Guarantee |
| :--- | :--- | :--- | :--- |
| **1. `worker` `SIGKILL` / OOM Mid-Investigation** | Active Python RAM & ephemeral sandbox handle lost | Temporal `HeartbeatTimeout` (`30–60s`) or `StartToClose` expires | Standby `worker` replays Event History (`0` duplicate LLM calls for finished steps), checks `logical_call_id` in `model_attempts`, resumes at interrupted step. |
| **2. Anthropic `503` / `2m` LLM Timeout** | Diagnosis step stalls | `Model Gateway` `2m` HTTP timeout / error handler | `Model Gateway` runs `3` Claude attempts → fails over to `2` GPT-4o attempts (`model_attempts 1..5`); if all fail, `ProviderExhausted` (non-retryable in Temporal) → `Inconclusive` handover. |
| **3. `executor` Timeout Calling CI/CD Canary** | Unknown whether 10% canary started | CI/CD HTTP timeout / `executor` crash | Logs `TIMED_OUT`, runs **3 bounded `PROBE_EXTERNAL` retries (`2s -> 4s -> 8s`)**; if confirmed running → `Verifying`; if still unresolved → `ORPHANED_AMBIGUOUS` + human page (no blind double-deploy). |
| **4. Split-Brain Worker or `worker` vs. `api /cancel` Race (`Q8.38`)** | Two processes try incompatible transitions on same `incident_id` | PostgreSQL `UPDATE ... WHERE state = :exp AND state_version = :ver` returns `0` rows | Winner commits atomically (`state_version += 1`); stale writer rolls back its transaction and aborts cleanly. |
| **5. `SOFT` / `HARD` Cancel After `Deployed`** | 10% canary already live when engineer cancels | `POST /cancel` commits `Cancelled` (`api`) + signals Temporal | `SOFT`: runs & verifies `ROLLBACK` before `ROLLED_BACK`; `HARD`: immediately revokes tokens, leaves external outcome as `ORPHANED_AMBIGUOUS`, pages human. |
| **6. Total PostgreSQL Outage (`FR/NFR § 4.18`, `Q8.46`)** | Business DB & Temporal persistence (MVP shared PG) unreachable | DB connection errors; `/readyz` returns `503` | **Safety Freeze:** halt intake commits, approvals, budget holds, `executor` deploys, and Temporal advancement. Active workers buffer in-flight read-only telemetry in RAM (`<= 15m`) + send out-of-band Slack/SMTP alerts until DB/replica promotes (`<= 60s`). |
| **7. Temporal Server Outage During Alert Surge (`Q8.47`)** | Cannot call `StartWorkflow` from `api` | Outbox Dispatcher `StartWorkflow` failure | `POST /incidents` stays `200 OK <= 500 ms` by committing `incidents` + `outbox_events(PENDING)` in 1 PostgreSQL TX; Dispatcher drains backlog with `4s -> 8s -> 16s` backoff on Temporal recovery. |
| **8. Code Deploy While Incidents Active (`Q8.23`)** | `worker` boots new workflow code while `v1` histories wait | Replay hits divergent branch | `workflow.patched()` routes pre-deploy histories along `v1` and new runs along `v2`, verified in CI with `temporalio.testing.Replayer`. |

### Layer 8 Provisional Assumptions & Validation Register

| ID | Assumption / Threshold | Owner | Validation Test |
| :--- | :--- | :--- | :--- |
| **A-8.1** | `3` bounded `PROBE_EXTERNAL` attempts (`2s -> 4s -> 8s`, `14s` total window) suffice to resolve transient CI/CD API blips before declaring `ORPHANED_AMBIGUOUS`. | Release Lead | Inject 10s CI/CD status-endpoint lag after simulated deploy timeout; assert `CONFIRMED_ALREADY_RAN` resolves without false `ORPHANED_AMBIGUOUS` escalation. |
| **A-8.2** | `HeartbeatTimeout = 60s` on `run_sandbox_verification` and `verify_canary_recovery` detects worker crashes rapidly without false positives during heavy test runs. | Platform Lead | Run full sandbox suite under CPU contention; `SIGKILL` `worker` mid-run and assert standby takeover within `~60–75s`. |
| **A-8.3** | `temporalio.testing.Replayer` in CI catches 100% of non-deterministic workflow edits across active `2h` histories. | Backend Lead | Introduce an un-patched activity reorder in a test PR against a saved history fixture; assert CI fails with `NondeterminismError`. |
| **A-8.4** | Target CI/CD exposes a deterministic read-only query keyed by `idempotency_key` or `external_execution_ref` (`A-4.12` alignment). | DevOps Lead | Rehearse timeout + `PROBE_EXTERNAL` drill in staging CI/CD; verify accurate `CONFIRMED_ALREADY_RAN` vs. `CONFIRMED_NOT_RUN`. |
