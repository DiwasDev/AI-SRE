# AI SRE Platform — Artifact 7: Data & Interface Specification

**Layer 7 — Data Architecture, APIs & Event Design** · Built from [Artifact 4: FR & NFR](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/functional_and_non_functional_requirements.md), [Artifact 5: Threat Model](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/threat_modeling.md), [Artifact 6: System Architecture](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/system_architecture.md), and [Layer 7 Conversation Log](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/conversation%20log/layer7_conversation_log.md) *(conflicts tracked in [changes/conflicts.md](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/changes/conflicts.md))*.

> [!TIP]
> **How to read this document:** The main body breaks the design into small, readable diagrams, scannable reference tables, and contract summaries. Full copy-paste **PostgreSQL DDL** and **Pydantic v2** code live in the collapsible appendices at the bottom ([Appendix A](#appendix-a-full-postgresql-15-ddl) & [Appendix B](#appendix-b-full-pydantic-v2-contracts)).
> **How to read this document:** The main body breaks the design into small, readable diagrams, scannable reference tables, and contract summaries. Full copy-paste **PostgreSQL DDL** and **Pydantic v2** code live in the collapsible appendices at the bottom ([Appendix A](#appendix-a-full-postgresql-15-ddl) & [Appendix B](#appendix-b-full-pydantic-v2-contracts)), and an interactive `/show-me` visual companion is available in [show-me-layer7.html](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/show-me-layer7.html).

---

## Big Picture: How Data Flows Through the 3 Processes

`api` (FastAPI), `worker` (AI + Sandbox), and `executor` (Production CI/CD) never call each other directly. Everything flows through **PostgreSQL** (business truth) and **Temporal** (workflow orchestration).

```mermaid
flowchart TB
    Client["Monitoring Webhooks & Engineer UI"]
    API["api (FastAPI)<br/>AuthN, RBAC, Pydantic, Idempotency"]
    PG[("PostgreSQL 15+<br/>Source of Truth + Outbox")]
    Temp["Temporal Server<br/>Workflow Engine"]
    Work["worker & executor<br/>AI, Sandbox & CI/CD"]

    Client -->|"1. HTTP JSON + Idempotency-Key"| API
    API -->|"2. Single ACID TX: Domain Row + Outbox"| PG
    PG -->|"3. Outbox Dispatcher (SKIP LOCKED)"| Temp
    Temp -->|"4. Pull Tasks"| Work
    Work -->|"5. OCC Update + Append-Only Audit"| PG
    PG -->|"6. CloudEvents SSE Stream"| Client
```

### Quick Navigation (All 9 Deliverables)

| Deliverable | Section | Core Design in One Line |
| :--- | :--- | :--- |
| **1. Entity Relationship Diagram** | [§ 7.1](#71-entity-relationship-diagram) | All 24 tables organized into 5 readable clusters (`ON DELETE RESTRICT`). |
| **2. PostgreSQL Schema** | [§ 7.2](#72-postgresql-schema-guarantees) & [Appendix A](#appendix-a-full-postgresql-15-ddl) | Partial unique dedup index, `state_version` OCC, append-only triggers. |
| **3. Pydantic Contracts** | [§ 7.3](#73-pydantic-contracts) & [Appendix B](#appendix-b-full-pydantic-v2-contracts) | Strict v2 schemas for intake, discriminated evidence payloads, gates & errors. |
| **4. API Specification** | [§ 7.4](#74-http-api-specification) | Thin REST `/api/v1/` routes, 3-role RBAC, 3-loop reject, `/healthz` vs `/readyz`. |
| **5. Event Schemas** | [§ 7.5](#75-event-schemas-cloudevents-v10) | CloudEvents v1.0 JSON envelope + thin payload + zero `destination` coupling. |
| **6. Event Sequencing Rules** | [§ 7.6](#76-event-sequencing-rules) | Per-incident `sequence_number` (`1, 2, 3...`) + consumer gap backfill. |
| **7. Outbox Design** | [§ 7.7](#77-transactional-outbox-design) | Same-TX `outbox_events` + `SKIP LOCKED` dispatcher + crash recovery. |
| **8. Idempotency Rules** | [§ 7.8](#78-end-to-end-idempotency-rules) | Client `Idempotency-Key`, `409` hash guard, `inc-{id}` workflow, inbox table. |
| **9. SSE Timeline Design** | [§ 7.9](#79-sse-timeline-design) | One-way HTTP `text/event-stream` with `Last-Event-ID` reconnect catch-up. |

### Key Decisions & Overrides Made in Layer 7

| Topic | Earlier Baseline | Layer 7 Final Rule |
| :--- | :--- | :--- |
| **Human Rejection (`Q7.33`)** | ADR-14 closed incident as `Cancelled`. | **Override:** Loops back to evidence → sandbox up to **3 times** within `$20 / 500k / 2h` caps; halts on 3rd reject for human takeover. |
| **AI DB Changes (`Q7.9`)** | Layer 5 bans direct AI SQL connections. | Proposed strictly as **Alembic migration diffs in Git**, human-approved, executed by CI/CD. |
| **Artifact Retention (`Q7.17`)** | 90-day online retention. | Kept online for 90 days (`archive_after`), then **archived to cold storage** (never deleted or overwritten). |
| **Multi-App Readiness (`Q7.2`)** | MVP runs 1 onboarded app (`403` others). | Schema uses `services` + `environment` from day one; `services.is_active` gates MVP to 1 app. |
| **Live Updates (`Q7.52`)** | 5s UI polling in Layer 6. | Upgraded to **SSE** (`/timeline/stream`) with `Last-Event-ID` catch-up (WebSockets rejected). |

---

## 7.1 Entity Relationship Diagram

*Covers: Q7.1–Q7.23 · All 24 relational tables (`ON DELETE RESTRICT` across every foreign key)*

Instead of one cramped 24-table spiderweb, the schema is divided into **5 domain clusters**. Every table in [Appendix A](#appendix-a-full-postgresql-15-ddl) appears in the map and diagrams below.

### Cluster Map (24 Tables Total)

| Cluster | Tables | Count | Purpose |
| :--- | :--- | :---: | :--- |
| **1. Intake & Blobs** | `services`, `incidents`, `artifacts` | 3 | MVP service gate, 30-min deduped incidents, opaque blob pointers |
| **2. Investigation** | `evidence_records`, `hypotheses`, `hypothesis_evidence_links`, `diagnoses`, `diagnosis_evidence_links` | 5 | Typed `JSONB` telemetry, 3+1 hypotheses, versioned root-cause diagnoses |
| **3. Fix & Human Gate** | `proposed_actions`, `action_operations`, `patches`, `patch_evidence_links`, `approvals` | 5 | Atomic remediation steps, canonical diffs, peer `H_0` approvals (`1h` TTL) |
| **4. Deploy & Health** | `execution_attempts`, `execution_outcomes`, `verification_records` | 3 | Lightweight CI/CD retries, 2-phase outcomes, 15–30m post-deploy checks |
| **5A. Budgets & AI Audit** | `incident_budgets`, `org_monthly_budgets`, `budget_reservations`, `model_attempts` | 4 | 3-min LLM cost holds (`$20 / 500k / 50`), org caps, full model attempt logs |
| **5B. Timeline & Reliability** | `incident_timeline`, `outbox_events`, `processed_events`, `idempotency_records` | 4 | Ordered UI/SSE feed, same-TX outbox, consumer inbox, `24h` API replay guard |

```mermaid
flowchart TB
    C1["Cluster 1: Intake & Blobs<br/>services, incidents, artifacts"]
    C2["Cluster 2: Investigation<br/>evidence_records, hypotheses, diagnoses + links"]
    C3["Cluster 3: Fix & Human Gate<br/>proposed_actions, action_operations, patches, approvals"]
    C4["Cluster 4: Deploy & Health<br/>execution_attempts, execution_outcomes, verification_records"]
    C5["Cluster 5: Control Plane & Reliability<br/>budgets, model_attempts, timeline, outbox, inbox, idempotency"]

    C1 --> C2 --> C3 --> C4
    C1 --> C5
```

### Cluster 1 — Intake, Scope & Blob Storage (`Q7.1`, `Q7.2`, `Q7.17`, `Q7.20`)

- `incidents` receives a `UUIDv7` `incident_id` only after passing the 30-minute active dedup check, paired with deterministic `temporal_workflow_id = "inc-{incident_id}"`.
- `artifacts` isolates internal `LOCAL_FS` / `S3` storage paths (`storage_key`) behind an opaque `artifact_id` (`archive_after = 90 days`).

```mermaid
erDiagram
    SERVICES ||--o{ INCIDENTS : "owns and gates"
    INCIDENTS ||--o{ ARTIFACTS : "offloads large blobs"

    SERVICES {
        uuid service_id PK
        uuid org_id UK "Composite UK with slug"
        text slug UK
        text display_name
        boolean is_active "MVP 1-app allow-list gate"
    }
    INCIDENTS {
        uuid incident_id PK "UUIDv7 minted after dedup"
        uuid org_id UK "Active dedup key"
        uuid service_id FK "RESTRICT to services"
        enum environment "production, staging, canary"
        enum state "ADR-14 lifecycle state"
        int state_version "OCC lock version"
        text error_signature UK "Active dedup key"
        smallint rejection_loops "0..3 human reject loops"
        text temporal_workflow_id UK "Deterministic inc-id"
    }
    ARTIFACTS {
        uuid artifact_id PK "Public opaque ID"
        uuid incident_id FK "RESTRICT to incidents"
        enum artifact_type "LOG, TRACE, PATCH, REPORT, PROMPT"
        text storage_key UK "Private path, never exposed"
        char64 sha256 "Integrity checksum"
        timestamptz archive_after "90d to cold archive"
    }
```

### Cluster 2 — Evidence, Hypotheses & Diagnoses (`Q7.3–Q7.6`, `Q7.19`, `Q7.22`, `Q7.26`)

- `evidence_records` stores shared relational index columns alongside a Pydantic-validated `JSONB payload` (`LOG | METRIC | TRACE | CONFIG_DIFF`).
- Up to 3 `CANDIDATE` hypotheses plus 1 `OTHER_UNKNOWN` evaluate evidence (`FOR` / `AGAINST`), promoting into versioned `diagnoses` (`revision 1..N`, max 1 active).

```mermaid
erDiagram
    INCIDENTS ||--|{ EVIDENCE_RECORDS : "collects telemetry"
    ARTIFACTS ||--o{ EVIDENCE_RECORDS : "backs raw dumps"
    INCIDENTS ||--|{ HYPOTHESES : "evaluates 3 plus unknown"
    HYPOTHESES ||--o{ HYPOTHESIS_EVIDENCE_LINKS : "links stance"
    EVIDENCE_RECORDS ||--o{ HYPOTHESIS_EVIDENCE_LINKS : "supports or refutes"
    INCIDENTS ||--o{ DIAGNOSES : "revises 1..N"
    HYPOTHESES ||--o{ DIAGNOSES : "promotes winner"
    DIAGNOSES ||--|{ DIAGNOSIS_EVIDENCE_LINKS : "cites 1 or more"
    EVIDENCE_RECORDS ||--o{ DIAGNOSIS_EVIDENCE_LINKS : "grounds conclusion"

    EVIDENCE_RECORDS {
        uuid evidence_id PK
        uuid incident_id FK
        enum evidence_type "LOG, METRIC, TRACE, CONFIG_DIFF"
        enum reliability_tier "AUTHORITATIVE, DERIVED, CLIENT"
        timestamptz observed_at
        jsonb payload "Pydantic-validated with GIN"
        uuid artifact_id FK "Optional raw offload"
    }
    HYPOTHESES {
        uuid hypothesis_id PK
        uuid incident_id FK
        enum category "CANDIDATE or OTHER_UNKNOWN"
        smallint rank_order UK "1..4 per incident"
        enum status "ACTIVE, FALSIFIED, SELECTED"
    }
    HYPOTHESIS_EVIDENCE_LINKS {
        uuid hypothesis_id PK "FK to hypotheses"
        uuid evidence_id PK "FK to evidence_records"
        enum stance "FOR or AGAINST"
        numeric effective_weight
    }
    DIAGNOSES {
        uuid diagnosis_id PK
        uuid incident_id FK
        uuid selected_hypothesis_id FK
        int revision UK "1..N per incident"
        boolean is_active "Max 1 active per incident"
        enum confirmation_status "CONFIRMED, LIKELY, INCONCLUSIVE"
        jsonb rule_checks "ADR-11 deploy and symbol checks"
    }
    DIAGNOSIS_EVIDENCE_LINKS {
        uuid diagnosis_id PK "FK to diagnoses"
        uuid evidence_id PK "FK to evidence_records"
    }
```

### Cluster 3 — Remediation, Patches & Immutable Approvals (`Q7.7–Q7.10`, `Q7.21–Q7.23`)

- **Diagnosis ≠ Action:** `proposed_actions` decomposes fixes into ordered atomic `action_operations` (`CONFIG_DIFF | CODE_PATCH | ALEMBIC_MIGRATION_DIFF | CANARY_DEPLOY | ROLLBACK`).
- `approvals` is **append-only**: enforces `approver_user_id <> triggering_deploy_author_id`, binds `H_0` (`ADR-12`) with a `1h` TTL, and links revocations via `supersedes_approval_id`.

```mermaid
erDiagram
    INCIDENTS ||--o{ PROPOSED_ACTIONS : "plans fixes"
    DIAGNOSES ||--o{ PROPOSED_ACTIONS : "justifies 0..N"
    PROPOSED_ACTIONS ||--|{ ACTION_OPERATIONS : "decomposes steps"
    PROPOSED_ACTIONS ||--o{ PATCHES : "packages diff"
    DIAGNOSES ||--o{ PATCHES : "traces cause"
    PATCHES ||--o{ PATCH_EVIDENCE_LINKS : "cites telemetry"
    EVIDENCE_RECORDS ||--o{ PATCH_EVIDENCE_LINKS : "justifies patch"
    PATCHES ||--o{ APPROVALS : "binds H_0 and 1h TTL"
    DIAGNOSES ||--o{ APPROVALS : "binds diagnosis"
    PROPOSED_ACTIONS ||--o{ APPROVALS : "authorizes action"
    APPROVALS ||--o| APPROVALS : "supersedes prior"

    PROPOSED_ACTIONS {
        uuid action_id PK
        uuid incident_id FK
        uuid diagnosis_id FK "Nullable for Scope B"
        enum status "PROPOSED to SUCCEEDED"
    }
    ACTION_OPERATIONS {
        uuid operation_id PK
        uuid action_id FK
        smallint sequence_order UK
        enum operation_type "CONFIG, CODE, ALEMBIC, CANARY"
        uuid idempotency_key UK "Shared across retries"
        enum idempotency_mode "IDEMPOTENT or NON_IDEMPOTENT"
    }
    PATCHES {
        uuid patch_id PK
        uuid incident_id FK
        uuid diagnosis_id FK
        uuid action_id FK
        smallint attempt_number "1..3 sandbox loops"
        varchar40 base_commit_sha
        char64 patch_sha256
        enum sandbox_status "PENDING, PASSED, FAILED, TIMEOUT"
        uuid artifact_id FK "Large diff offload"
    }
    PATCH_EVIDENCE_LINKS {
        uuid patch_id PK "FK to patches"
        uuid evidence_id PK "FK to evidence_records"
    }
    APPROVALS {
        uuid approval_id PK "Append-only trigger"
        uuid incident_id FK
        uuid patch_id FK
        uuid approver_user_id "Peer engineer only"
        enum decision "APPROVED, REJECTED, REVOKED, EXPIRED"
        char64 approved_hash_h0 "ADR-12 fingerprint"
        uuid supersedes_approval_id FK "Self-FK for revocations"
        timestamptz expires_at "decided_at plus 1h TTL"
    }
```

### Cluster 4 — Execution Retries, Outcomes & Verification (`Q7.11–Q7.13`)

- Each retry adds one lightweight `execution_attempts` row referencing `action_operations.idempotency_key` (never cloning diffs or evidence).
- `execution_outcomes` (append-only) captures both `DISPATCH_ACK` (`202`) and `TERMINAL` deploy state, plus `deployed_ref` and `rollback_ref` for `verification_records` (15–30m baseline check).

```mermaid
erDiagram
    ACTION_OPERATIONS ||--o{ EXECUTION_ATTEMPTS : "retries with same key"
    APPROVALS ||--o{ EXECUTION_ATTEMPTS : "authorizes H_0"
    EXECUTION_ATTEMPTS ||--o{ EXECUTION_OUTCOMES : "records ACK and TERMINAL"
    ARTIFACTS ||--o{ EXECUTION_OUTCOMES : "backs raw logs"
    EXECUTION_OUTCOMES ||--o{ VERIFICATION_RECORDS : "checks 15-30m health"
    INCIDENTS ||--o{ VERIFICATION_RECORDS : "tracks rollout"
    PROPOSED_ACTIONS ||--o{ VERIFICATION_RECORDS : "links rollback action"

    EXECUTION_ATTEMPTS {
        uuid attempt_id PK
        uuid operation_id FK
        uuid approval_id FK
        smallint attempt_number UK "1..N per operation"
        boolean fingerprint_check_passed "Asserts H_live == H_0"
        enum external_probe_status "NOT_NEEDED, NOT_RUN, RAN, AMBIGUOUS"
        enum status "PENDING, DISPATCHED, SUCCEEDED, FAILED"
    }
    EXECUTION_OUTCOMES {
        uuid outcome_id PK "Append-only trigger"
        uuid attempt_id FK
        enum outcome_phase "DISPATCH_ACK or TERMINAL"
        enum normalized_status "ACCEPTED_ASYNC, SUCCEEDED, FAILED"
        text deployed_ref
        text rollback_ref
        uuid raw_response_artifact_id FK
    }
    VERIFICATION_RECORDS {
        uuid verification_id PK
        uuid incident_id FK
        uuid action_id FK
        uuid outcome_id FK
        enum rollout_stage "CANARY_10_PCT or FULL_100_PCT"
        enum verdict "PASSED, DEGRADED, INCONCLUSIVE"
        boolean rollback_triggered
        uuid rollback_action_id FK "Nullable undo link"
    }
```

### Cluster 5A — Budgets & LLM Audit (`Q7.14–Q7.15`)

- `budget_reservations` places a 3-minute pre-authorization hold *before* every LLM call (`$20 / 500k tokens / 50 calls` per incident + monthly org cap).
- `model_attempts` (append-only) records every primary and fallback attempt (`1..5`), token/USD totals, validation errors, and sanitized prompt/response artifacts.

```mermaid
erDiagram
    INCIDENTS ||--|| INCIDENT_BUDGETS : "caps USD 20 / 500k / 50"
    INCIDENTS ||--o{ BUDGET_RESERVATIONS : "3m pre-auth hold"
    ORG_MONTHLY_BUDGETS ||--o{ BUDGET_RESERVATIONS : "enforces monthly cap"
    INCIDENTS ||--o{ MODEL_ATTEMPTS : "audits LLM calls"
    ARTIFACTS ||--o{ MODEL_ATTEMPTS : "backs prompts and outputs"

    INCIDENT_BUDGETS {
        uuid incident_id PK "FK to incidents"
        numeric hard_cap_usd "Default 20.0000"
        int hard_cap_tokens "Default 500000"
        int hard_cap_calls "Default 50"
        numeric spent_usd
        numeric reserved_usd
    }
    ORG_MONTHLY_BUDGETS {
        uuid org_id PK "Composite PK with period"
        char7 budget_period PK "YYYY-MM billing month"
        numeric hard_cap_usd
        numeric spent_usd
        numeric reserved_usd
    }
    BUDGET_RESERVATIONS {
        uuid reservation_id PK
        uuid incident_id FK
        uuid org_id FK "Composite FK to monthly"
        char7 budget_period FK
        uuid logical_call_id UK
        enum status "RESERVED, SETTLED, RELEASED, EXPIRED"
        timestamptz expires_at "3m pre-auth TTL"
    }
    MODEL_ATTEMPTS {
        uuid attempt_id PK "Append-only trigger"
        uuid incident_id FK
        uuid logical_call_id UK "With attempt_number"
        smallint attempt_number "1..5 retries or fallbacks"
        text provider "anthropic or openai"
        enum outcome_status "SUCCEEDED, SCHEMA_INVALID, TIMEOUT"
        uuid prompt_artifact_id FK
    }
```

### Cluster 5B — Timeline, Outbox & Idempotency Guards (`Q7.16`, `Q7.49`, `Q7.57`, `Q7.60`)

- `incident_timeline` (append-only `seq 1..N`) drives the UI and SSE stream; `outbox_events` guarantees Temporal starts in the same DB transaction.
- `processed_events` (consumer inbox) and `idempotency_records` (`24h` HTTP mutation cache) act as cross-cutting duplicate guards.

```mermaid
erDiagram
    INCIDENTS ||--o{ INCIDENT_TIMELINE : "logs seq 1..N"
    INCIDENTS ||--o{ OUTBOX_EVENTS : "dispatches same-TX"

    INCIDENT_TIMELINE {
        uuid event_id PK "Append-only trigger"
        uuid incident_id FK
        int sequence_number UK "1..N per incident"
        text event_type
        uuid_array artifact_ids
    }
    OUTBOX_EVENTS {
        uuid outbox_id PK
        uuid incident_id FK
        uuid event_id UK
        text destination_kind "TEMPORAL_START or FANOUT_EVENT"
        enum status "PENDING, DELIVERED, DEAD_LETTER"
    }
    PROCESSED_EVENTS {
        text consumer_name PK "Consumer inbox key"
        uuid event_id PK "ON CONFLICT DO NOTHING"
        timestamptz processed_at
    }
    IDEMPOTENCY_RECORDS {
        uuid idempotency_key PK "Client Idempotency-Key"
        text endpoint PK "Composite PK with key"
        char64 request_hash "409 on payload mismatch"
        smallint response_status
        timestamptz expires_at "24h replay TTL"
    }
```

---

## 7.2 PostgreSQL Schema Guarantees

*Covers: Q7.18–Q7.27 · Full runnable SQL in [Appendix A](#appendix-a-full-postgresql-15-ddl)*

### 1. Columns vs. `JSONB` Rule (`Q7.26`)

```mermaid
flowchart LR
    Attr{"Field Question"}
    Col["Normal SQL Column<br/>incident_id, observed_at, sha256"]
    Json["JSONB payload Column<br/>Pydantic-validated + GIN index"]

    Attr -->|"Shared across rows +<br/>FK, WHERE, JOIN, or ORDER BY"| Col
    Attr -->|"Varies by evidence_type<br/>LOG vs METRIC vs TRACE"| Json
```

### 2. Concurrency Without Blocking Workers (`Q7.24`, `Q7.25`)

We **never** hold DB locks during 2-minute LLM calls or sandbox runs. Transitions use **Optimistic Concurrency Control (OCC)** via `state_version`, while short `SELECT ... FOR UPDATE` locks protect only `<10ms` counters (dedup, budget holds, Outbox `SKIP LOCKED`).

```mermaid
sequenceDiagram
    participant W as Worker (reads v=4)
    participant API as API Cancel (reads v=4)
    participant PG as PostgreSQL (incidents)

    API->>PG: UPDATE state='Cancelled', state_version=5 WHERE state_version=4
    PG-->>API: 1 row updated (Success! Now v=5)
    W->>PG: UPDATE state='DiagnosisProposed', state_version=5 WHERE state_version=4
    PG-->>W: 0 rows updated (Stale! Aborts cleanly)
```

### 3. Engine-Enforced Safety Constraints

- **Duplicate Alert Prevention (`Q7.20`):** Partial unique index on active incidents so simultaneous webhooks collide atomically in Postgres, while future closed recurrences still open cleanly:
  ```sql
  CREATE UNIQUE INDEX uq_incidents_active_dedup
      ON incidents (org_id, service_id, error_signature, environment)
      WHERE state NOT IN ('Closed', 'Cancelled', 'Inconclusive');
  ```
- **Tamper-Proof Audit Triggers (`Q7.21`):** `approvals`, `execution_outcomes`, `model_attempts`, and `incident_timeline` block all `UPDATE` and `DELETE` statements via `BEFORE UPDATE OR DELETE` trigger `prevent_append_only_mutation()`.
- **Zero-Data-Loss Migrations (`Q7.27`):** Managed by **Alembic** pre-start scripts using **Expand & Contract** (`Add Nullable` → `Backfill` → `Switch Code` → `Drop Old` later) backed by PITR snapshots.

---

## 7.3 Pydantic Contracts

*Covers: Q7.3, Q7.26, Q7.28, Q7.32–Q7.34, Q7.38, Q7.44 · Full Python code in [Appendix B](#appendix-b-full-pydantic-v2-contracts)*

FastAPI and `Model Gateway` reject malformed HTTP payloads, unvalidated LLM JSON, or invalid evidence shapes at the boundary before domain logic runs:

| Contract | Boundary | Key Rules & Fields |
| :--- | :--- | :--- |
| `IntakePayloadSchema` | `POST /incidents` | 5 mandatory fields (`service_id`, `environment`, `timestamp`, `symptom`, `source_endpoint`); normalizes `prod` → `production` and `stage` → `staging`. |
| `EvidencePayloadUnion` | `evidence_records.payload` | Discriminated union on `kind`: `LOG`, `METRIC`, `TRACE`, or `CONFIG_DIFF` (`LogEvidencePayload`, `MetricEvidencePayload`, `TraceEvidencePayload`, `ConfigDiffEvidencePayload`). |
| `ApproveRequest` | `POST /approve` | `patch_id`, 64-char hex `expected_patch_sha256`, `expected_state_version >= 1`, optional `notes`. |
| `RejectRequest` | `POST /reject` | `patch_id`, `expected_state_version >= 1`, `category` (`UNSAFE_BLAST_RADIUS \| WRONG_ROOT_CAUSE \| BAD_TIMING \| OTHER`), `reason`; triggers ≤ 3 loops. |
| `CancelRequest` | `POST /cancel` | `mode` (`"SOFT"` default or `"HARD"`), `reason`. |
| `StandardErrorResponse` | All `4xx` / `5xx` | `error_code`, `message`, `request_id`, `timestamp`. |
| `CloudEventEnvelope` | Timeline & Outbox | CloudEvents `specversion="1.0"`, `id`, `source`, `type`, `subject`, `time`, `sequence >= 1`, `traceparent?`, `data`. |

---

## 7.4 HTTP API Specification

*Covers: Q7.28–Q7.41 · Implemented inside FastAPI (`api`, ADR-13)*

FastAPI acts strictly as a thin receptionist: validates inputs, checks AuthN/RBAC, commits PostgreSQL transactions, and signals Temporal—never executing LLM inference or Docker sandboxes.

```mermaid
flowchart LR
    Mon["Monitoring Webhooks<br/>Bearer Key + Idempotency-Key"]
    UI["Engineer Dashboard<br/>JWT + RBAC"]
    Ops["Docker / Prometheus<br/>Internal / Unauth"]

    Intake["POST /api/v1/incidents<br/>200 OK <= 500ms"]
    Reads["GET /incidents/{id}<br/>GET /timeline & /timeline/stream<br/>GET /patches/{pid} & /artifacts/{aid}/download"]
    Gates["POST /incidents/{id}/approve<br/>POST /incidents/{id}/reject<br/>POST /incidents/{id}/cancel"]
    Health["GET /healthz (Liveness)<br/>GET /readyz (Readiness)<br/>GET /metrics"]

    Mon --> Intake
    UI -->|"Viewer+"| Reads
    UI -->|"Approver / Admin"| Gates
    Ops --> Health
```

### Endpoint Reference

#### Intake & Read Endpoints

| Method & Path | Role | Statuses | Behavior |
| :--- | :--- | :--- | :--- |
| `POST /api/v1/incidents` | Webhook | `200, 401, 403, 409, 422` | Validates 5 fields; checks `Idempotency-Key` + 30m dedup; writes `incidents` + `outbox_events` in 1 TX (`<= 500ms`). Flags missing optional context as `needs_info`. |
| `GET /api/v1/incidents/{id}` | `Viewer` | `200, 401, 403, 404` | Reads `state`, `state_version`, diagnosis/patch refs, and `incident_budgets` spend from PostgreSQL. |
| `GET /api/v1/incidents/{id}/timeline` | `Viewer` | `200, 401, 403, 404` | Cursor pagination `?after_seq=0&limit=100` (`sequence_number ASC`); sanitized summaries + `artifact_ids[]`. |
| `GET /api/v1/incidents/{id}/timeline/stream` | `Viewer` | `200 (SSE)` | Real-time `text/event-stream` with `Last-Event-ID` catch-up replay ([§ 7.9](#79-sse-timeline-design)). |
| `GET /api/v1/incidents/{id}/patches/{pid}` | `Viewer` | `200, 401, 403, 404` | Returns `unified_diff`, `patch_sha256`, `blast_radius`, `security_flags`, and opaque `artifact_id`. |
| `GET /api/v1/artifacts/{aid}/download` | `Viewer` | `200, 401, 403, 404` | Checks RBAC + `sha256`, streams with `text/plain` + `X-Content-Type-Options: nosniff`. Hides `storage_key`. |

#### Human Gate & Operations Endpoints

| Method & Path | Role | Statuses | Behavior |
| :--- | :--- | :--- | :--- |
| `POST /api/v1/incidents/{id}/approve` | `Approver` | `200, 401, 403, 409, 422` | Session user (`!= deploy_author`), checks `patch_id` + `sha256` + `state_version`, records `H_0` + `1h` TTL, signals Temporal. |
| `POST /api/v1/incidents/{id}/reject` | `Approver` | `200, 401, 403, 409, 422` | Records immutable `REJECTED` (`category`, `reason`, `patch_id`). Loops back to evidence → sandbox if `< 3` loops & within caps; halts on 3rd reject. |
| `POST /api/v1/incidents/{id}/cancel` | `Approver` / `Admin` | `202, 401, 403, 409` | Marks `Cancelled` in PostgreSQL synchronously and signals Temporal (`SOFT` checkpoint/rollback vs `HARD` immediate kill). |
| `GET /healthz` | None | `200` | **Liveness:** zero DB/Temporal checks (`{"status": "alive"}`). |
| `GET /readyz` | None | `200, 503` | **Readiness (`1s`):** verifies PostgreSQL (`SELECT 1` + Alembic) and Temporal before accepting traffic. |
| `GET /metrics` | Internal | `200` | Prometheus text metrics from `api`, `worker`, `executor`. |

### AuthN, RBAC, Errors & Versioning (`Q7.38–Q7.41`)

```mermaid
flowchart TB
    Req["Incoming Request"] --> AuthN{"Valid JWT or<br/>Webhook Key?"}
    AuthN -->|"No"| E401["401 Unauthorized"]
    AuthN -->|"Yes"| AuthZ{"RBAC Role + App Scope +<br/>No Self-Approve?"}
    AuthZ -->|"No"| E403["403 Forbidden + Audit Refusal"]
    AuthZ -->|"Yes"| Run["Route Handler"]
```

- **3 Non-Overlapping Roles:** `Viewer` (reads), `Approver` (reads + approve/reject/cancel, never own triggering deploy), `Administrator` (audit + budget override + global kill switch).
- **Versioning (`Q7.40`):** Breaking changes bump `/api/v1/` → `/api/v2/` sharing domain ports; deprecated endpoints send `Deprecation: true` + `Sunset: <date>` HTTP headers (never altering JSON bodies).

---

## 7.5 Event Schemas (CloudEvents v1.0)

*Covers: Q7.16, Q7.44–Q7.46*

Every event uses **CloudEvents v1.0** JSON with a `sequence` extension—keeping payloads thin (IDs + summaries, zero raw secrets) and **omitting `destination`** so producers stay decoupled from Slack, SSE, or metrics consumers.

```mermaid
flowchart LR
    Prod["Producer (api / worker / executor)<br/>id, source, type, subject, sequence, time"]
    Bus["Outbox / Event Stream<br/>(no destination field)"]
    UI["Dashboard SSE"]
    Slack["Slack Notifier"]
    Met["OTel Metrics"]

    Prod --> Bus
    Bus --> UI
    Bus --> Slack
    Bus --> Met
```

```json
{
  "specversion": "1.0",
  "id": "019372a4-8b10-7000-8000-000000000042",
  "source": "ai-sre/worker/sandbox-verifier",
  "type": "ai_sre.incident.state_changed.v1",
  "subject": "inc-019372a0-1111-7000-8000-000000000001",
  "time": "2026-11-28T15:05:12.340Z",
  "datacontenttype": "application/json",
  "sequence": 6,
  "data": {
    "from_state": "SandboxTesting",
    "to_state": "AwaitingDeployApproval",
    "reason": "All 4 sandbox checks passed",
    "refs": { "patch_id": "019372a3-..." }
  }
}
```

---

## 7.6 Event Sequencing Rules

*Covers: Q7.47–Q7.50, Q7.53*

- **Per-incident ordering (`Q7.47`, `Q7.48`):** `sequence_number` (`1, 2, 3...`) is assigned atomically inside PostgreSQL per `incident_id` (aligned with `state_version`). Different incidents never block each other; global exports sort by `(occurred_at, incident_id, sequence_number)`.
- **Temporal history stays private (`Q7.53`):** UI and consumers read `incident_timeline`, never Temporal's internal `ActivityTaskScheduled` / `TimerFired` protobuf history.
- **Consumer gap detection (`Q7.50`):**

```mermaid
flowchart TB
    Ev["Event Arrives (seq = S)"] --> Cmp{"Compare S vs last_seq"}
    Cmp -->|"S <= last_seq"| Drop["Drop (Stale or Duplicate)"]
    Cmp -->|"S == last_seq + 1"| Apply["Apply & set last_seq = S"]
    Cmp -->|"S > last_seq + 1 (Gap)"| Backfill["Fetch missing (last_seq+1 .. S-1)<br/>from PostgreSQL & apply in order"]
```

---

## 7.7 Transactional Outbox Design

*Covers: Q7.43, Q7.54–Q7.59, Q7.64*

`PostgreSQL` and `Temporal` are separate servers—one SQL `ROLLBACK` cannot un-call a gRPC `StartWorkflow`. Writing `incidents` and `outbox_events` in **one PostgreSQL transaction** prevents both **Ghost Workflows** (Temporal runs on a failed DB write) and **Stranded Incidents** (DB saves while Temporal is down).

```mermaid
sequenceDiagram
    participant Mon as Monitoring Webhook
    participant API as FastAPI (api)
    participant PG as PostgreSQL (1 ACID TX)
    participant Disp as Outbox Dispatcher
    participant Temp as Temporal Server

    Mon->>API: POST /incidents
    API->>PG: BEGIN -> INSERT incident + INSERT outbox (PENDING) -> COMMIT
    API-->>Mon: 200 OK (<= 500ms)

    loop LISTEN/NOTIFY + poll (SKIP LOCKED)
        Disp->>PG: Claim PENDING rows (FOR UPDATE SKIP LOCKED LIMIT 20)
        Disp->>Temp: StartWorkflow(workflow_id=inc-incident_id)
        alt OK or WorkflowExecutionAlreadyStarted (Crash Recovery)
            Disp->>PG: UPDATE status='DELIVERED'
        else Temporal Down
            Disp->>PG: Backoff 4s -> 8s -> 16s (Alert on-call if > 15s SLA)
        end
    end
```

- **Kafka graduation rule (`Q7.64`):** Stay on PostgreSQL Outbox while `< 1,000 events/min` AND `< 5` consumer groups; introduce Kafka only when either threshold is crossed.

---

## 7.8 End-to-End Idempotency Rules

*Covers: Q7.49, Q7.60–Q7.63*

```mermaid
flowchart TB
    C["1. Client to API<br/>Idempotency-Key + SHA-256 Body Check (409)"]
    D["2. Intake Dedup<br/>30m Active Partial Unique Index"]
    T["3. Outbox to Temporal<br/>Deterministic workflow_id = inc-{id}"]
    Con["4. Consumers & CI/CD<br/>processed_events Inbox + PROBE_EXTERNAL Before Retry"]

    C --> D --> T --> Con
```

| Boundary | Rule | What It Prevents |
| :--- | :--- | :--- |
| **Client → API (`Q7.60–Q7.62`)** | Client sends `Idempotency-Key` (`UUID`); `api` saves `(key, endpoint, request_hash)` for `24h` in the same TX. Mismatched payload on same key → **`409 Conflict`**. | Duplicate mutations on network retry & accidental key-collision overwrites. |
| **Intake Dedup (`Q7.20`)** | `uq_incidents_active_dedup` partial unique index over 30-min active window. | Alert storms spawning duplicate investigations. |
| **Outbox → Temporal (`Q7.63`)** | Deterministic `workflow_id = "inc-{incident_id}"`. | Duplicate workflows when Dispatcher crashes after `StartWorkflow`. |
| **Consumers (`Q7.49`)** | `processed_events(consumer_name, event_id)` PK with `ON CONFLICT DO NOTHING`. | Duplicate Slack alerts or metric increments. |
| **CI/CD Retries (`Q7.11`)** | Shared `action_operations.idempotency_key` + `PROBE_EXTERNAL` before retrying (`NON_IDEMPOTENT` escalates to human). | Double canary deployments on in-flight timeouts. |

---

## 7.9 SSE Timeline Design

*Covers: Q7.30, Q7.42, Q7.51–Q7.52*

Because the dashboard only **listens** for updates (and sends mutations over normal `POST`), **Server-Sent Events (`text/event-stream`)** over HTTP `GET /api/v1/incidents/{id}/timeline/stream` gives native browser auto-reconnect and `Last-Event-ID` cursor recovery with zero WebSocket complexity.

```mermaid
sequenceDiagram
    participant UI as Browser (at seq=6)
    participant API as FastAPI SSE (/timeline/stream)
    participant DB as PostgreSQL (incident_timeline)

    Note over UI: Disconnects! Events 7 & 8 happen offline
    UI->>API: Auto-reconnect (Last-Event-ID: 6)
    API->>DB: SELECT * WHERE incident_id=:id AND seq > 6 ORDER BY seq ASC
    DB-->>API: Rows 7, 8
    API-->>UI: Replay id 7 & 8, then live stream + 15s keepalive
```

```text
# Wire Format Example (text/event-stream)
id: 7
event: ai_sre.incident.state_changed.v1
data: {"specversion":"1.0","sequence":7,"data":{"from_state":"AwaitingDeployApproval","to_state":"Deployed"}}

: keepalive
```

---

## 7.10 Provisional Assumptions & Traceability (`Q7.1–Q7.64`)

| ID | Assumption / Threshold | Owner | Validation Test |
| :--- | :--- | :--- | :--- |
| **A-7.1** | PostgreSQL Outbox handles `< 1,000 events/min` & `< 5` consumers. | Platform Lead | Benchmark Outbox poll lag at `500` & `1,000 events/min`. |
| **A-7.2** | `24h` API idempotency TTL & `3m` budget reservation TTL exceed retry windows. | Backend Lead | Kill worker during LLM call; assert hold expires & releases. |
| **A-7.3** | Dispatcher alerts within `15s` SLA (`4s -> 8s -> 16s` backoff). | Backend Lead | Stop Temporal for `25s`; assert `200 OK <= 500ms`, `15s` alert, zero lost runs. |
| **A-7.4** | `90 days` online → cold archive meets compliance & cost targets. | Security Lead | Run S3 archive + `sha256` restore drill. |

---

## Appendix A: Full PostgreSQL 15 DDL

<details>
<summary>Click to expand complete SQL schema (24 tables, enums, partial unique indexes, and append-only triggers)</summary>

```sql
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. Canonical Enums
CREATE TYPE environment_enum AS ENUM ('production', 'staging', 'canary');
CREATE TYPE incident_state_enum AS ENUM (
    'Detected', 'Notified', 'Investigating', 'DiagnosisProposed',
    'SandboxTesting', 'AwaitingDeployApproval', 'Deployed', 'Verifying', 'Closed',
    'Inconclusive', 'Cancelled', 'Recurred'
);
CREATE TYPE artifact_type_enum AS ENUM (
    'RAW_LOG', 'TRACE_TREE', 'PATCH_DIFF', 'SANDBOX_REPORT',
    'LLM_PROMPT', 'LLM_RESPONSE', 'CI_CD_LOG', 'HANDOVER_DOSSIER'
);
CREATE TYPE storage_backend_enum AS ENUM ('LOCAL_FS', 'S3');
CREATE TYPE evidence_type_enum AS ENUM ('LOG', 'METRIC', 'TRACE', 'CONFIG_DIFF');
CREATE TYPE collection_round_enum AS ENUM ('ROUND_1', 'ROUND_2', 'VERIFICATION');
CREATE TYPE collection_status_enum AS ENUM ('COLLECTED', 'NOT_CHECKED', 'TIMEOUT');
CREATE TYPE reliability_tier_enum AS ENUM ('AUTHORITATIVE', 'DERIVED', 'CLIENT_REPORTED');
CREATE TYPE hypothesis_category_enum AS ENUM ('CANDIDATE', 'OTHER_UNKNOWN');
CREATE TYPE confidence_rank_enum AS ENUM ('HIGH', 'MEDIUM', 'LOW');
CREATE TYPE hypothesis_status_enum AS ENUM ('ACTIVE', 'PRUNED_BY_RULE', 'FALSIFIED', 'SELECTED', 'REJECTED');
CREATE TYPE evidence_stance_enum AS ENUM ('FOR', 'AGAINST');
CREATE TYPE confirmation_status_enum AS ENUM ('CONFIRMED_ROOT_CAUSE', 'LIKELY_ROOT_CAUSE', 'INCONCLUSIVE');
CREATE TYPE action_status_enum AS ENUM (
    'PROPOSED', 'SANDBOX_PASSED', 'AWAITING_APPROVAL', 'APPROVED',
    'REJECTED', 'EXECUTING', 'SUCCEEDED', 'FAILED', 'ROLLED_BACK'
);
CREATE TYPE operation_type_enum AS ENUM (
    'CONFIG_DIFF', 'CODE_PATCH', 'ALEMBIC_MIGRATION_DIFF', 'CANARY_DEPLOY', 'ROLLBACK'
);
CREATE TYPE idempotency_mode_enum AS ENUM ('IDEMPOTENT', 'NON_IDEMPOTENT');
CREATE TYPE operation_status_enum AS ENUM (
    'PENDING', 'DISPATCHED', 'SUCCEEDED', 'FAILED', 'ROLLED_BACK', 'ORPHANED_AMBIGUOUS'
);
CREATE TYPE sandbox_status_enum AS ENUM ('PENDING', 'PASSED', 'FAILED', 'TIMEOUT');
CREATE TYPE approval_decision_enum AS ENUM (
    'PENDING', 'APPROVED', 'REJECTED', 'REVOKED', 'EXPIRED', 'INVALIDATED'
);
CREATE TYPE external_probe_enum AS ENUM (
    'NOT_NEEDED', 'CONFIRMED_NOT_RUN', 'CONFIRMED_ALREADY_RAN', 'AMBIGUOUS'
);
CREATE TYPE attempt_status_enum AS ENUM (
    'PENDING', 'DISPATCHED', 'SUCCEEDED', 'FAILED_RETRYABLE', 'FAILED_TERMINAL', 'ORPHANED_AMBIGUOUS'
);
CREATE TYPE outcome_phase_enum AS ENUM ('DISPATCH_ACK', 'TERMINAL');
CREATE TYPE outcome_status_enum AS ENUM (
    'ACCEPTED_ASYNC', 'SUCCEEDED', 'FAILED', 'TIMED_OUT', 'ROLLED_BACK'
);
CREATE TYPE rollout_stage_enum AS ENUM ('CANARY_10_PCT', 'FULL_100_PCT');
CREATE TYPE verification_verdict_enum AS ENUM ('PASSED', 'DEGRADED', 'INCONCLUSIVE_TELEMETRY');
CREATE TYPE model_outcome_enum AS ENUM (
    'SUCCEEDED', 'SCHEMA_INVALID', 'PROVIDER_ERROR', 'TIMEOUT', 'SECRET_BLOCKED'
);
CREATE TYPE reservation_status_enum AS ENUM ('RESERVED', 'SETTLED', 'RELEASED', 'EXPIRED');
CREATE TYPE outbox_status_enum AS ENUM ('PENDING', 'DELIVERED', 'DEAD_LETTER');

-- 2. Intake, Services & Artifacts
CREATE TABLE services (
    service_id      UUID PRIMARY KEY,
    org_id          UUID NOT NULL,
    slug            TEXT NOT NULL,
    display_name    TEXT NOT NULL,
    repo_url        TEXT NOT NULL,
    default_branch  TEXT NOT NULL DEFAULT 'main',
    is_active       BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (org_id, slug)
);

CREATE TABLE incidents (
    incident_id                 UUID PRIMARY KEY,
    org_id                      UUID NOT NULL,
    service_id                  UUID NOT NULL REFERENCES services(service_id) ON DELETE RESTRICT,
    environment                 environment_enum NOT NULL,
    state                       incident_state_enum NOT NULL DEFAULT 'Detected',
    state_version               INTEGER NOT NULL DEFAULT 1 CHECK (state_version >= 1),
    needs_info                  BOOLEAN NOT NULL DEFAULT FALSE,
    external_alert_ref          TEXT,
    error_signature             TEXT NOT NULL,
    symptom_summary             TEXT NOT NULL,
    source_endpoint             TEXT NOT NULL,
    base_commit_sha             VARCHAR(40),
    triggering_deploy_author_id UUID,
    occurrence_count            INTEGER NOT NULL DEFAULT 1 CHECK (occurrence_count >= 1),
    rejection_loops             SMALLINT NOT NULL DEFAULT 0 CHECK (rejection_loops BETWEEN 0 AND 3),
    temporal_workflow_id        TEXT NOT NULL UNIQUE,
    detected_at                 TIMESTAMPTZ NOT NULL,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at                   TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_incidents_active_dedup
    ON incidents (org_id, service_id, error_signature, environment)
    WHERE state NOT IN ('Closed', 'Cancelled', 'Inconclusive');

CREATE UNIQUE INDEX uq_incidents_external_alert
    ON incidents (org_id, external_alert_ref)
    WHERE external_alert_ref IS NOT NULL;

CREATE TABLE artifacts (
    artifact_id         UUID PRIMARY KEY,
    incident_id         UUID NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,
    artifact_type       artifact_type_enum NOT NULL,
    storage_backend     storage_backend_enum NOT NULL,
    storage_key         TEXT NOT NULL UNIQUE,
    content_type        TEXT NOT NULL DEFAULT 'text/plain; charset=utf-8',
    size_bytes          BIGINT NOT NULL CHECK (size_bytes >= 0),
    sha256              CHAR(64) NOT NULL,
    is_sanitized        BOOLEAN NOT NULL DEFAULT TRUE,
    pin_for_postmortem  BOOLEAN NOT NULL DEFAULT FALSE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    archive_after       TIMESTAMPTZ NOT NULL DEFAULT (now() + INTERVAL '90 days'),
    archived_at         TIMESTAMPTZ
);

-- 3. Investigation: Evidence, Hypotheses & Diagnoses
CREATE TABLE evidence_records (
    evidence_id         UUID PRIMARY KEY,
    incident_id         UUID NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,
    evidence_type       evidence_type_enum NOT NULL,
    source_system       TEXT NOT NULL,
    source_locator      TEXT NOT NULL,
    query_window_start  TIMESTAMPTZ NOT NULL,
    query_window_end    TIMESTAMPTZ NOT NULL,
    observed_at         TIMESTAMPTZ NOT NULL,
    collected_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    collection_round    collection_round_enum NOT NULL,
    collection_status   collection_status_enum NOT NULL DEFAULT 'COLLECTED',
    reliability_tier    reliability_tier_enum NOT NULL,
    summary             TEXT NOT NULL,
    payload             JSONB NOT NULL,
    artifact_id         UUID REFERENCES artifacts(artifact_id) ON DELETE RESTRICT,
    content_sha256      CHAR(64) NOT NULL,
    is_sanitized        BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE INDEX idx_evidence_incident_observed ON evidence_records (incident_id, observed_at ASC);
CREATE INDEX idx_evidence_payload_gin ON evidence_records USING GIN (payload);

CREATE TABLE hypotheses (
    hypothesis_id               UUID PRIMARY KEY,
    incident_id                 UUID NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,
    category                    hypothesis_category_enum NOT NULL,
    rank_order                  SMALLINT NOT NULL CHECK (rank_order BETWEEN 1 AND 4),
    candidate_cause             TEXT NOT NULL,
    confidence_rank             confidence_rank_enum NOT NULL,
    status                      hypothesis_status_enum NOT NULL DEFAULT 'ACTIVE',
    next_differentiating_check  TEXT,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (incident_id, rank_order)
);

CREATE TABLE hypothesis_evidence_links (
    hypothesis_id       UUID NOT NULL REFERENCES hypotheses(hypothesis_id) ON DELETE RESTRICT,
    evidence_id         UUID NOT NULL REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
    stance              evidence_stance_enum NOT NULL,
    effective_weight    NUMERIC(5, 3) NOT NULL DEFAULT 1.000,
    rationale           TEXT NOT NULL,
    PRIMARY KEY (hypothesis_id, evidence_id)
);

CREATE TABLE diagnoses (
    diagnosis_id            UUID PRIMARY KEY,
    incident_id             UUID NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,
    selected_hypothesis_id  UUID NOT NULL REFERENCES hypotheses(hypothesis_id) ON DELETE RESTRICT,
    revision                INTEGER NOT NULL CHECK (revision >= 1),
    is_active               BOOLEAN NOT NULL DEFAULT TRUE,
    confirmation_status     confirmation_status_enum NOT NULL,
    confidence_rank         confidence_rank_enum NOT NULL,
    root_cause_summary      TEXT NOT NULL,
    rule_checks             JSONB NOT NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (incident_id, revision)
);

CREATE UNIQUE INDEX uq_diagnoses_one_active
    ON diagnoses (incident_id)
    WHERE is_active = TRUE;

CREATE TABLE diagnosis_evidence_links (
    diagnosis_id    UUID NOT NULL REFERENCES diagnoses(diagnosis_id) ON DELETE RESTRICT,
    evidence_id     UUID NOT NULL REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
    PRIMARY KEY (diagnosis_id, evidence_id)
);

-- 4. Remediation, Patches & Immutable Approvals
CREATE TABLE proposed_actions (
    action_id       UUID PRIMARY KEY,
    incident_id     UUID NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,
    diagnosis_id    UUID REFERENCES diagnoses(diagnosis_id) ON DELETE RESTRICT,
    title           TEXT NOT NULL,
    summary         TEXT NOT NULL,
    status          action_status_enum NOT NULL DEFAULT 'PROPOSED',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE action_operations (
    operation_id        UUID PRIMARY KEY,
    action_id           UUID NOT NULL REFERENCES proposed_actions(action_id) ON DELETE RESTRICT,
    sequence_order      SMALLINT NOT NULL CHECK (sequence_order >= 1),
    operation_type      operation_type_enum NOT NULL,
    target_resource     TEXT NOT NULL,
    change_payload      JSONB NOT NULL,
    rollback_spec       JSONB NOT NULL,
    idempotency_key     UUID NOT NULL UNIQUE,
    idempotency_mode    idempotency_mode_enum NOT NULL,
    status              operation_status_enum NOT NULL DEFAULT 'PENDING',
    UNIQUE (action_id, sequence_order)
);

CREATE TABLE patches (
    patch_id            UUID PRIMARY KEY,
    incident_id         UUID NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,
    diagnosis_id        UUID NOT NULL REFERENCES diagnoses(diagnosis_id) ON DELETE RESTRICT,
    action_id           UUID NOT NULL REFERENCES proposed_actions(action_id) ON DELETE RESTRICT,
    attempt_number      SMALLINT NOT NULL CHECK (attempt_number BETWEEN 1 AND 3),
    base_commit_sha     VARCHAR(40) NOT NULL,
    target_path         TEXT NOT NULL,
    env_hash            CHAR(64) NOT NULL,
    sandbox_branch      TEXT NOT NULL,
    unified_diff        TEXT,
    artifact_id         UUID REFERENCES artifacts(artifact_id) ON DELETE RESTRICT,
    patch_sha256        CHAR(64) NOT NULL,
    blast_radius        JSONB NOT NULL,
    sandbox_status      sandbox_status_enum NOT NULL DEFAULT 'PENDING',
    sandbox_report_id   UUID REFERENCES artifacts(artifact_id) ON DELETE RESTRICT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE patch_evidence_links (
    patch_id    UUID NOT NULL REFERENCES patches(patch_id) ON DELETE RESTRICT,
    evidence_id UUID NOT NULL REFERENCES evidence_records(evidence_id) ON DELETE RESTRICT,
    PRIMARY KEY (patch_id, evidence_id)
);

CREATE TABLE approvals (
    approval_id                 UUID PRIMARY KEY,
    incident_id                 UUID NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,
    action_id                   UUID NOT NULL REFERENCES proposed_actions(action_id) ON DELETE RESTRICT,
    patch_id                    UUID NOT NULL REFERENCES patches(patch_id) ON DELETE RESTRICT,
    diagnosis_id                UUID NOT NULL REFERENCES diagnoses(diagnosis_id) ON DELETE RESTRICT,
    approver_user_id            UUID NOT NULL,
    approver_role               TEXT NOT NULL CHECK (approver_role IN ('Approver', 'Administrator')),
    triggering_deploy_author_id UUID,
    decision                    approval_decision_enum NOT NULL,
    decision_notes              TEXT,
    rejection_category          TEXT,
    approved_hash_h0            CHAR(64) NOT NULL,
    base_commit_sha             VARCHAR(40) NOT NULL,
    target_path                 TEXT NOT NULL,
    env_hash                    CHAR(64) NOT NULL,
    dossier_sha256              CHAR(64) NOT NULL,
    supersedes_approval_id      UUID REFERENCES approvals(approval_id) ON DELETE RESTRICT,
    requested_at                TIMESTAMPTZ NOT NULL,
    decided_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at                  TIMESTAMPTZ NOT NULL,
    CHECK (triggering_deploy_author_id IS NULL OR approver_user_id <> triggering_deploy_author_id)
);
CREATE INDEX idx_approvals_history ON approvals (incident_id, decided_at ASC, approval_id ASC);

-- 5. Execution Retries, External Outcomes & Verification
CREATE TABLE execution_attempts (
    attempt_id                  UUID PRIMARY KEY,
    operation_id                UUID NOT NULL REFERENCES action_operations(operation_id) ON DELETE RESTRICT,
    approval_id                 UUID NOT NULL REFERENCES approvals(approval_id) ON DELETE RESTRICT,
    attempt_number              SMALLINT NOT NULL CHECK (attempt_number >= 1),
    trigger_reason              TEXT NOT NULL,
    fingerprint_check_passed    BOOLEAN NOT NULL,
    external_probe_status       external_probe_enum NOT NULL DEFAULT 'NOT_NEEDED',
    status                      attempt_status_enum NOT NULL,
    error_code                  TEXT,
    started_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at                 TIMESTAMPTZ,
    UNIQUE (operation_id, attempt_number)
);

CREATE TABLE execution_outcomes (
    outcome_id                  UUID PRIMARY KEY,
    attempt_id                  UUID NOT NULL REFERENCES execution_attempts(attempt_id) ON DELETE RESTRICT,
    outcome_phase               outcome_phase_enum NOT NULL,
    normalized_status           outcome_status_enum NOT NULL,
    http_status_code            SMALLINT,
    external_execution_ref      TEXT,
    deployed_ref                TEXT,
    rollback_ref                TEXT,
    sanitized_payload_summary   JSONB NOT NULL DEFAULT '{}'::jsonb,
    raw_response_artifact_id    UUID REFERENCES artifacts(artifact_id) ON DELETE RESTRICT,
    response_sha256             CHAR(64),
    received_at                 TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE verification_records (
    verification_id         UUID PRIMARY KEY,
    incident_id             UUID NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,
    action_id               UUID NOT NULL REFERENCES proposed_actions(action_id) ON DELETE RESTRICT,
    outcome_id              UUID NOT NULL REFERENCES execution_outcomes(outcome_id) ON DELETE RESTRICT,
    rollout_stage           rollout_stage_enum NOT NULL,
    window_start            TIMESTAMPTZ NOT NULL,
    window_end              TIMESTAMPTZ NOT NULL,
    baseline_vs_observed    JSONB NOT NULL,
    verdict                 verification_verdict_enum NOT NULL,
    verdict_reason          TEXT NOT NULL,
    rollback_triggered      BOOLEAN NOT NULL DEFAULT FALSE,
    rollback_action_id      UUID REFERENCES proposed_actions(action_id) ON DELETE RESTRICT,
    verified_at             TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 6. Model Audit & Budget Reservations
CREATE TABLE model_attempts (
    attempt_id              UUID PRIMARY KEY,
    incident_id             UUID NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,
    logical_call_id         UUID NOT NULL,
    attempt_number          SMALLINT NOT NULL CHECK (attempt_number BETWEEN 1 AND 5),
    provider                TEXT NOT NULL CHECK (provider IN ('anthropic', 'openai')),
    model_id                TEXT NOT NULL,
    is_fallback             BOOLEAN NOT NULL DEFAULT FALSE,
    prompt_artifact_id      UUID NOT NULL REFERENCES artifacts(artifact_id) ON DELETE RESTRICT,
    response_artifact_id    UUID REFERENCES artifacts(artifact_id) ON DELETE RESTRICT,
    outcome_status          model_outcome_enum NOT NULL,
    validation_error        TEXT,
    input_tokens            INTEGER NOT NULL CHECK (input_tokens >= 0),
    output_tokens           INTEGER NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    cost_usd                NUMERIC(10, 4) NOT NULL CHECK (cost_usd >= 0),
    duration_ms             INTEGER NOT NULL CHECK (duration_ms >= 0),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (logical_call_id, attempt_number)
);

CREATE TABLE incident_budgets (
    incident_id         UUID PRIMARY KEY REFERENCES incidents(incident_id) ON DELETE RESTRICT,
    hard_cap_usd        NUMERIC(10, 4) NOT NULL DEFAULT 20.0000,
    hard_cap_tokens     INTEGER NOT NULL DEFAULT 500000,
    hard_cap_calls      INTEGER NOT NULL DEFAULT 50,
    spent_usd           NUMERIC(10, 4) NOT NULL DEFAULT 0.0000,
    reserved_usd        NUMERIC(10, 4) NOT NULL DEFAULT 0.0000,
    spent_tokens        INTEGER NOT NULL DEFAULT 0,
    reserved_tokens     INTEGER NOT NULL DEFAULT 0,
    calls_used          INTEGER NOT NULL DEFAULT 0,
    is_frozen           BOOLEAN NOT NULL DEFAULT FALSE,
    override_granted_by UUID,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (spent_usd + reserved_usd <= hard_cap_usd OR override_granted_by IS NOT NULL),
    CHECK (spent_tokens + reserved_tokens <= hard_cap_tokens OR override_granted_by IS NOT NULL),
    CHECK (calls_used <= hard_cap_calls OR override_granted_by IS NOT NULL)
);

CREATE TABLE org_monthly_budgets (
    org_id          UUID NOT NULL,
    budget_period   CHAR(7) NOT NULL,
    hard_cap_usd    NUMERIC(12, 4) NOT NULL,
    spent_usd       NUMERIC(12, 4) NOT NULL DEFAULT 0.0000,
    reserved_usd    NUMERIC(12, 4) NOT NULL DEFAULT 0.0000,
    is_frozen       BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (org_id, budget_period),
    CHECK (spent_usd + reserved_usd <= hard_cap_usd OR is_frozen = FALSE)
);

CREATE TABLE budget_reservations (
    reservation_id          UUID PRIMARY KEY,
    incident_id             UUID NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,
    org_id                  UUID NOT NULL,
    budget_period           CHAR(7) NOT NULL,
    logical_call_id         UUID NOT NULL UNIQUE,
    reserved_input_tokens   INTEGER NOT NULL CHECK (reserved_input_tokens BETWEEN 0 AND 100000),
    reserved_output_tokens  INTEGER NOT NULL CHECK (reserved_output_tokens BETWEEN 0 AND 8000),
    reserved_cost_usd       NUMERIC(10, 4) NOT NULL CHECK (reserved_cost_usd >= 0),
    actual_cost_usd         NUMERIC(10, 4),
    status                  reservation_status_enum NOT NULL DEFAULT 'RESERVED',
    expires_at              TIMESTAMPTZ NOT NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    settled_at              TIMESTAMPTZ,
    FOREIGN KEY (org_id, budget_period) REFERENCES org_monthly_budgets(org_id, budget_period) ON DELETE RESTRICT
);

-- 7. Timeline, Outbox, Inbox & API Idempotency
CREATE TABLE incident_timeline (
    event_id            UUID PRIMARY KEY,
    incident_id         UUID NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,
    sequence_number     INTEGER NOT NULL CHECK (sequence_number >= 1),
    specversion         TEXT NOT NULL DEFAULT '1.0',
    source              TEXT NOT NULL,
    event_type          TEXT NOT NULL,
    actor               TEXT NOT NULL,
    action_summary      TEXT NOT NULL,
    from_state          incident_state_enum,
    to_state            incident_state_enum,
    step_duration_ms    INTEGER,
    step_cost_usd       NUMERIC(10, 4),
    artifact_ids        UUID[] NOT NULL DEFAULT '{}',
    traceparent         TEXT,
    data                JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (incident_id, sequence_number)
);
CREATE INDEX idx_timeline_global_export ON incident_timeline (occurred_at ASC, incident_id, sequence_number ASC);

CREATE TABLE outbox_events (
    outbox_id           UUID PRIMARY KEY,
    incident_id         UUID NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,
    event_id            UUID NOT NULL UNIQUE,
    sequence_number     INTEGER NOT NULL,
    destination_kind    TEXT NOT NULL CHECK (destination_kind IN ('TEMPORAL_START', 'FANOUT_EVENT')),
    event_type          TEXT NOT NULL,
    payload             JSONB NOT NULL,
    status              outbox_status_enum NOT NULL DEFAULT 'PENDING',
    retry_count         SMALLINT NOT NULL DEFAULT 0,
    next_attempt_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_error          TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    delivered_at        TIMESTAMPTZ
);
CREATE INDEX idx_outbox_pending
    ON outbox_events (next_attempt_at ASC, created_at ASC)
    WHERE status = 'PENDING';

CREATE TABLE processed_events (
    consumer_name   TEXT NOT NULL,
    event_id        UUID NOT NULL,
    processed_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (consumer_name, event_id)
);

CREATE TABLE idempotency_records (
    idempotency_key UUID NOT NULL,
    endpoint        TEXT NOT NULL,
    request_hash    CHAR(64) NOT NULL,
    response_status SMALLINT NOT NULL,
    response_json   JSONB NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at      TIMESTAMPTZ NOT NULL DEFAULT (now() + INTERVAL '24 hours'),
    PRIMARY KEY (idempotency_key, endpoint)
);

-- 8. Append-Only Immutability Triggers
CREATE OR REPLACE FUNCTION prevent_append_only_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'Table % is append-only; % is prohibited', TG_TABLE_NAME, TG_OP;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_approvals_immutable
    BEFORE UPDATE OR DELETE ON approvals
    FOR EACH ROW EXECUTE FUNCTION prevent_append_only_mutation();

CREATE TRIGGER trg_execution_outcomes_immutable
    BEFORE UPDATE OR DELETE ON execution_outcomes
    FOR EACH ROW EXECUTE FUNCTION prevent_append_only_mutation();

CREATE TRIGGER trg_model_attempts_immutable
    BEFORE UPDATE OR DELETE ON model_attempts
    FOR EACH ROW EXECUTE FUNCTION prevent_append_only_mutation();

CREATE TRIGGER trg_incident_timeline_immutable
    BEFORE UPDATE OR DELETE ON incident_timeline
    FOR EACH ROW EXECUTE FUNCTION prevent_append_only_mutation();
```

</details>

---

## Appendix B: Full Pydantic v2 Contracts

<details>
<summary>Click to expand Python 3.11+ / Pydantic v2 contract definitions</summary>

```python
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal, Union
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator


class Environment(StrEnum):
    PRODUCTION = "production"
    STAGING = "staging"
    CANARY = "canary"


class IncidentState(StrEnum):
    DETECTED = "Detected"
    NOTIFIED = "Notified"
    INVESTIGATING = "Investigating"
    DIAGNOSIS_PROPOSED = "DiagnosisProposed"
    SANDBOX_TESTING = "SandboxTesting"
    AWAITING_DEPLOY_APPROVAL = "AwaitingDeployApproval"
    DEPLOYED = "Deployed"
    VERIFYING = "Verifying"
    CLOSED = "Closed"
    INCONCLUSIVE = "Inconclusive"
    CANCELLED = "Cancelled"
    RECURRED = "Recurred"


class IntakePayloadSchema(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    service_id: str = Field(min_length=1, max_length=128)
    environment: Environment
    timestamp: datetime
    symptom: str = Field(min_length=1, max_length=500)
    source_endpoint: str = Field(min_length=1, max_length=256)
    external_alert_ref: str | None = Field(default=None, max_length=256)
    error_signature: str | None = Field(default=None, max_length=256)
    base_commit_sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{7,40}$")

    @field_validator("environment", mode="before")
    @classmethod
    def normalize_env_alias(cls, v: Any) -> Any:
        if isinstance(v, str):
            aliases = {"prod": "production", "stage": "staging"}
            return aliases.get(v.strip().lower(), v.strip().lower())
        return v


class IntakeAckResponse(BaseModel):
    incident_id: UUID
    status: Literal["ACCEPTED", "DUPLICATE_RECORDED", "REOPENED_RECURRED"]
    state: IncidentState
    occurrence_count: int
    needs_info: bool


class LogEvidencePayload(BaseModel):
    kind: Literal["LOG"] = "LOG"
    level: str
    service: str
    sanitized_lines: list[str] = Field(max_length=200)
    stack_trace_excerpt: str | None = None


class MetricEvidencePayload(BaseModel):
    kind: Literal["METRIC"] = "METRIC"
    metric_name: str
    value: float
    baseline_value: float | None = None
    unit: str
    aggregation: str
    window_start: datetime
    window_end: datetime
    labels: dict[str, str] = Field(default_factory=dict)


class TraceSpanSummary(BaseModel):
    span_id: str
    parent_span_id: str | None = None
    service: str
    operation: str
    duration_ms: float
    status: str


class TraceEvidencePayload(BaseModel):
    kind: Literal["TRACE"] = "TRACE"
    trace_id: str
    root_service: str
    total_duration_ms: float
    error_span_id: str | None = None
    critical_spans: list[TraceSpanSummary] = Field(max_length=50)


class ConfigDiffEvidencePayload(BaseModel):
    kind: Literal["CONFIG_DIFF"] = "CONFIG_DIFF"
    file_path: str
    commit_sha: str
    changed_keys: list[str]
    sanitized_diff_excerpt: str


EvidencePayloadUnion = Annotated[
    Union[
        LogEvidencePayload,
        MetricEvidencePayload,
        TraceEvidencePayload,
        ConfigDiffEvidencePayload,
    ],
    Field(discriminator="kind"),
]


class ApproveRequest(BaseModel):
    patch_id: UUID
    expected_patch_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_state_version: int = Field(ge=1)
    notes: str | None = Field(default=None, max_length=1000)


class ApproveResponse(BaseModel):
    approval_id: UUID
    incident_id: UUID
    decision: Literal["APPROVED"]
    approved_hash_h0: str
    expires_at: datetime


class RejectRequest(BaseModel):
    patch_id: UUID
    expected_state_version: int = Field(ge=1)
    category: Literal["UNSAFE_BLAST_RADIUS", "WRONG_ROOT_CAUSE", "BAD_TIMING", "OTHER"]
    reason: str = Field(min_length=5, max_length=2000)


class CancelRequest(BaseModel):
    mode: Literal["SOFT", "HARD"] = "SOFT"
    reason: str = Field(min_length=3, max_length=1000)


class StandardErrorResponse(BaseModel):
    error_code: str
    message: str
    request_id: UUID
    timestamp: datetime


class CloudEventEnvelope(BaseModel):
    specversion: Literal["1.0"] = "1.0"
    id: UUID
    source: str
    type: str
    subject: str
    time: datetime
    datacontenttype: Literal["application/json"] = "application/json"
    sequence: int = Field(ge=1)
    traceparent: str | None = None
    data: dict[str, Any]
```

</details>
