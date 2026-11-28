# AI SRE Platform — Artifact 7: Data and Interface Specification

**Layer 7 — Data Architecture, APIs & Event Design** · Built from: [Artifact 4: Functional & Non-Functional Requirements](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/functional_and_non_functional_requirements.md), [Artifact 5: Threat Modeling](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/threat_modeling.md), and [Artifact 6: System Architecture](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/system_architecture.md) · *Concrete relational schema and contracts implemented in [db/schema.sql](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/db/schema.sql), [db/models.py](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/db/models.py), and [db/schemas.py](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/db/schemas.py).*

---

## Executive Narrative: How Layer 7 Fits Together

Layers 4–6 established **what** the platform must do (SLAs, safety caps, 9-state lifecycle, zero AI SQL), **what threatens it** (prompt injection, tampered patches, credential leaks, duplicate deploys), and **how the runtime processes are split** (`api`, `worker`, and `executor` coordinated by PostgreSQL and Temporal).

**Layer 7 designs the durable memory and nervous system between those three processes.** Every design choice here solves one concrete engineering failure mode without introducing premature complexity (such as Kafka or microservice databases):

```mermaid
flowchart LR
    Mon["Monitoring & Humans"] -->|"1. Pydantic Contracts<br/>+ Idempotency-Key"| API["FastAPI (api)"]
    API -->|"2. One ACID TX:<br/>Domain Row + Outbox"| PG[("PostgreSQL 15+<br/>(Source of Business Truth)")]
    PG -->|"3. Outbox Dispatcher<br/>(SKIP LOCKED)"| Temp["Temporal Server<br/>(Workflow Execution)"]
    Temp -->|"4. Task Queues"| Work["worker & executor"]
    Work -->|"5. OCC + Append-Only<br/>Audit Updates"| PG
    PG -->|"6. CloudEvents<br/>SSE Stream"| Mon
```

### Deliberate Cross-Layer Refinements & Overrides Made in Layer 7

| Decision | Earlier Baseline | Layer 7 Final Resolution |
| :--- | :--- | :--- |
| **Human Patch Rejection** | ADR-14 transitioned `AwaitingDeployApproval -> Cancelled` on rejection. | **Overridden:** `POST /reject` logs an immutable rejection and loops back to evidence $\rightarrow$ sandbox while `rejection_loops < 3` and within `$20 / 500k / 2h` caps; on the 3rd rejection, automated retries halt for human takeover. |
| **Database Fixes by AI** | Layer 5 § 3 forbids direct AI SQL connections. | **Mediated via Git:** AI never touches a DB socket; schema changes are proposed strictly as **Alembic migration file diffs** (`ALEMBIC_MIGRATION_DIFF`), verified in sandbox, human-approved at the gate, and executed by CI/CD. |
| **90-Day Artifact Retention** | Layer 4 § 4.15 mandated 90-day online retention without clarifying deletion vs. preservation. | **Archive, Never Overwrite/Delete:** Artifacts remain hot for 90 days (`archive_after`), then move to cold archival storage so forensic inspection and learning remain intact. |
| **Multi-App Readiness vs. 1-App MVP** | Layer 2/5 restrict MVP runtime to 1 onboarded app (`403` others). | `services` + `environment` schema is multi-app ready from day one; MVP runtime simply restricts `services.is_active = true` to the onboarded app. |

---

## 1. The Domain Data Model: Following an Incident From Alert to Closure

*Covers Worksheet § 7.1–7.2 (`Q7.1–Q7.17`, `Q7.18–Q7.23`) · Implemented in [db/schema.sql](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/db/schema.sql) and [db/models.py](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/db/models.py).*

Instead of stuffing an entire investigation into one giant JSON document—or conversely inventing a separate table per log source—the database models **five clean lifecycle clusters** connected by strict Foreign Keys (`ON DELETE RESTRICT` so historical audits can never be orphaned).

```mermaid
erDiagram
    %% ========================================================================
    %% UNIFIED SELF-CONTAINED DATABASE MODEL (24 Tables, PostgreSQL 15+)
    %% Legend: PK=Primary Key | FK=Foreign Key | UK=Unique Key | RESTRICT=No Delete
    %% ========================================================================

    SERVICES {
        uuid service_id PK "Target application ID"
        uuid org_id UK "Composite UK (org_id, slug)"
        text slug UK "URL/API short name"
        text display_name "Human-readable service name"
        text repo_url "Read-only Git repository URL"
        text default_branch "Default base branch (main)"
        boolean is_active "MVP 1-app allow-list gate (403 if false)"
        timestamptz created_at "Registration timestamp"
    }

    INCIDENTS {
        uuid incident_id PK "UUIDv7 minted by api after 30m dedup"
        uuid org_id UK "Partial active UK (org,svc,sig,env)"
        uuid service_id FK "ON DELETE RESTRICT -> services"
        enum environment UK "production | staging | canary"
        enum state "9 canonical + 3 sub-statuses (ADR-14)"
        int state_version "OCC lock version; aligns w/ timeline seq"
        boolean needs_info "True if intake lacked commit/endpoint"
        text external_alert_ref UK "Upstream alert ID (Partial UK non-null)"
        text error_signature UK "Normalized error group key"
        text symptom_summary "Sanitized human symptom headline"
        text source_endpoint "Failing route/handler from intake"
        text base_commit_sha "Git HEAD SHA at incident start"
        uuid triggering_deploy_author_id "Blocks self-approval in approvals"
        int occurrence_count "Incremented on 30m dedup hits"
        int rejection_loops "0..3 human reject loops before escalation"
        text temporal_workflow_id UK "Deterministic: inc-<incident_id>"
        timestamptz detected_at "Upstream monitoring event time"
        timestamptz created_at "DB commit time"
        timestamptz updated_at "Last OCC state mutation time"
        timestamptz closed_at "Nullable closure timestamp"
    }

    ARTIFACTS {
        uuid artifact_id PK "Opaque ID exposed by API (hides path)"
        uuid incident_id FK "ON DELETE RESTRICT -> incidents"
        enum artifact_type "LOG|TRACE|PATCH_DIFF|SANDBOX|PROMPT|DOSSIER"
        text storage_backend "local_volume (dev) | s3 (prod) - internal"
        text storage_key UK "Private UUID blob key (never exposed)"
        text content_type "Default text/plain + nosniff on API"
        bigint size_bytes "Payload byte size >= 0"
        char_64 sha256 "Integrity checksum"
        boolean is_sanitized "True after secret scrubber pass"
        timestamptz created_at "Upload timestamp"
        timestamptz archive_after "90d hot retention -> cold archive"
        timestamptz archived_at "Set on cold archive; NEVER deleted"
    }

    EVIDENCE_RECORDS {
        uuid evidence_id PK "Unique telemetry observation ID"
        uuid incident_id FK "ON DELETE RESTRICT -> incidents"
        enum evidence_type "LOG | METRIC | TRACE | CONFIG_DIFF"
        text source_system "datadog | prometheus | otel | git"
        text source_locator "Exact allow-listed query or commit+path"
        timestamptz query_window_start "Telemetry query start"
        timestamptz query_window_end "Telemetry query end"
        timestamptz observed_at "When failure happened in prod"
        timestamptz collected_at "When worker fetched the record"
        text collection_round "ROUND_1 | ROUND_2 | VERIFICATION"
        enum collection_status "COLLECTED | NOT_CHECKED | TIMEOUT"
        enum reliability_tier "PRIMARY_DIRECT | CORRELATED | INFERRED"
        text summary "Short human/LLM summary"
        jsonb payload "Pydantic-validated Log|Metric|Trace|Diff"
        uuid artifact_id FK "Optional raw dump -> artifacts"
        char_64 content_sha256 "Tamper-detection hash"
        boolean is_sanitized "Secret-scrubbed flag"
    }

    HYPOTHESES {
        uuid hypothesis_id PK "Candidate root cause ID"
        uuid incident_id FK "ON DELETE RESTRICT -> incidents"
        enum category "CANDIDATE (1..3) | OTHER_UNKNOWN (4)"
        smallint rank_order UK "1..4 per incident (UK incident,rank)"
        text candidate_cause "Proposed causal explanation"
        enum confidence_rank "HIGH | MEDIUM | LOW (qualitative)"
        enum status "ACTIVE | PROMOTED | PRUNED | FALSIFIED"
        text next_differentiating_check "Next read query to falsify/confirm"
        timestamptz created_at "Hypothesis creation time"
    }

    HYPOTHESIS_EVIDENCE_LINKS {
        uuid hypothesis_id PK,FK "-> hypotheses (ON DELETE RESTRICT)"
        uuid evidence_id PK,FK "-> evidence_records (ON DELETE RESTRICT)"
        enum stance "FOR | AGAINST"
        numeric effective_weight "Attribution weight default 1.00"
        text rationale "Why evidence supports/refutes"
    }

    DIAGNOSES {
        uuid diagnosis_id PK "Promoted read-only diagnosis ID"
        uuid incident_id FK "ON DELETE RESTRICT -> incidents"
        uuid selected_hypothesis_id FK "-> hypotheses"
        int revision UK "1..N monotonic per incident"
        boolean is_active "Partial UK: max 1 active per incident"
        enum confirmation_status "CONFIRMED | LIKELY | INCONCLUSIVE"
        enum confidence_rank "HIGH | MEDIUM | LOW"
        text root_cause_summary "Read-only analytical conclusion"
        jsonb rule_checks "ADR-11 ±30s deploy align & symbol match"
        timestamptz created_at "Diagnosis synthesis timestamp"
    }

    DIAGNOSIS_EVIDENCE_LINKS {
        uuid diagnosis_id PK,FK "-> diagnoses (requires >=1 timestamped)"
        uuid evidence_id PK,FK "-> evidence_records"
    }

    PROPOSED_ACTIONS {
        uuid action_id PK "Remediation option (separate from diagnosis)"
        uuid incident_id FK "-> incidents"
        uuid diagnosis_id FK "Nullable for Scope B (0 actions)"
        text title "Short human-facing action title"
        text summary "Scope & intent of proposed fix"
        enum status "DRAFT|SANDBOX_PASSED|AWAITING|APPROVED|..."
        timestamptz created_at "Proposal time"
        timestamptz updated_at "Last status update"
    }

    ACTION_OPERATIONS {
        uuid operation_id PK "Atomic step inside a proposed action"
        uuid action_id FK "-> proposed_actions"
        smallint sequence_order UK "1..N step order within action"
        enum operation_type "CONFIG|CODE_PATCH|ALEMBIC_DIFF|CANARY|ROLLBACK"
        text target_resource "Target service/file/deployment"
        jsonb change_payload "Structured atomic operation spec"
        jsonb rollback_spec "Deterministic undo instructions"
        uuid idempotency_key UK "Shared across all retry attempts"
        enum idempotency_mode "IDEMPOTENT | NON_IDEMPOTENT"
        enum status "PENDING|DISPATCHED|SUCCEEDED|ORPHANED|..."
    }

    PATCHES {
        uuid patch_id PK "Generated fix candidate ID"
        uuid incident_id FK "-> incidents"
        uuid diagnosis_id FK "-> diagnoses"
        uuid action_id FK "-> proposed_actions"
        smallint attempt_number "1..3 sandbox/patch loops"
        text base_commit_sha "Git SHA diff was generated against"
        text target_path "Target file path in repo"
        char_64 env_hash "Target environment config hash"
        text sandbox_branch "Ephemeral Docker test branch"
        text unified_diff "Canonical UTF-8 LF diff (nullable if offloaded)"
        uuid artifact_id FK "Large diff offload -> artifacts"
        char_64 patch_sha256 "SHA-256 of canonical diff"
        jsonb blast_radius "Affected endpoints, files & risk flags"
        enum sandbox_status "PENDING | PASSED | FAILED | TIMEOUT"
        uuid sandbox_report_id FK "Test harness output -> artifacts"
        timestamptz created_at "Patch creation time"
    }

    PATCH_EVIDENCE_LINKS {
        uuid patch_id PK,FK "-> patches"
        uuid evidence_id PK,FK "-> evidence_records"
    }

    APPROVALS {
        uuid approval_id PK "APPEND-ONLY trigger forbids UPDATE/DELETE"
        uuid incident_id FK "-> incidents"
        uuid action_id FK "-> proposed_actions"
        uuid patch_id FK "-> patches"
        uuid diagnosis_id FK "-> diagnoses"
        uuid approver_user_id "Peer engineer ID from JWT session"
        text approver_role "Approver | Administrator"
        uuid triggering_deploy_author_id "CHECK: approver != triggering_author"
        enum decision "PENDING|APPROVED|REJECTED|EXPIRED|INVALIDATED"
        text decision_notes "Human rationale"
        text rejection_category "Required on REJECTED (Q7.33)"
        char_64 approved_hash_h0 "SHA256(base_sha+diff+path+env_hash) ADR-12"
        text base_commit_sha "Bound Git commit at approval"
        text target_path "Bound target file at approval"
        char_64 env_hash "Bound env config hash at approval"
        char_64 dossier_sha256 "Hash of reviewed dossier package"
        uuid supersedes_approval_id FK "Self-FK for revocations/re-decisions"
        timestamptz requested_at "When dossier entered human queue"
        timestamptz decided_at "Human click timestamp"
        timestamptz expires_at "decided_at + 1h TTL enforced by executor"
    }

    EXECUTION_ATTEMPTS {
        uuid attempt_id PK "Lightweight child row per network retry"
        uuid operation_id FK "-> action_operations (owns idempotency_key)"
        uuid approval_id FK "-> approvals"
        smallint attempt_number UK "1..N per operation"
        text trigger_reason "INITIAL | RETRY_AFTER_PROBE"
        boolean fingerprint_check_passed "Asserts H_live == H_0 & TTL <= 1h"
        enum external_probe_status "ALREADY_RAN | NOT_EXECUTED | AMBIGUOUS"
        enum status "PENDING|DISPATCHED|SUCCEEDED|ORPHANED_AMBIGUOUS"
        text error_code "Normalized failure code"
        timestamptz started_at "Attempt start time"
        timestamptz finished_at "Attempt end time"
    }

    EXECUTION_OUTCOMES {
        uuid outcome_id PK "APPEND-ONLY external CI/CD outcome"
        uuid attempt_id FK "-> execution_attempts (1..2: ACK+TERMINAL)"
        enum outcome_phase "DISPATCH_ACK | TERMINAL"
        enum normalized_status "ACCEPTED_ASYNC|SUCCEEDED|FAILED|ROLLED_BACK"
        smallint http_status_code "CI/CD HTTP response code"
        text external_execution_ref "Upstream CI/CD pipeline run ID"
        text deployed_ref "New deployed image/commit ref"
        text rollback_ref "Pre-incident artifact ref for undo"
        jsonb sanitized_payload_summary "Secret-scrubbed summary"
        uuid raw_response_artifact_id FK "Full CI/CD logs -> artifacts"
        char_64 response_sha256 "Response payload checksum"
        timestamptz received_at "Outcome receipt time"
    }

    VERIFICATION_RECORDS {
        uuid verification_id PK "Post-deploy health verification ID"
        uuid incident_id FK "-> incidents"
        uuid action_id FK "-> proposed_actions"
        uuid outcome_id FK "-> execution_outcomes"
        enum rollout_stage "CANARY_10_PCT | FULL_100_PCT"
        timestamptz window_start "15-30m verification start"
        timestamptz window_end "15-30m verification end"
        jsonb baseline_vs_observed "5xx, p50/p95/p99 <=5%, DB pool, repro"
        enum verdict "PASSED | DEGRADED | INCONCLUSIVE_TELEMETRY"
        text verdict_reason "Human-readable pass/fail detail"
        boolean rollback_triggered "True if canary degraded"
        uuid rollback_action_id FK "Optional rollback -> proposed_actions"
        timestamptz verified_at "Completion timestamp"
    }

    MODEL_ATTEMPTS {
        uuid attempt_id PK "APPEND-ONLY LLM call audit ID"
        uuid incident_id FK "-> incidents"
        uuid logical_call_id UK "Groups retries (UK logical_call, num)"
        smallint attempt_number UK "1..3 schema/fallback attempts"
        text provider "anthropic | openai"
        text model_id "Exact pinned model version"
        boolean is_fallback "True if secondary provider used"
        uuid prompt_artifact_id FK "Sanitized prompt -> artifacts"
        uuid response_artifact_id FK "Sanitized response -> artifacts"
        enum outcome_status "SUCCEEDED|SCHEMA_INVALID|SECRET_BLOCKED|..."
        text validation_error "Pydantic error fed into retry"
        int input_tokens "Prompt token count"
        int output_tokens "Completion token count"
        numeric cost_usd "Actual settled USD"
        int duration_ms "Latency (120s hard timeout)"
        timestamptz created_at "Invocation timestamp"
    }

    INCIDENT_BUDGETS {
        uuid incident_id PK,FK "1-to-1 -> incidents (SELECT FOR UPDATE)"
        numeric hard_cap_usd "Default $20.0000 ceiling"
        int hard_cap_tokens "Default 500,000 tokens ceiling"
        int hard_cap_calls "Default 50 LLM calls ceiling"
        numeric spent_usd "CHECK: spent + reserved <= hard_cap"
        numeric reserved_usd "Active pre-auth holds"
        int spent_tokens "Settled token total"
        int reserved_tokens "Active reserved tokens"
        int calls_used "Calls count <= hard_cap_calls"
        timestamptz updated_at "Last settlement time"
    }

    ORG_MONTHLY_BUDGETS {
        uuid org_id PK "Composite PK (org_id, budget_period)"
        text budget_period PK "YYYY-MM billing month"
        numeric hard_cap_usd "Monthly org spend ceiling"
        numeric spent_usd "CHECK: spent + reserved <= hard_cap"
        numeric reserved_usd "Active org-wide holds"
        timestamptz updated_at "Last update time"
    }

    BUDGET_RESERVATIONS {
        uuid reservation_id PK "Pre-auth hold before LLM invocation"
        uuid incident_id FK "-> incidents"
        uuid org_id FK "Composite FK -> org_monthly_budgets"
        text budget_period FK "YYYY-MM billing month"
        uuid logical_call_id UK "1-to-1 with logical LLM call"
        int reserved_input_tokens "Estimated input tokens"
        int reserved_output_tokens "Max output tokens"
        numeric reserved_cost_usd "Estimated hold amount"
        numeric actual_cost_usd "Settled exact amount"
        enum status "RESERVED -> SETTLED | RELEASED | EXPIRED"
        timestamptz expires_at "3-minute hold TTL"
        timestamptz created_at "Reservation timestamp"
        timestamptz settled_at "Final settlement timestamp"
    }

    INCIDENT_TIMELINE {
        uuid event_id PK "UUIDv7 CloudEvents 'id' (APPEND-ONLY)"
        uuid incident_id FK "-> incidents"
        int sequence_number UK "1..N per incident (no global lock)"
        text specversion "CloudEvents 1.0"
        text source "ai-sre/api | worker | executor (no dest)"
        text event_type "e.g. ai_sre.incident.state_changed.v1"
        text actor "Actor or service identity"
        text action_summary "Sanitized milestone summary for UI"
        enum from_state "Previous incident_state"
        enum to_state "Next incident_state"
        int step_duration_ms "Step latency"
        numeric step_cost_usd "Step LLM cost"
        uuid_arr artifact_ids "Referenced artifact UUIDs"
        text traceparent "W3C OTel trace context"
        jsonb data "Thin event payload"
        timestamptz occurred_at "Event creation timestamp"
    }

    OUTBOX_EVENTS {
        uuid outbox_id PK "Transactional Outbox queue row"
        uuid incident_id FK "-> incidents"
        uuid event_id UK "Matches CloudEvent ID"
        int sequence_number "Event sequence for ordering"
        text destination_kind "TEMPORAL_START | FANOUT_EVENT"
        text event_type "Dispatch event type"
        jsonb payload "Dispatch/notification envelope"
        enum status "PENDING -> DELIVERED | DEAD_LETTER"
        smallint retry_count "0..N exponential backoff (4s, 8s, 16s)"
        timestamptz next_attempt_at "Partial index WHERE status=PENDING"
        text last_error "Last Temporal/sink failure"
        timestamptz created_at "Committed in same TX as incidents"
        timestamptz delivered_at "Marked after Temporal/sink ACK"
    }

    PROCESSED_EVENTS {
        text consumer_name PK "slack_notifier | metrics | sse_fanout"
        uuid event_id PK "Inbox PK prevents duplicate consumer runs"
        timestamptz processed_at "Idempotent completion time"
    }

    IDEMPOTENCY_RECORDS {
        uuid idempotency_key PK "Client-generated UUID header"
        text endpoint PK "Composite PK (key, endpoint)"
        char_64 request_hash "SHA-256 body check -> 409 on mismatch"
        smallint response_status "Cached HTTP status code"
        jsonb response_json "Cached response body"
        timestamptz created_at "Original request time"
        timestamptz expires_at "24-hour replay TTL"
    }

    %% ========================================================================
    %% RELATIONSHIPS
    %% ========================================================================

    SERVICES ||--o{ INCIDENTS : "1-app MVP gate (is_active)"
    INCIDENTS ||--|| INCIDENT_BUDGETS : "enforces $20/500k cap"
    INCIDENTS ||--o{ BUDGET_RESERVATIONS : "holds pre-auth spend"
    ORG_MONTHLY_BUDGETS ||--o{ BUDGET_RESERVATIONS : "enforces monthly cap"
    INCIDENTS ||--o{ ARTIFACTS : "offloads large blobs (90d archive)"

    INCIDENTS ||--o{ EVIDENCE_RECORDS : "collects sanitized telemetry"
    ARTIFACTS ||--o{ EVIDENCE_RECORDS : "stores raw excerpts"
    INCIDENTS ||--o{ HYPOTHESES : "evaluates 3 candidate + 1 unknown"
    HYPOTHESES ||--o{ HYPOTHESIS_EVIDENCE_LINKS : "links FOR/AGAINST"
    EVIDENCE_RECORDS ||--o{ HYPOTHESIS_EVIDENCE_LINKS : "attributed to"

    INCIDENTS ||--o{ DIAGNOSES : "stores revisions 1..N (1 active)"
    HYPOTHESES ||--o{ DIAGNOSES : "promoted conclusion"
    DIAGNOSES ||--o{ DIAGNOSIS_EVIDENCE_LINKS : "cites >=1 evidence"
    EVIDENCE_RECORDS ||--o{ DIAGNOSIS_EVIDENCE_LINKS : "grounds diagnosis"

    INCIDENTS ||--o{ PROPOSED_ACTIONS : "plans remediation"
    DIAGNOSES ||--o{ PROPOSED_ACTIONS : "justifies (0..N Scope B)"
    PROPOSED_ACTIONS ||--|{ ACTION_OPERATIONS : "decomposes atomic steps"
    PROPOSED_ACTIONS ||--o{ PATCHES : "packages canonical diff"
    DIAGNOSES ||--o{ PATCHES : "traces fix to cause"
    ARTIFACTS ||--o{ PATCHES : "stores diff & sandbox report"
    PATCHES ||--o{ PATCH_EVIDENCE_LINKS : "links supporting telemetry"
    EVIDENCE_RECORDS ||--o{ PATCH_EVIDENCE_LINKS : "justifies patch"

    INCIDENTS ||--o{ APPROVALS : "append-only gate history"
    PROPOSED_ACTIONS ||--o{ APPROVALS : "authorizes plan"
    PATCHES ||--o{ APPROVALS : "locks diff via H_0"
    DIAGNOSES ||--o{ APPROVALS : "binds diagnosis"
    APPROVALS ||--o| APPROVALS : "supersedes_approval_id"

    ACTION_OPERATIONS ||--o{ EXECUTION_ATTEMPTS : "shares idempotency_key"
    APPROVALS ||--o{ EXECUTION_ATTEMPTS : "authorizes retry"
    EXECUTION_ATTEMPTS ||--o{ EXECUTION_OUTCOMES : "records ACK + TERMINAL"
    ARTIFACTS ||--o{ EXECUTION_OUTCOMES : "stores CI/CD raw output"
    EXECUTION_OUTCOMES ||--o{ VERIFICATION_RECORDS : "verifies canary/full"
    PROPOSED_ACTIONS ||--o{ VERIFICATION_RECORDS : "evaluates & links rollback"

    INCIDENTS ||--o{ MODEL_ATTEMPTS : "append-only LLM audit"
    ARTIFACTS ||--o{ MODEL_ATTEMPTS : "stores prompt/response blobs"

    INCIDENTS ||--o{ INCIDENT_TIMELINE : "append-only seq 1..N (SSE source)"
    INCIDENTS ||--o{ OUTBOX_EVENTS : "same-TX Temporal dispatch"
```

### 1.1 Intake & Scope (`services`, `incidents`)

**Why it exists:** External monitoring alerts arrive with noisy, vendor-specific payloads and frequent retries. If we let webhooks invent IDs or insert free-text service names (`"payments-prod"` vs `"payments"`), deduplication and metrics fracture immediately.

- **Single authoritative `incident_id` (`UUIDv7`):** Minted at `api` *only after* checking a 30-minute active composite deduplication key `(org_id, service_id, error_signature, environment)`. Because `UUIDv7` starts with a millisecond timestamp, PostgreSQL B-tree indexes stay chronological without needing a central sequence lock.
- **Deterministic Temporal linkage:** `temporal_workflow_id` is stored directly on `incidents` as `"inc-{incident_id}"` (always 1-to-1).
- **Schema ready for scale, safe for MVP:** `services` holds registered applications while `environment` is a strict enum (`production | staging | canary`). For MVP, `services.is_active` gates intake to the single onboarded app (`403` otherwise); adding 100 more services later requires zero schema migrations.

### 1.2 Investigation & Causal Reasoning (`evidence_records`, `hypotheses`, `diagnoses`)

```mermaid
flowchart LR
    Raw["Logs / Metrics / Traces / Diffs"] -->|"Pre-LLM Scrub"| Env["evidence_records<br/>Common Columns + Typed JSONB"]
    Raw -->|"Large Payload"| Blob[("artifacts<br/>(90d Online -> Archive)")]
    Env -->|"Linked FOR / AGAINST"| Hyp["hypotheses<br/>(Max 3 CANDIDATE + 1 OTHER_UNKNOWN)"]
    Hyp -->|"ADR-11 Rule Checks + Sandbox"| Diag["diagnoses<br/>(Read-Only Cause, Revision 1..N)"]
```

- **Why one polymorphic `evidence_records` table instead of three:** Putting metrics into wide per-metric columns forces `ALTER TABLE` every time a team adds a new Prometheus metric, while splitting logs, traces, and metrics into separate tables breaks uniform provenance queries. Instead, **every** telemetry piece shares one queryable SQL envelope (`evidence_id`, `incident_id`, `evidence_type`, `source_system`, `source_locator`, `observed_at`, `collected_at`, `collection_round`, `collection_status`, `content_sha256`, `is_sanitized`, `artifact_id`) and stores type-specific attributes in a Pydantic-validated `JSONB payload` (`LogPayload | MetricPayload | TracePayload | ConfigDiffPayload`).
- **Provenance survives log expiration:** Storing *where* telemetry came from (`source_locator`), *when it happened in prod* vs *when we fetched it* (`observed_at` vs `collected_at`), and its scrubbed excerpt / `content_sha256` ensures `Diagnosis Reviewer` and postmortem humans can verify claims even after upstream Datadog logs expire.
- **Disciplined uncertainty in `hypotheses`:** Capped at 3 `CANDIDATE` rows plus 1 mandatory `OTHER_UNKNOWN` bucket using qualitative `confidence_rank` (`HIGH | MEDIUM | LOW`), rather than uncalibrated floating-point percentages that give false precision. Evidence attaches via `hypothesis_evidence_links` (`FOR | AGAINST`, `effective_weight`).
- **Diagnosis $\neq$ Action:** `diagnoses` is a strictly analytical, read-only conclusion produced inside `worker` (`CONFIRMED_ROOT_CAUSE | LIKELY_ROOT_CAUSE | INCONCLUSIVE` + `rule_checks` JSONB for ADR-11 `±30s` temporal & symbol verification). Keeping it separate from `proposed_actions` (`diagnosis_id` nullable FK) handles Scope B incidents cleanly: e.g., when a third-party vendor fails, you still get a diagnosis with **zero** remediation actions.

### 1.3 Remediation, Patches & the Single Human Gate (`proposed_actions`, `action_operations`, `patches`, `approvals`)

```mermaid
sequenceDiagram
    actor Peer as Peer Approver (not Deploy Author)
    participant API as FastAPI (api)
    participant DB as PostgreSQL (approvals)
    participant Exec as AI Deployment Executor

    API->>Peer: Show Review Dossier (unified_diff, blast_radius, sandbox report)
    Peer->>API: POST /approve (patch_id, expected_patch_sha256, state_version)
    API->>DB: Compute H_0 = SHA256(base_sha + diff + path + env_hash)
    API->>DB: INSERT append-only approvals (APPROVED, expires_at = +1h)
    Exec->>DB: Fetch approval & verify H_live == H_0 && now <= expires_at
    Note over Exec: Any 1-byte tamper or git drift -> INVALIDATED!
```

- **Decomposed operations:** `proposed_actions` breaks remediation into ordered atomic steps in `action_operations` (`CONFIG_DIFF | CODE_PATCH | ALEMBIC_MIGRATION_DIFF | CANARY_DEPLOY | ROLLBACK`), each carrying its own `rollback_spec`, `idempotency_key`, and `idempotency_mode` (`IDEMPOTENT | NON_IDEMPOTENT`). Database schema fixes appear strictly as Git Alembic migration diffs reviewed by humans—never direct SQL.
- **Canonical patches:** `patches` records the `base_commit_sha`, `target_path`, `env_hash`, sandbox branch, attempt (`1..3`), UTF-8 LF `unified_diff` (offloaded to `artifacts` if oversized), `patch_sha256`, and `blast_radius`.
- **Tamper-evident approvals:** `approvals` enforces separation of duties at the database level (`CHECK (approver_user_id <> triggering_deploy_author_id)`), stores `approved_hash_h0` (ADR-12), `dossier_sha256`, `expires_at` (`decided_at + 1h`), and `rejection_category` (when rejected per Q7.33). Revoking or re-deciding inserts a new row pointing to `supersedes_approval_id`.

### 1.4 Execution Retries, External Outcomes & Post-Deploy Verification

- **Lightweight retry rows (`execution_attempts`):** Retrying after a network timeout does **not** clone evidence, diagnoses, or patches three times. Each try inserts one lightweight child row referencing the shared `action_operations.idempotency_key` and `approval_id`, tracking `fingerprint_check_passed` ($H_{\text{live}} == H_0$), `external_probe_status` (`ALREADY_RAN | NOT_EXECUTED | AMBIGUOUS`), and `trigger_reason`. `NON_IDEMPOTENT` steps never auto-retry blindly.
- **Two-phase CI/CD capture (`execution_outcomes`):** Separate from read-only `evidence_records`, `execution_outcomes` records normalized statuses (`ACCEPTED_ASYNC | SUCCEEDED | FAILED | TIMED_OUT | ROLLED_BACK`) across both `DISPATCH_ACK` (`202 Accepted`) and `TERMINAL` completion, preserving `deployed_ref`, `rollback_ref`, scrubbed payload summary, and `response_sha256`.
- **Sustained health proof (`verification_records`):** Stores both the pre-incident **Baseline** and 15–30 min **Observed** snapshot (`baseline_vs_observed` JSONB across 5xx rate, p50/p95/p99 latency $\le 5\%$, DB pool saturation, and original trigger repro) for `CANARY_10_PCT` and `FULL_100_PCT`. Telemetry outages yield `INCONCLUSIVE_TELEMETRY` (*silence $\neq$ healthy*), and degradations record `rollback_action_id`.

### 1.5 Financial Holds, LLM Audit & Large Blobs

- **Pre-authorization holds (`incident_budgets`, `org_monthly_budgets`, `budget_reservations`):** Static ceilings (`$20`, `500k` tokens, `50` calls) live in config defaults/columns, while live spend uses short `SELECT ... FOR UPDATE` locks to reserve estimated cost (`RESERVED` with 3-minute TTL) *before* calling an LLM and settles exact cost (`SETTLED` / `RELEASED` / `EXPIRED`) afterward—blocking concurrent workers from ever breaching `$20`.
- **Full AI audit (`model_attempts`):** Every LLM call attempt (`1..3`, primary vs. fallback) logs `model_id`, `validation_error` (for schema-repair retries), exact token/USD metrics, `duration_ms` (`120s` timeout), and sanitized prompt/response `artifact_id` pointers.
- **Central blob governance (`artifacts`):** Keeps gigabytes of raw logs, span trees, and 100k-token prompts out of relational rows. API consumers only see `artifact_id`; `storage_key` stays internal; `archive_after` transitions objects from hot storage to cold archive after 90 days—never overwritten or deleted.

---

## 2. Database Engineering Guarantees

*Covers Worksheet § 7.2 (`Q7.18–Q7.27`).*

### 2.1 Concurrency Without Stalling Workers (`state_version` OCC vs. Row Locks)

Two containers (`worker` and `api`, e.g., when an operator hits `/cancel` mid-investigation) can try to transition the same incident at the exact same second.

```mermaid
flowchart LR
    Read["Worker reads incident:<br/>state=Investigating, version=4"] --> Work["LLM / Sandbox work<br/>(NO DB lock held!)"]
    Work --> Write["UPDATE incidents SET state=..., version=5<br/>WHERE incident_id=:id AND state_version=4"]
    Write --> Check{"Row count == 1?"}
    Check -- Yes --> Commit["Commit + Timeline seq=5"]
    Check -- "No (API cancelled to v5!)" --> Abort["409 Conflict / Abort Stale Write"]
```

- **Optimistic Concurrency Control (OCC)** on `incidents.state_version`: We **never** hold PostgreSQL row locks (`SELECT ... FOR UPDATE`) while waiting 60 seconds on an LLM or Docker sandbox, because that exhausts DB connection pools. Instead, lifecycle transitions check `WHERE state_version = :expected` and atomically increment `state_version` (which also stays 1-to-1 with `incident_timeline.sequence_number`).
- **Short `SELECT ... FOR UPDATE` locks** are used *strictly* for sub-10ms atomic counters: 30-min deduplication checks, `budget_reservations`, and Outbox row claiming (`FOR UPDATE SKIP LOCKED`).

### 2.2 Partial Unique Indexes & Trigger-Enforced Immutability

- **Zero duplicate active alerts:** Partial unique index `uq_incidents_active_dedup` on `(org_id, service_id, error_signature, environment) WHERE state NOT IN ('Closed', 'Cancelled', 'Inconclusive')` guarantees at the database engine level that two simultaneous webhooks cannot mint two active incidents for the same outage.
- **Tamper-proof audit ledgers:** `approvals`, `execution_outcomes`, `model_attempts`, and `incident_timeline` are locked down with `BEFORE UPDATE OR DELETE` PostgreSQL triggers (`prevent_append_only_mutation()`) plus revoked `UPDATE`/`DELETE` grants. Even a buggy worker cannot rewrite history.
- **Zero-data-loss migrations:** Managed via versioned **Alembic** scripts run pre-start in CI/Compose, using the **Expand & Contract** pattern (add nullable column $\rightarrow$ backfill $\rightarrow$ deploy new code $\rightarrow$ drop legacy column in a subsequent release) backed by PITR snapshots.

---

## 3. HTTP API Specification: Thin Receptionist & Strict Boundaries

*Covers Worksheet § 7.3–7.4 (`Q7.28–Q7.41`) · Pydantic schemas in [db/schemas.py](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/db/schemas.py).*

Per **ADR-13**, FastAPI inside the `api` process acts strictly as an unprivileged receptionist: it validates schemas, checks AuthN/AuthZ, commits PostgreSQL transactions, and signals Temporal—never executing LLM calls or Docker sandboxes.

```mermaid
flowchart TB
    Mon["Monitoring Systems"] -->|"Webhook Bearer Key"| Intake["POST /api/v1/incidents (200 OK <= 500ms)"]
    UI["Dashboard & Engineers<br/>(JWT Session + RBAC)"] -->|"GET (Viewer+)"| Reads["GET /incidents/{id}<br/>GET /incidents/{id}/timeline<br/>GET /incidents/{id}/timeline/stream (SSE)<br/>GET /patches/{pid} · /artifacts/{aid}/download"]
    UI -->|"POST (Approver, non-author)"| Gates["POST /incidents/{id}/approve<br/>POST /incidents/{id}/reject<br/>POST /incidents/{id}/cancel"]
    Infra["Docker Compose / Prometheus"] -->|"Unauthenticated / Internal"| Ops["GET /healthz (Liveness)<br/>GET /readyz (Readiness)<br/>GET /metrics (Prometheus)"]
```

### 3.1 Endpoint Reference

| Method & Path | Caller / Min Role | Purpose & Key Contract Behavior |
| :--- | :--- | :--- |
| `POST /api/v1/incidents` | Webhook Key | Validates 5 mandatory fields (`IntakePayloadSchema`); enforces `Idempotency-Key` + 30m composite dedup; commits `incidents` + `outbox_events` atomically; returns `200 OK` (`p95 <= 500ms`). Flags missing optional context as `needs_info`. |
| `GET /api/v1/incidents/{id}` | `Viewer` | Reads current `state`, `state_version`, active diagnosis/patch refs, and `incident_budgets` spend directly from PostgreSQL. |
| `GET /api/v1/incidents/{id}/timeline` | `Viewer` | Cursor pagination `?after_seq=0&limit=100` from `incident_timeline` (`sequence_number ASC`), returning sanitized summaries + `artifact_ids[]`. |
| `GET /api/v1/incidents/{id}/timeline/stream` | `Viewer` | **SSE (`text/event-stream`)** real-time stream supporting `Last-Event-ID` catch-up replay. |
| `GET /api/v1/incidents/{id}/patches/{pid}` | `Viewer` | Returns unified diff metadata, `patch_sha256`, `blast_radius`, `security_flags`, and opaque `artifact_id`. |
| `GET /api/v1/artifacts/{aid}/download` | `Viewer` | RBAC-checked stream (`text/plain` + `X-Content-Type-Options: nosniff`) hiding internal `storage_key` (`local_volume` / `s3`). |
| `POST /api/v1/incidents/{id}/approve` | `Approver` (Peer) | Verifies `approver != triggering_deploy_author_id`, checks `patch_id` + `expected_patch_sha256` + `state_version` (`409` on drift), records $H_0$ + 1h TTL, signals Temporal `HumanApprovalSignal`. |
| `POST /api/v1/incidents/{id}/reject` | `Approver` | Records immutable `REJECTED` row (`category`, `reason`, `patch_id`). Increments `rejection_loops`: loops back to evidence $\rightarrow$ sandbox if `< 3` and within `$20 / 500k / 2h`; halts for human takeover on 3rd rejection. |
| `POST /api/v1/incidents/{id}/cancel` | `Approver` / `Admin` | `mode: SOFT` (safe checkpoint stop + canary rollback) or `HARD` (immediate kill switch + token revocation). Updates state synchronously (`202 Accepted`) and signals Temporal. |
| `GET /healthz` | Orchestrator (No Auth) | **Liveness only:** returns `200 OK {"status": "alive"}` with zero DB/Temporal checks so transient DB blips never trigger false container restarts. |
| `GET /readyz` | LB / Deploy (No Auth) | **Readiness (`1s` timeout):** checks PostgreSQL (`SELECT 1` + `alembic_version`) and Temporal connectivity; returns `200 OK` or `503 Service Unavailable`. |
| `GET /metrics` | Prometheus (Internal) | Exports OTel metrics in Prometheus text format across `api`, `worker`, `executor` (never reads `/incidents/{id}/evidence`). |

### 3.2 Authentication, RBAC, Error Envelope & Versioning

- **AuthN & RBAC (`Depends()`):** Human endpoints authenticate via email/password session JWTs (`POST /auth/login`); monitoring webhooks use scoped API tokens. Every route attaches fail-closed FastAPI dependencies enforcing Layer 5's three non-overlapping roles (`Viewer`, `Approver`, `Administrator`) and the active-service boundary.
- **Consistent Errors (`401` vs `403`):** Unauthenticated/expired requests return `401 Unauthorized`; valid users lacking role permission, attempting self-approval, or hitting an out-of-scope service return `403 Forbidden` and write a refusal audit entry. All error responses share `StandardErrorResponse` (`error_code`, `message`, `request_id`, `timestamp`) with zero leaked stack traces.
- **Versioning Without Breaking Callers:** Major breaking changes increment URL prefix `/api/v1/` $\rightarrow$ `/api/v2/` backed by the same domain ports; additive optional fields stay in `v1`. Deprecation notices travel in standard HTTP headers (`Deprecation: true`, `Sunset: <RFC 7231 date>`) rather than polluting JSON response bodies.

---

## 4. Event Architecture & Real-Time SSE Timeline

*Covers Worksheet § 7.5–7.6, § 7.9 (`Q7.16`, `Q7.42–Q7.53`).*

### 4.1 Why `incident_timeline` Exists Separately From Temporal History

Temporal's internal history stores low-level engine mechanics (`ActivityTaskScheduled`, `WorkflowTaskStarted`, `TimerFired`). Exposing it directly leaks internal function names/stack traces, ties the UI to Temporal's protobuf schemas, and lacks business semantics like RBAC approvals or cost attribution.

Therefore, **PostgreSQL `incident_timeline` owns the clean, human-readable business timeline**, and **CloudEvents v1.0** standardizes every event emitted out of the platform:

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
  "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
  "data": { "from_state": "SandboxTesting", "to_state": "AwaitingDeployApproval" }
}
```

- **No `destination` field:** Producers (`api`, `worker`, `executor`) declare only *who emitted it* (`source`) and *what happened* (`type`). Consumers subscribe independently without coupling producers to Slack or the UI.
- **Per-incident sequencing beats timestamps and global locks:** Generating a fresh `UUIDv7` `event_id` distinguishes identical payloads emitted in the same millisecond, while a monotonic per-incident `sequence_number` (`1, 2, 3...` assigned inside PostgreSQL alongside `incidents.state_version`) eliminates container clock-skew flips and cross-incident lock contention. Global compliance exports simply sort by `(occurred_at, incident_id, sequence_number)`.

### 4.2 Consumer Resilience & SSE Reconnect Replay

```mermaid
sequenceDiagram
    participant UI as Dashboard Browser (at seq=6)
    participant API as FastAPI SSE (/timeline/stream)
    participant DB as PostgreSQL (incident_timeline)

    Note over UI: Network drop! Events 7 & 8 happen while offline
    UI->>API: Auto-reconnect with header Last-Event-ID: 6
    API->>DB: SELECT * WHERE incident_id=:id AND seq > 6 ORDER BY seq ASC
    DB-->>API: Rows 7, 8
    API-->>UI: Replay id:7, id:8 -> Continue live text/event-stream
```

- **Server-Sent Events (SSE) over WebSockets:** Because the dashboard *only reads* timeline updates in real time while sending commands (`approve`, `reject`, `cancel`) over standard REST `POST`, one-way HTTP SSE provides built-in browser auto-reconnect and native `Last-Event-ID` cursor headers with zero WebSocket state-management overhead.
- **Consumer Inbox & Gap Recovery:** Background consumers (Slack notifier, metrics) insert `(consumer_name, event_id)` into `processed_events` (`ON CONFLICT DO NOTHING`) to guarantee idempotent handling. Consumers tracking `last_processed_seq` ignore stale events (`seq <= last_seq`) and automatically fetch missing `last_seq+1 .. seq-1` rows from PostgreSQL whenever a sequence gap appears.

---

## 5. Solving the Distributed Transaction Problem

*Covers Worksheet § 7.7–7.8 (`Q7.54–Q7.64`).*

### 5.1 Why Two Servers Cannot Share One Transaction

`PostgreSQL` (database server) and `Temporal` (workflow server) run in separate processes over the network. A PostgreSQL `ROLLBACK` cannot un-call a gRPC `StartWorkflow` request:
- Calling **Temporal first, then Postgres** risks **Ghost Workflows**: if Postgres fails to commit `incidents`, Temporal runs a worker that crashes with `ForeignKeyViolation` trying to store evidence against a `404` incident.
- Calling **Postgres first, then Temporal** risks **Stranded Incidents**: if `api` crashes or Temporal is down for 20 seconds right after `COMMIT`, the alert sits in `Detected` forever.

### 5.2 The Transactional Outbox & Dispatcher Recovery

```mermaid
sequenceDiagram
    participant Mon as Monitoring / Client
    participant API as FastAPI (api)
    participant PG as PostgreSQL (One ACID TX)
    participant Disp as Outbox Dispatcher
    participant Temp as Temporal Server

    Mon->>API: POST /incidents (Idempotency-Key: K)
    API->>PG: BEGIN:<br/>1. Check idempotency_records & dedup<br/>2. INSERT incidents<br/>3. INSERT outbox_events (PENDING)<br/>4. INSERT idempotency_records<br/>COMMIT
    API-->>Mon: 200 OK (<= 500ms, never blocks on Temporal!)

    loop Every poll / LISTEN-NOTIFY wake
        Disp->>PG: SELECT ... WHERE status='PENDING'<br/>AND next_attempt_at <= now()<br/>FOR UPDATE SKIP LOCKED LIMIT 20
        Disp->>Temp: StartWorkflow(workflow_id="inc-{incident_id}")
        alt Temporal OK or WorkflowExecutionAlreadyStarted
            Disp->>PG: UPDATE outbox_events SET status='DELIVERED'
        else Temporal Unavailable (crash / timeout)
            Disp->>PG: retry_count++, backoff 4s -> 8s -> 16s<br/>(Alert on-call if delayed > 15s SLA)
        end
    end
```

### 5.3 End-to-End Idempotency Rules & Kafka Graduation Threshold

| Boundary | Rule | Failure Prevented |
| :--- | :--- | :--- |
| **Client $\rightarrow$ API (`Idempotency-Key`)** | Client sends `UUIDv4/v7` in `Idempotency-Key`; stored atomically in `idempotency_records` with composite PK `(idempotency_key, endpoint)` and `24h` TTL. | Repeated webhook retries after dropped responses return the exact cached JSON without re-creating work. |
| **Payload Mismatch Guardrail** | API hashes canonical body (`request_hash` SHA-256). Reusing an existing `Idempotency-Key` with a different payload immediately returns **`409 Conflict`** (`IDEMPOTENCY_KEY_REUSED`), logs an audit refusal, and never executes. | Prevents accidental double-action or key collision bugs from mutating the wrong resource. |
| **Dispatcher $\rightarrow$ Temporal (`workflow_id`)** | Temporal `workflow_id` is deterministically `"inc-{incident_id}"`, never a random retry UUID. | If Dispatcher crashes *after* `StartWorkflow` succeeds but *before* marking `DELIVERED`, restarting simply receives `WorkflowExecutionAlreadyStarted` and safely marks `DELIVERED`. |
| **Outbox vs. Kafka Threshold** | Stay on PostgreSQL Outbox while `< 1,000 events/min` AND `< 5` independent consumer groups; graduate to **Kafka** only when either ceiling is reached. | Avoids operating ZooKeeper/KRaft/Kafka brokers for low-volume MVP alert rates while keeping CloudEvents JSON ready to switch cleanly. |

---

## 6. Verification & Worksheet Traceability Appendix

### 6.1 Provisional Assumptions & Validation Owners

| Assumption / Threshold | Provisional Value | Owner | Validation Condition |
| :--- | :--- | :--- | :--- |
| **Outbox $\rightarrow$ Kafka Ceiling** | `< 1,000 events/min` & `< 5` consumer groups | Platform Lead | Benchmark PostgreSQL Outbox CPU/IOPS lag at 500 and 1,000 events/min in load test. |
| **Idempotency & Budget TTLs** | `24h` HTTP idempotency TTL; `3m` LLM reservation TTL | Backend Lead | Verify `24h` covers max upstream webhook retry schedules and `3m` exceeds `120s` model timeout. |
| **Dispatcher Retry Backoff** | 15s alert threshold; 3 retries (`4s -> 8s -> 16s`) | Backend Lead | Chaos-test killing Temporal container for 25s during intake and measure recovery SLA (`<= 15s` alert). |
| **Archive Transition Job** | `90 days` online $\rightarrow$ cold archive (`archive_after`) | Infra / Security Lead | Verify S3 lifecycle / archival restore procedure in Sprint 4 audit drill. |

### 6.2 Deliverable & Question Coverage Matrix

| Worksheet Deliverable | Artifact Section & File | Questions Covered |
| :--- | :--- | :--- |
| **7.1 Entity relationship diagram** | § 1 (Master ERD & Clusters) | Q7.1–Q7.17, Q7.18–Q7.23 |
| **7.2 PostgreSQL schema** | § 1, § 2, [db/schema.sql](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/db/schema.sql), [db/models.py](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/db/models.py) | Q7.1–Q7.27 |
| **7.3 Pydantic contracts** | § 1.2, § 3, [db/schemas.py](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/db/schemas.py) | Q7.3, Q7.26, Q7.28, Q7.32–Q7.34, Q7.38 |
| **7.4 API specification** | § 3 | Q7.28–Q7.41 |
| **7.5 Event schemas** | § 4.1, [db/schemas.py](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/db/schemas.py) | Q7.16, Q7.44–Q7.46 |
| **7.6 Event sequencing rules** | § 4.1–4.2 | Q7.47–Q7.50, Q7.53 |
| **7.7 Outbox design** | § 5.1–5.3 | Q7.43, Q7.54–Q7.59, Q7.64 |
| **7.8 Idempotency rules** | § 4.2, § 5.3 | Q7.49, Q7.60–Q7.63 |
| **7.9 SSE timeline design** | § 4.2 | Q7.30, Q7.42, Q7.51–Q7.52 |
