# Layer 7 — Data Architecture, APIs and Event Design: Conversation Log

> **Context & Review Baseline:**
> This conversation log records all **approved** Layer 7 data modeling, database, API, and event design decisions for the AI SRE Platform, reconciled against [Artifact 4: Functional & Non-Functional Requirements](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/functional_and_non_functional_requirements.md), [Artifact 5: Threat Modeling & Security](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/threat_modeling.md), [Artifact 6: System Architecture](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/system_architecture.md), and [ADRs 08–14](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/adr/README.md).

---

## Master Data & Interface Decisions Index

| Question | Topic | Approved Decision Summary | Cross-Layer Alignment / Reconciliation |
| :--- | :--- | :--- | :--- |
| **Q7.1** | Global Incident Identity | Mint authoritative `incident_id` (`UUIDv7`) at `Incident Intake Gateway` (`api`) after 30-min composite deduplication; store nullable `external_alert_ref`; propagate `incident_id` as Temporal `workflow_id = "inc-{incident_id}"` and OTel/log correlation tag. | ADR-09, Layer 4 § 4.2 |
| **Q7.2** | Multi-App & Environment Association | Model `services` registry table (`service_id`, `org_id`, `slug`, `repo_url`, `is_active`) + separate `environment` enum (`production`, `staging`, `canary`) as indexed columns on `incidents`. MVP runtime keeps `is_active` scoped to onboarded app(s); schema scales to hundreds without rewrite. | Reconciles Layer 2 § 2.3 / Layer 5 § 5 (1-app MVP scope) with Q7.2 multi-app schema |
| **Q7.3** | Reusable Log, Metric & Trace Records | Single unified `evidence_records` table using a Common Envelope (`evidence_id`, `incident_id`, `evidence_type`, `summary`, `artifact_uri`) + Pydantic-validated typed `JSONB payload` (`LOG`, `METRIC`, `TRACE`, `CONFIG_DIFF`). Raw dumps stored in Artifact Storage. | Layer 4 § 4.5, Layer 6 Q6.21, Q6.24 |
| **Q7.4** | Independent Verification & Origin Provenance | Every `evidence_records` row captures origin (`source_system`, `source_locator`, `query_window_start/end`), dual timestamps (`observed_at` vs `collected_at`), `collection_round`, `collection_status` (`COLLECTED` / `NOT_CHECKED`), `content_sha256`, `is_sanitized`, and `reliability_tier`. | Layer 4 § 4.4, § 4.7; Layer 5 § 4, § 9; ADR-11 |
| **Q7.5** | Competing Hypotheses Representation | Dedicated `hypotheses` table (up to 3 `CANDIDATE` + 1 mandatory `OTHER_UNKNOWN`, Python 3.11+ / Pydantic) with qualitative `confidence_rank` (`HIGH`, `MEDIUM`, `LOW`), `status`, `rank_order`, and `next_differentiating_check`; linked via `hypothesis_evidence_links` (`FOR` / `AGAINST`, `effective_weight`). | Reconciles Q7.5 against Layer 2 § 2.2 (Python), Layer 4 § 4.5 (`High/Medium/Low`), Layer 6 Q6.15 |
| **Q7.6** | Resulting Diagnosis Representation | Dedicated `diagnoses` table (`diagnosis_id`, `incident_id`, `selected_hypothesis_id`, `revision`, `is_active`, `confirmation_status` [`CONFIRMED_ROOT_CAUSE` / `LIKELY_ROOT_CAUSE` / `INCONCLUSIVE`], `confidence_rank`, `root_cause_summary`, `rule_checks` JSONB, `>= 1` timestamped evidence link). | ADR-11, Layer 4 § 4.6, Layer 5 § 4 |
| **Q7.7** | Distinguishing Diagnosis vs. Action | Separate tables and ownership: `diagnoses` (analytical, read-only cause by `Diagnostic Engine`/`Reviewer` in `worker`) vs. `proposed_actions` (state-changing remediation plan linked via optional `diagnosis_id` FK, executed by `AI Deployment Executor` in `executor`). | Layer 4 § 4.27 Scope B (0 actions for 3rd-party outage), ADR-08 |
| **Q7.8** | Patch Representation & Storage | Dedicated `patches` table referencing `incident_id`, `diagnosis_id`, `action_id`, containing `base_commit_sha`, `target_path`, `env_hash`, `sandbox_branch`, `attempt_number` (`1..3`), canonical UTF-8 LF `unified_diff` (or `artifact_uri` if large), `patch_sha256`, `blast_radius` JSONB, and `sandbox_status`. | ADR-12, Layer 4 § 4.9, Layer 6 Q6.21 |
| **Q7.9** | Independent Proposed Operations | Two-level model: `proposed_actions` (candidate remediation plans) + `action_operations` (atomic steps with `operation_id`, `sequence_order`, `operation_type` [`CONFIG_DIFF`, `CODE_PATCH`, `ALEMBIC_MIGRATION_DIFF`, `CANARY_DEPLOY`, `ROLLBACK`], `target_resource`, `change_payload`, `rollback_spec`, `idempotency_mode`, `status`). Database schema changes are mediated strictly as **Alembic migration file diffs in Git**, human-reviewed at the deployment gate, and run via CI/CD—never via direct AI SQL connections. | Layer 5 § 3 (Zero direct AI SQL), Layer 5 § 8, Layer 6 Q6.25 (Alembic), Canary safety constraint |
| **Q7.10** | Approval Record Contents | Immutable `approvals` record storing `approval_id`, FKs (`incident_id`, `action_id`, `patch_id`, `diagnosis_id`), `approver_user_id`, `approver_role`, `triggering_deploy_author_id` (non-self-approval proof), `requested_at`, `decided_at`, `expires_at` (1h TTL), `decision` (`PENDING`/`APPROVED`/`REJECTED`/`EXPIRED`/`INVALIDATED`), `decision_notes`, composite `approved_hash_h0` (+ `base_commit_sha`, `target_path`, `env_hash`), and `dossier_sha256`; mirrored to append-only `incident_timeline`. | ADR-12, Layer 4 § 4.32, Layer 5 § 5, § 6, § 9 |
| **Q7.11** | Repeated Execution Attempts | Lightweight child `execution_attempts` rows (`attempt_id`, `attempt_number`, `trigger_reason`, `fingerprint_check_passed`, `external_probe_status`, `status`, `error_code`, timing) linked via FK to `action_operations` (which owns shared `idempotency_key` & `idempotency_mode`) and `approvals`. Never auto-retry `NON_IDEMPOTENT`; always probe external state and re-verify $H_{\text{live}} == H_0$ + TTL before retries. | Layer 5 § 8, Layer 4 § 4.21, ADR-10, ADR-12 |
| **Q7.12** | Preserving External Execution Outcome | Scoped to production `executor` calls (separate from read-only `evidence_records`); append-only `execution_outcomes` linked via `attempt_id` FK capturing `outcome_phase` (`DISPATCH_ACK` \| `TERMINAL`), normalized status (`ACCEPTED_ASYNC`/`SUCCEEDED`/`FAILED`/`TIMED_OUT`/`ROLLED_BACK`), `external_execution_ref`, `deployed_ref`, `rollback_ref`, sanitized summary JSONB, `response_sha256`, and `artifact_uri` for large logs. | Layer 5 § 3, § 7, § 9; Layer 6 Q6.21 |
| **Q7.13** | Repair Verification Record | `verification_records` linked via FK to `incident_id`, `action_id`, `outcome_id`; records `rollout_stage` (`CANARY_10_PCT` \| `FULL_100_PCT`), 15–30m `window_start`/`window_end`, multi-dimensional `baseline_vs_observed` JSONB (5xx, p50/p95/p99 latency $\le 5\%$, DB pool, trigger repro), `verdict` (`PASSED`/`DEGRADED`/`INCONCLUSIVE_TELEMETRY`), and `rollback_action_id` if triggered. | Layer 4 § 4.13, Layer 6 Q6.20, ADR-14 |
| **Q7.14** | Preserving Model Call Attempts | Immutable `model_attempts` table inside `Model Gateway` storing `attempt_id`, `logical_call_id`, `attempt_number`, `provider`, `model_id` (exact version), `is_fallback`, `outcome_status`, `validation_error` (for error-conditioned retries), `input_tokens`, `output_tokens`, `cost_usd`, `duration_ms`, and sanitized prompt/response `artifact_id` + `sha256` in Artifact Storage. | Layer 4 § 4.15, § 4.30–4.33; Layer 5 § 7; Layer 6 Q6.12, Q6.21 |
| **Q7.15** | Financial Budget Reservations | Pre-authorization hold pattern in PostgreSQL: static ceilings in config; live `incident_budgets` (`$20`, `500k tokens`, `50 calls`) + `org_monthly_budgets` locked atomically (`SELECT ... FOR UPDATE`), inserting `budget_reservations` (`RESERVED` $\rightarrow$ `SETTLED` / `RELEASED` / `EXPIRED`, 3m TTL) *before* calling the LLM. | Layer 4 § 4.21, § 4.33; Layer 2 § 2.4 |
| **Q7.16** | Incident State-Change Events | Broker-agnostic immutable JSON events written in the same PostgreSQL transaction as `incidents.state` (no Kafka in MVP): Common Envelope (`event_id`, `event_type`, `schema_version`, `incident_id`, `sequence_number`, `occurred_at`, `source`, `actor`) + `data` (`from_state`, `to_state` from ADR-14, `reason`, `refs`). | Layer 6 Q6.33 (Kafka deferred), ADR-14, Layer 4 § 4.15 |
| **Q7.17** | Managing Large Artifacts | `ArtifactStorage` Port/Adapter (local Docker volume in dev, S3-compatible in prod) with immutable UUID object keys; PostgreSQL `artifacts` metadata table (`artifact_id` PK, `sha256`, `size_bytes`, `is_sanitized`, `archive_after` = 90 days online then **archived, never overwritten/deleted**). Other tables reference `artifact_id` FK; API serves RBAC-checked streams/signed URLs. | Layer 6 Q6.21, Layer 4 § 4.15, Layer 5 § 7 |
| **Q7.18** | Independent PostgreSQL Tables | All 7 lifecycle entities (`incidents`, `evidence_records`, `hypotheses`, `diagnoses`, `patches`, `approvals`, `execution_attempts`) are separate PostgreSQL tables linked via Foreign Keys (`ON DELETE RESTRICT`). | Layer 6 Q6.24, Q7.1–Q7.11 |
| **Q7.19** | 1-to-Many Incident $\rightarrow$ Diagnoses | One `diagnoses` table with `incident_id UUID NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT`, `UNIQUE(incident_id, revision)`, and optional partial unique index `WHERE is_active = true`. | Q7.6, Q7.18 |
| **Q7.20** | Duplicate Incident DB Constraints | PostgreSQL partial unique index on active incidents: `UNIQUE (org_id, service_id, error_signature, environment) WHERE status NOT IN ('Closed', 'Cancelled', 'Inconclusive')`, plus `UNIQUE (org_id, external_alert_ref)` where not null. | Layer 4 § 4.2, ADR-09 |
| **Q7.21** | Immutable Audit Records | `approvals` (decisions), `execution_outcomes`, `model_attempts`, and `incident_timeline` are strictly append-only (`REVOKE UPDATE, DELETE` + DB trigger). Revocations insert a new row referencing `supersedes_approval_id`. | Layer 4 § 4.15, Layer 5 § 9 |
| **Q7.22** | Evidence $\leftrightarrow$ Patch Relationships | `evidence_records` and `patches` reference `incident_id` FK (1-to-many); `patches` references `diagnosis_id` FK; Many-to-Many `patch_evidence_links(patch_id, evidence_id)` and `diagnosis_evidence_links` join tables. | Q7.3, Q7.8 |
| **Q7.23** | Approval History Storage | Append-only `approvals` rows (never overwritten on reject/expire/revoke) indexed on `(incident_id, decided_at ASC, approval_id ASC)` with `supersedes_approval_id` and mirrored into `incident_timeline`. | Layer 5 § 9, Q7.10, Q7.21 |
| **Q7.24** | Concurrent Worker Updates | Optimistic Concurrency Control (`WHERE state_version = :expected`) for lifecycle updates across `api`/`worker`/`executor`; short `SELECT ... FOR UPDATE` transactions only for atomic counters (dedup, budget). Never hold DB locks during LLM/sandbox calls. | ADR-08, Q7.15 |
| **Q7.25** | Tracking State Versions | Single `state` + `state_version INTEGER NOT NULL DEFAULT 1` on `incidents` in PostgreSQL; every state transition increments `state_version` conditionally (`WHERE state_version = :expected AND state = :expected_state`), failing stale writes (`409`). | ADR-14, Q7.16, Q7.24 |
| **Q7.26** | Normalized Columns vs. `JSONB` | Shared, FK, indexed, and filter/sort fields (`evidence_id`, `incident_id`, `artifact_id`, `evidence_type`, `source_system`, `observed_at`, `collection_status`, `content_sha256`, `is_sanitized`) in SQL columns; type-varying details (`LOG`/`METRIC`/`TRACE`/`CONFIG_DIFF`) in Pydantic-validated `JSONB payload`. | Q7.3, Q7.4 |
| **Q7.27** | Zero-Data-Loss Migrations | **Alembic** versioned in-place migrations (`upgrade()`/`downgrade()`, tracked via `alembic_version`) run pre-start in CI/Compose; destructive column changes use **Expand & Contract** (add nullable $\rightarrow$ backfill $\rightarrow$ switch code $\rightarrow$ drop later) with PITR backup. | Layer 6 Q6.8, Q6.25; Layer 4 § 4.24 |
| **Q7.28** | Incident Submission Endpoint | `POST /api/v1/incidents` validated by Pydantic `IntakePayloadSchema` (5 mandatory fields: `service_id`, `environment`, `timestamp`, `symptom`, `source_endpoint`), authenticating sender key/signature, deduplicating over 30m window, atomically saving incident + outbox row, returning `200 OK` (`p95 <= 500ms`). Missing optional context triggers `needs_info` enrichment instead of dropping alerts. | ADR-09, ADR-13, Layer 4 § 4.3, § 4.28 |
| **Q7.29** | Inspecting Current Incident State | `GET /api/v1/incidents/{incident_id}` (not `POST`, not Kafka) querying PostgreSQL (`incidents` + `incident_budgets`), returning `state`, `state_version`, refs, and spend after Auth/RBAC checks. | ADR-10, ADR-13, Layer 6 Q6.33 |
| **Q7.30** | Exposing Investigation Timeline | `GET /api/v1/incidents/{incident_id}/timeline?after_seq=0&limit=100` querying PostgreSQL `incident_timeline` ordered by `sequence_number ASC` (not raw OTel spans), returning sanitized summaries + `artifact_ids[]` links. | Layer 4 § 4.15, Q7.14, Q7.16 |
| **Q7.31** | Exposing Patch & Artifact Safely | `GET /api/v1/incidents/{id}/patches/{patch_id}` + `GET /api/v1/artifacts/{artifact_id}` (RBAC-checked, strips internal `storage_key`, serves `text/plain` + `X-Content-Type-Options: nosniff`, includes `patch_sha256` & `security_flags`). | Layer 5 § 2, § 7; Q7.8, Q7.17 |
| **Q7.32** | Authorizing Production Action | `POST /api/v1/incidents/{id}/approve` (`Approver` RBAC from session, blocks self-approval, verifies `patch_id` + `expected_patch_sha256`), computes $H_0$, writes `approvals` (`APPROVED`, 1h TTL), sends Temporal Signal to `executor`. | ADR-12, ADR-13, Layer 5 § 5 |
| **Q7.33** | Recording Unsafe Patch Rejection | `POST /api/v1/incidents/{id}/reject` recording immutable `approvals` row (`REJECTED`, `approver_id`, `reason`, `category`, `patch_id`, `decided_at`). **User override of ADR-14:** Loops back to evidence collection $\rightarrow$ sandbox if `rejection_loops < 3` and within `$20 / 500k / 2h` caps; on 3rd rejection, halts and escalates to human. | Overrides ADR-14 (`AwaitingDeployApproval -> Cancelled`); reconciles with Layer 4 line 1142 |
| **Q7.34** | Cancelling Ongoing Investigation | `POST /api/v1/incidents/{id}/cancel` with `{ mode: "SOFT" | "HARD", reason }` (plus admin global kill switch): updates `incidents.state = 'Cancelled'` synchronously (`202 Accepted`) and signals Temporal for safe-checkpoint stop/canary rollback (`SOFT`) or immediate termination/token revocation (`HARD`). | Layer 4 § 4.14, ADR-13 |
| **Q7.35** | Process Liveness Endpoint | `GET /healthz`: unauthenticated, zero DB/Temporal/SLA checks, returns `200 OK {"status": "alive"}` in ms so Docker Compose/orchestrator never falsely restarts `api` during transient DB blips. | Layer 6 § 6.1 |
| **Q7.36** | API Readiness Probe | `GET /readyz` (unauthenticated, short `1s` timeout): checks `PostgreSQL` (`SELECT 1` + `alembic_version`) and `Temporal` connectivity before routing live traffic, returning `200 OK` or `503 Service Unavailable`. | Layer 6 § 6.1, Q7.35 |
| **Q7.37** | Platform Metrics Endpoint | `GET /metrics` (internal network only, Prometheus text format via OpenTelemetry SDK) scraped by Prometheus every 15s from `api`, `worker`, and `executor` (separate from `/incidents/{id}/evidence`). | Layer 6 Q6.22, Q6.31 |
| **Q7.38** | Consistent Permission Errors | `401 Unauthorized` (missing/expired credentials) vs. `403 Forbidden` (wrong role, self-approval blocked, out-of-scope app); standardized JSON error envelope (`error_code`, `message`, `request_id`, `timestamp`) + mandatory audit refusal log. | Layer 5 § 5, § 9 |
| **Q7.39** | AuthN & AuthZ in API Design | Human JWT/session (`POST /auth/login`) + scoped webhook API tokens; fail-closed FastAPI `Depends(require_role(...))` enforcing 3 non-overlapping roles (`Viewer`, `Approver`, `Administrator`) and `approver != deploy_author`. | Layer 5 § 5, ADR-12, ADR-13 |
| **Q7.40** | Evolving API Versioning | URL major versioning (`/api/v1/...`, bump to `/v2/` only on breaking changes; additive changes stay in `v1`) backed by shared domain ports, emitting standard HTTP `Deprecation: true` and `Sunset: <date>` headers instead of altering JSON bodies. | ADR-13 |
| **Q7.41** | Abstracting Artifact Paths | Return only opaque `artifact_id` + `/api/v1/artifacts/{artifact_id}/download`; FastAPI validates RBAC + `sha256` and streams from `ArtifactStorage` (local volume in dev / S3 in prod) without leaking internal `storage_key`. | Layer 5 § 2, Q7.17, Q7.31 |
| **Q7.42** | Full Investigation Timeline | Append immutable rows per step to PostgreSQL `incident_timeline` (`sequence_number`, `actor`, `action_type`, `step_duration_ms`, `step_cost_usd`, `artifact_ids[]`); expose via `GET /api/v1/incidents/{id}/timeline?after_seq=0`. | Layer 4 § 4.15, Q7.30 |
| **Q7.43** | Event-Driven Communication | Temporal manages workflow control flow & Signals (`worker` $\leftrightarrow$ `executor`), while PostgreSQL Transactional Outbox (`outbox_events` + lightweight dispatcher) fans out notifications to SSE UI streams, Slack/PagerDuty, and metrics (no Kafka in MVP). | ADR-10, Layer 6 Q6.33, Q7.16 |
| **Q7.44** | Common Event Envelope | **CloudEvents v1.0** (`specversion`, `id`, `source`, `type`, `subject`, `time`, `datacontenttype`, `data`) with `sequence` extension—broker-agnostic JSON compatible with webhooks, SSE, and future Kafka. | Q7.16, Layer 6 Q6.33 |
| **Q7.45** | Source Identification Without Coupling | Every event carries `id`, `specversion`, `source` (`ai-sre/api`, `ai-sre/worker/...`, `ai-sre/executor`), `type`, `subject` (`incident_id`), `time`, `sequence`, `traceparent`, and thin `data`. Omit `destination` so producers never hardcode subscribers. | Q7.16, Q7.44 |
| **Q7.46** | Unique Event Identification | Fresh **`UUIDv7` `event_id`** (`id`) generated at creation + monotonic per-incident **`sequence_number`** uniquely distinguish identical-payload occurrences even within the same millisecond. | Q7.16, Q7.44 |
| **Q7.47** | Out-of-Order Sequencing | Assign monotonic per-incident `sequence_number` (`1, 2, 3...`) centrally inside PostgreSQL (`incidents.state_version`) in the same ACID TX; consumers sort/apply by `sequence_number`, never arrival time or container wall-clock timestamps. | Q7.16, Q7.25 |
| **Q7.48** | Per-Incident Ordering Scope | Order events independently **per `incident_id`** (matches concurrent 3-slot investigations without global write locks / head-of-line blocking); global compliance exports sort via `(occurred_at, incident_id, sequence_number)`. | Layer 4 § 4.22, Q7.47 |
| **Q7.49** | Idempotent Event Consumers | Inbox pattern: `processed_events` table with composite PK `(consumer_name, event_id)`; consumer inserts `ON CONFLICT DO NOTHING` inside its processing TX and skips safely if `0` rows inserted. | Q7.43, Layer 5 § 8 |
| **Q7.50** | Gap Detection & Recovery | Consumer tracks `last_processed_seq` per incident: `seq <= last_seq` $\rightarrow$ drop stale; `seq == last_seq + 1` $\rightarrow$ apply; `seq > last_seq + 1` $\rightarrow$ fetch missing `last_seq+1 .. seq-1` from PostgreSQL `incident_timeline` and apply in order. | Q7.47, Q7.49 |
| **Q7.51** | Resuming Disconnected Dashboard | Browser tracks `last_seq` and sends `Last-Event-ID: <seq>` header (or `?after_seq=`) on reconnect; `api` replays `WHERE sequence_number > :last_seq ORDER BY sequence_number ASC` from PostgreSQL before resuming live events. | Q7.42, Q7.50 |
| **Q7.52** | Real-Time Timeline Streaming | **Server-Sent Events (SSE)** via `GET /api/v1/incidents/{incident_id}/timeline/stream` (`text/event-stream`) for one-way real-time updates with built-in browser reconnect & `Last-Event-ID`; mutations continue using REST `POST`. | Layer 7 Spec § 7.9, Q7.51 |
| **Q7.53** | Avoiding Temporal History Coupling | Never expose Temporal's raw protobuf/internal event history (`ActivityTaskScheduled`, `TimerFired`) as the public timeline; PostgreSQL `incident_timeline` owns clean, RBAC-scoped, sanitized business milestones. | ADR-10, Q7.42 |
| **Q7.54** | PostgreSQL Saved, Temporal Down | Same ACID DB TX inserts `incidents` + `outbox_events(status='PENDING')` so `POST /incidents` returns `200 OK <= 500ms`; background Outbox Dispatcher retries Temporal `StartWorkflow` automatically and alerts if delayed `> 15s`. | ADR-09, Layer 4 § 4.28–4.29 |
| **Q7.55** | Preventing Ghost Workflows | Never start Temporal *before* PostgreSQL commits `incidents`—otherwise `worker` hits `ForeignKeyViolation` writing evidence/artifacts and wastes LLM budget on a 404 ghost incident. Always commit PostgreSQL (+ Outbox) first. | Q7.54, Q7.57 |
| **Q7.56** | Dual-System Atomicity Limits | PostgreSQL and Temporal are separate servers; `ROLLBACK` cannot undo an external gRPC `StartWorkflow` call. Calling Temporal before commit risks ghost workflows; committing first then calling Temporal risks stranded incidents—requiring Outbox. | ADR-10, Q7.54–Q7.55 |
| **Q7.57** | Transactional Outbox Pattern | In one PostgreSQL ACID TX, `api` writes both the domain row (`incidents`) and an `outbox_events(PENDING)` task row; an independent background Dispatcher polls and delivers `StartWorkflow` to Temporal until acknowledged. | Layer 6 § 6.8, Q7.54 |
| **Q7.58** | Outbox Dispatcher Discovery | Dispatcher queries `SELECT ... FROM outbox_events WHERE status = 'PENDING' AND next_attempt_at <= now() ORDER BY created_at ASC LIMIT 20 FOR UPDATE SKIP LOCKED` (woken by `LISTEN/NOTIFY` + short fallback poll), updates to `DELIVERED` or sets exponential backoff. | Layer 4 § 4.29, Q7.57 |
| **Q7.59** | Dispatcher Crash Recovery | On restart, Dispatcher picks up rows still marked `PENDING` and re-calls `Temporal.StartWorkflow` with deterministic `workflow_id = "inc-{incident_id}"`; Temporal returns `WorkflowExecutionAlreadyStarted`, which Dispatcher treats as success and marks `DELIVERED` (alerting after 3 failures / 15s SLA). | Q7.58, Q7.63 |
| **Q7.60** | Idempotent API Mutations | Store `idempotency_records(key, endpoint, request_hash, response_status, response_json, expires_at=24h)` in the same TX as request processing; repeated identical requests return the cached response without duplicating side effects. | Layer 5 § 8, ADR-09 |
| **Q7.61** | Idempotency Key Lifecycle | **Client** generates a `UUIDv4/v7` in the `Idempotency-Key` HTTP header; `api` enforces composite unique key `(key, endpoint)` with `24h` TTL (`expires_at`). | Q7.60 |
| **Q7.62** | Reused Key With Different Payload | Compare `SHA256` canonical `request_hash` against stored record; on mismatch, reject immediately with **`409 Conflict`** (`IDEMPOTENCY_KEY_REUSED`), audit log the attempt, and never execute the second payload. | Q7.61 |
| **Q7.63** | Stable Workflow Identifiers | Derive Temporal `workflow_id = "inc-{incident_id}"` deterministically from `incident_id` (never random UUIDs per retry); Temporal enforces active uniqueness per `workflow_id`, guaranteeing at-most-one workflow per incident across dispatcher retries. | Q7.1, ADR-10, Q7.59 |
| **Q7.64** | When Kafka Is Justified | Stay on **PostgreSQL Outbox** while `< 1,000 events/min` AND `< 5` independent consumer groups; graduate to **Kafka** only when sustained throughput hits `>= 1,000 events/min` OR `>= 5` independent consumers require broker isolation. | Layer 6 Q6.33, Q7.16 |

---

## Detailed Section Breakdown (Part A: Data Modeling)

### Q7.1 — Global Incident Identity Across Requests, Workflows, and Services
- **User View:** Route incoming alerts to a centralized intake service so requests, workflows, and services know a new event arrived and can refer to it.
- **Refinements Applied:** Defined the concrete identity contract and deduplication timing so duplicate webhooks never mint duplicate incidents or workflows.
- **Approved Decision:**
  - `Incident Intake Gateway` (`api`) computes the 30-minute composite deduplication key `⟨org_id, service_id, error_signature, environment⟩` first.
  - On match, it reuses the existing `incident_id` and increments `occurrence_count`.
  - On unique incident, it mints `incident_id` (`UUIDv7`), stores optional `external_alert_ref`, sets Temporal `workflow_id = "inc-{incident_id}"`, and propagates `incident_id` across all DB records, artifacts, and OpenTelemetry logs/spans.

### Q7.2 — Associating Incidents With Services and Environments
- **User View:** Support multiple applications and environments by keeping `service` and `environment` as separate associations on each incident.
- **Conflict Resolved:** Reconciled Layer 2 § 2.3 / Layer 5 § 5 (MVP runtime restricted to 1 onboarded Python app with `403` out-of-scope rejection) with Q7.2 ("hundreds of applications").
- **Approved Decision:**
  - Normalize a `services` registry table (`service_id` PK, `org_id`, `slug`, `repo_url`, `is_active`) and store `service_id` (FK) + `environment` (`ENUM('production', 'staging', 'canary')`) as separate indexed columns on `incidents`.
  - Incoming aliases (e.g., `"prod"` $\rightarrow$ `"production"`) normalize in Pydantic at intake.
  - MVP runtime enforces `services.is_active` for onboarded app(s) while keeping the schema ready for hundreds of services with zero migrations.

### Q7.3 — Reusable Log, Metric, and Trace Records
- **User View:** Store logs as `JSONB`, traces as JSON, and metrics in a row-and-column table with one column per metric type.
- **Refinements Applied:** Replaced wide per-metric columns (which require `ALTER TABLE` per new metric) and 3 separate incompatible schemas with a single polymorphic `evidence_records` envelope.
- **Approved Decision:**
  - One unified `evidence_records` table (`evidence_id`, `incident_id`, `evidence_type`, `summary`, `artifact_uri`, `payload JSONB`), validated by Pydantic union schemas (`LogPayload | MetricPayload | TracePayload | ConfigDiffPayload`).
  - Large raw log dumps and full span trees live in Artifact Storage (`artifact_uri`), while PostgreSQL retains sanitized excerpts and structured queryable summaries.

### Q7.4 — Attributes for Independent Verification and Origin Traceability
- **User View:** Independent verification means a human can check it; each record must preserve where the evidence came from.
- **Refinements Applied:** Extended "origin" to support deterministic verification by both humans and `Diagnosis Reviewer` (ADR-11) even after upstream monitoring logs expire.
- **Approved Decision:**
  - Every `evidence_records` row includes: `source_system`, `source_locator` (exact allow-listed query/command or `commit_sha` + `file_path`), `query_window_start`, `query_window_end`, `observed_at` (production event time), `collected_at` (fetch time), `collection_round` (`ROUND_1 | ROUND_2`), `collection_status` (`COLLECTED | NOT_CHECKED | TIMEOUT`), `content_sha256`, `is_sanitized`, `artifact_uri`, and `reliability_tier`.

### Q7.5 — Representing and Distinguishing Competing Hypotheses
- **User View:** Rank with `High/Medium/Low`, or use probabilities / calibration (isotonic regression) / 5–6 classes via a TypeScript model.
- **Conflicts Resolved:**
  1. Kept backend in **Python 3.11+ / Pydantic** (Layer 2 § 2.2, ADR-08, ADR-13), rejecting TypeScript inference service.
  2. Kept **3 qualitative confidence levels (`HIGH`, `MEDIUM`, `LOW`)** per Layer 4 § 4.5 / Q6.15, deferring numerical probability calibration / isotonic regression until post-MVP benchmark data exists.
- **Approved Decision:**
  - Store up to 3 `CANDIDATE` hypotheses + 1 mandatory `OTHER_UNKNOWN` row per investigation in `hypotheses` (`hypothesis_id`, `incident_id`, `category`, `candidate_cause`, `confidence_rank`, `status`, `rank_order`, `next_differentiating_check`).
  - Link supporting and contradicting evidence through `hypothesis_evidence_links` (`hypothesis_id`, `evidence_id`, `stance`: `FOR | AGAINST`, `effective_weight`).

### Q7.6 — Representing the Resulting Diagnosis
- **User View:** *(Delegated to Principal SRE synthesis.)*
- **Approved Decision:**
  - Store promoted conclusions in a dedicated `diagnoses` table (`diagnosis_id`, `incident_id`, `selected_hypothesis_id`, `revision`, `is_active`, `confirmation_status` [`CONFIRMED_ROOT_CAUSE | LIKELY_ROOT_CAUSE | INCONCLUSIVE`], `confidence_rank`, `root_cause_summary`, `rule_checks` JSONB for ADR-11 `±30s` temporal & symbol checks, plus `>= 1` timestamped `evidence_records` reference).

### Q7.7 — Distinguishing Diagnosis From Proposed Action
- **User View:** Diagnosis explains what happened without changing the environment; action proposes a write/change to the application.
- **Refinements Applied:** Corrected "diagnosis is plain text" to structured schema-validated `diagnoses`, and separated 1-to-0..N cardinality and trust boundaries.
- **Approved Decision:**
  - Separate `diagnoses` (read-only causal record in `worker`) from `proposed_actions` (state-mutating proposal linked by optional `diagnosis_id` FK, verified in sandbox by `worker`, approved in `api`, and executed by `executor`).

### Q7.8 — Representing and Storing a 3-Line Code Patch
- **User View:** Store the patch with diagnosis/evidence context as code diffs.
- **Refinements Applied:** Normalized diagnosis/evidence via FKs instead of copying them into patches, and enforced canonical Unified Diff formatting for ADR-12 SHA-256 verification.
- **Approved Decision:**
  - Store in `patches` (`patch_id`, `incident_id`, `diagnosis_id`, `action_id`, `base_commit_sha`, `target_path`, `env_hash`, `sandbox_branch`, `attempt_number` `1..3`, canonical UTF-8 LF `unified_diff` [or `artifact_uri` if large], `patch_sha256`, `blast_radius` JSONB, `sandbox_status`, `sandbox_report_uri`).

### Q7.9 — Representing Multiple Proposed Operations Independently
- **User View:** Categorize atomic operations by type (database change, config change, service-level change) with a diff/before-after per atomic change; mediate database changes via **Alembic** with mandatory human review and acceptance.
- **Conflict Resolved & Guardrail:** Reconciled with Layer 5 § 3 ("Zero DB connection & zero AI SQL in MVP") and Layer 6 Q6.25 (Alembic migrations). AI never connects to the target database or executes raw SQL; instead, any database change is proposed strictly as a versioned **Alembic migration file diff in Git**, verified in the ephemeral sandbox, reviewed/accepted by the human approver at the Single Deployment Gate, and executed by CI/CD. *(Operational note: schema migrations alongside 10% canary traffic must remain backward-compatible or be flagged for full cutover/human awareness.)*
- **Approved Decision:**
  - Two-level model: `proposed_actions` (candidate remediation options) $\rightarrow$ `action_operations` (independent atomic steps: `operation_id`, `action_id`, `sequence_order`, `operation_type` [`CONFIG_DIFF | CODE_PATCH | ALEMBIC_MIGRATION_DIFF | CANARY_DEPLOY | ROLLBACK`], `target_resource`, `change_payload`, `rollback_spec`, `idempotency_mode`, `status`).

### Q7.10 — Preserving Information in an Approval Record
- **User View:** Preserve what was proposed, supporting evidence with origins, proposal timestamp, approval timestamp, and who approved it.
- **Refinements Applied:** Added ADR-12 cryptographic binding, 1h TTL, rejections/expirations, and non-self-approval proof.
- **Approved Decision:**
  - Immutable `approvals` table preserving: `approval_id`, `incident_id`, `action_id`, `patch_id`, `diagnosis_id`, `approver_user_id`, `approver_role`, `triggering_deploy_author_id`, `requested_at`, `decided_at`, `expires_at` (`decided_at + 1h`), `decision` (`PENDING | APPROVED | REJECTED | EXPIRED | INVALIDATED`), `decision_notes`, `approved_hash_h0`, `base_commit_sha`, `target_path`, `env_hash`, and `dossier_sha256`, with every decision mirrored into `incident_timeline`.

### Q7.11 — Representing Repeated Production Action Attempts After Network Failures
- **User View:** Store all incident context (evidence, diagnosis, approvals, diff, before/after state) plus retry reason inside each attempt.
- **Refinements Applied:** Normalized via FKs to avoid 3× duplication, separated shared `idempotency_key` (`action_operations`) from unique `attempt_id`, mandated external-state probing (`PROBE_EXTERNAL`) before retrying, blocked auto-retry on `NON_IDEMPOTENT`, and required $H_{\text{live}} == H_0$ + TTL re-verification on every retry.
- **Approved Decision:**
  - Lightweight child `execution_attempts` table (`attempt_id`, `operation_id` FK, `approval_id` FK, `attempt_number`, `trigger_reason`, `fingerprint_check_passed`, `external_probe_status`, `status`, `error_code`, `started_at`, `finished_at`).

### Q7.12 — Preserving an External System's Execution Outcome
- **User View:** Link execution responses via FK to `execution_attempts`, covering both evidence tools and post-approval production changes.
- **Refinements Applied:** Separated read-only telemetry (`evidence_records`) from production `executor` outcomes; added adapter normalization, 2-phase async handling (`DISPATCH_ACK` vs `TERMINAL`), secret scrubbing, `response_sha256`, Artifact Storage offload, and `deployed_ref` / `rollback_ref`.
- **Approved Decision:**
  - Append-only `execution_outcomes` table linked by `attempt_id` FK (`outcome_id`, `outcome_phase`, `normalized_status`, `http_status_code`, `external_execution_ref`, `deployed_ref`, `rollback_ref`, `sanitized_payload_summary`, `raw_response_artifact_uri`, `response_sha256`, `received_at`) + `incident_timeline` event.

### Q7.13 — Representing the Repair Verification Record
- **User View:** Evaluate baseline achievement after canary or full run, linking resulting metric $\rightarrow$ change $\rightarrow$ incident.
- **Refinements Applied:** Enforced Layer 4 § 4.13 multi-dimensional comparison (`baseline` vs `observed` with $\le 5\%$ tolerance across 5xx, p50/p95/p99 latency, DB pool, trigger check), 15–30 min observation window, `INCONCLUSIVE_TELEMETRY` handling, and auto-rollback link.
- **Approved Decision:**
  - `verification_records` table (`verification_id`, `incident_id` FK, `action_id` FK, `outcome_id` FK, `rollout_stage`, `window_start`, `window_end`, `baseline_vs_observed` JSONB, `verdict`, `rollback_triggered`, `rollback_action_id`).

### Q7.14 — Preserving Information for Every Model Call Attempt
- **User View:** Preserve prompt, retry status, model (`Claude` vs fallback), and output; asked whether outputs are tested.
- **Refinements Applied:** Confirmed immediate Pydantic schema check + post-LLM secret scan at `Model Gateway`; added exact `model_id`, `logical_call_id`, `validation_error` (error-conditioned retry), `input_tokens`/`output_tokens`/`cost_usd`, `duration_ms` (120s timeout), and Artifact Storage offload for sanitized 100k-token prompts.
- **Approved Decision:**
  - Immutable `model_attempts` table (`attempt_id`, `incident_id`, `logical_call_id`, `attempt_number`, `provider`, `model_id`, `is_fallback`, `prompt_artifact_id`, `response_artifact_id`, `outcome_status`, `validation_error`, `input_tokens`, `output_tokens`, `cost_usd`, `duration_ms`).

### Q7.15 — Representing Financial Budget Reservations Before Model Calls
- **User View:** Track budget and input/output tokens in a table or config file.
- **Refinements Applied:** Separated static limits/pricing (config) from atomic pre-authorization holds in PostgreSQL (`RESERVED` $\rightarrow$ `SETTLED` / `RELEASED` / `EXPIRED`) to prevent concurrent race overruns against \$20 / 500k tokens / 50 calls / monthly cap.
- **Approved Decision:**
  - `incident_budgets` + `org_monthly_budgets` (locked via `SELECT ... FOR UPDATE`) and `budget_reservations` (`reservation_id`, `incident_id`, `budget_period`, `reserved_input_tokens`, `reserved_output_tokens`, `reserved_cost_usd`, `actual_cost_usd`, `status`, `expires_at` +3m TTL).

### Q7.16 — Representing Incident State Changes as Events
- **User View:** Sequence state-change events like Kafka, letting components publish when they want.
- **Conflict Resolved:** Kafka is deferred in MVP (Layer 6 Q6.33); event emission is mandatory and transactional inside PostgreSQL.
- **Approved Decision:**
  - Broker-agnostic immutable JSON events written in the same PostgreSQL transaction as `incidents.state`: Common Envelope (`event_id`, `event_type`, `schema_version`, `incident_id`, `sequence_number`, `occurred_at`, `source`, `actor`) + `data` (`from_state`, `to_state` from ADR-14, `reason`, `refs`).

### Q7.17 — Referencing and Managing Large Investigation Artifacts
- **User View:** Store large logs, reports, and patch files in blob/S3 storage via URIs, linked from incidents/evidence, and keep them long-term for inspection/improvement (archive, never override/delete).
- **Refinements Applied:** Abstracted behind an `ArtifactStorage` Port/Adapter (local Docker volume in dev, S3-compatible in prod), added pre-storage secret scrubbing + `sha256`, immutable UUID keys, and **90-day online $\rightarrow$ archival lifecycle** (archiving rather than deleting or overwriting).
- **Approved Decision:**
  - Central `artifacts` metadata table (`artifact_id` PK, `incident_id` FK, `artifact_type`, `storage_backend`, `storage_key`, `size_bytes`, `sha256`, `is_sanitized`, `archive_after` = 90 days online $\rightarrow$ cold archive, never overwritten/deleted); all domain tables reference `artifact_id` FK.

---

## Detailed Section Breakdown (Part B: Database Design — Q7.18 – Q7.27)

- **Q7.18 (Independent Tables):** All 7 (`incidents`, `evidence_records`, `hypotheses`, `diagnoses`, `patches`, `approvals`, `execution_attempts`) are separate PostgreSQL tables bound by Foreign Keys (`ON DELETE RESTRICT`).
- **Q7.19 (1-to-Many Diagnoses):** `diagnoses.incident_id` FK (`NOT NULL`, `ON DELETE RESTRICT`) + `UNIQUE(incident_id, revision)` + optional active partial unique index.
- **Q7.20 (Duplicate Prevention):** Partial unique index on active incidents `(org_id, service_id, error_signature, environment) WHERE status NOT IN ('Closed', 'Cancelled', 'Inconclusive')` + unique `external_alert_ref` where non-null.
- **Q7.21 (Immutable Audit Records):** `approvals`, `execution_outcomes`, `model_attempts`, and `incident_timeline` enforced append-only via DB triggers and revoked `UPDATE`/`DELETE`; human revocations insert a new superseding row.
- **Q7.22 (Evidence $\leftrightarrow$ Patch Links):** 1-to-many from `incidents`, `patches.diagnosis_id` FK, and many-to-many join tables (`patch_evidence_links`, `diagnosis_evidence_links`).
- **Q7.23 (Approval History):** Append-only `approvals` rows indexed by `(incident_id, decided_at ASC, approval_id ASC)` with `supersedes_approval_id` and mirrored to `incident_timeline`.
- **Q7.24 (Concurrent Updates):** Optimistic Concurrency Control (`WHERE state_version = :expected`) for lifecycle updates; short `SELECT ... FOR UPDATE` only for dedup/budget counters.
- **Q7.25 (State Versions):** `incidents.state_version` (`INT`, monotonic `1, 2, 3...`) checked conditionally on every transition (`409` on stale write), aligned with event `sequence_number`.
- **Q7.26 (Columns vs `JSONB`):** Shared/FK/queryable fields in SQL columns; `evidence_type`-specific payloads in Pydantic-validated `JSONB`.
- **Q7.27 (Migrations):** In-place **Alembic** `upgrade()`/`downgrade()` pre-start migrations + **Expand & Contract** for column changes + PITR backup.

---

## Detailed Section Breakdown (Part C: API Design — Q7.28 – Q7.41)

- **Q7.28 (Submit Incident):** `POST /api/v1/incidents` with Pydantic `IntakePayloadSchema` (5 mandatory fields: `service_id`, `environment`, `timestamp`, `symptom`, `source_endpoint`), authenticating webhook key, running 30-min composite deduplication, persisting incident + outbox row atomically, and returning `200 OK` (`p95 <= 500ms`); flags missing optional context as `needs_info` rather than dropping alerts.
- **Q7.29 (Get State):** `GET /api/v1/incidents/{incident_id}` querying PostgreSQL (not `POST`, not Kafka).
- **Q7.30 (Timeline):** `GET /api/v1/incidents/{incident_id}/timeline?after_seq=0&limit=100` from PostgreSQL `incident_timeline` ordered by `sequence_number ASC`, returning sanitized summaries + `artifact_ids[]` (not raw OTel spans).
- **Q7.31 (Safe Patch/Artifact Access):** `GET /api/v1/incidents/{id}/patches/{patch_id}` + `GET /api/v1/artifacts/{artifact_id}` (RBAC-checked, hides `storage_key`, `text/plain` + `nosniff`, surfaces `patch_sha256` & `security_flags`).
- **Q7.32 (Approve):** `POST /api/v1/incidents/{id}/approve` (session `Approver`, blocks self-approval, verifies `patch_id` + `expected_patch_sha256`, writes $H_0$ + `1h` TTL, signals Temporal).
- **Q7.33 (Reject Patch — User Override of ADR-14):** `POST /api/v1/incidents/{id}/reject` logs immutable rejection (`approver_id`, `reason`, `category`, `patch_id`, `decided_at`). Loops back to evidence collection $\rightarrow$ sandbox if `rejection_loops < 3` and within `$20 / 500k / 2h` caps; stops after 3 rejections for human takeover.
- **Q7.34 (Cancel):** `POST /api/v1/incidents/{id}/cancel` (`mode: SOFT | HARD`, `reason`) updates PostgreSQL synchronously (`202`) and signals Temporal for checkpoint stop/canary rollback (`SOFT`) or immediate kill/token revocation (`HARD`).
- **Q7.35 (Liveness):** `GET /healthz` (unauthenticated, zero DB/Temporal checks, `200 OK` if FastAPI event loop is alive).
- **Q7.36 (Readiness):** `GET /readyz` (unauthenticated, `1s` timeout) verifies `PostgreSQL` (`SELECT 1` + `alembic_version`) and `Temporal` connectivity (`200 OK` vs `503 Service Unavailable`) before receiving traffic.
- **Q7.37 (Metrics):** `GET /metrics` (internal network only, Prometheus text format exported by `api`, `worker`, and `executor` via OpenTelemetry SDK; completely separate from `/incidents/{id}/evidence`).
- **Q7.38 (Permission Error Contract):** `401 Unauthorized` (unauthenticated/expired) vs. `403 Forbidden` (authenticated without permission / self-approval / out-of-scope app); standardized JSON error envelope (`error_code`, `message`, `request_id`, `timestamp`) + audit refusal log.
- **Q7.39 (AuthN & AuthZ):** Email/password JWT sessions for humans (`POST /auth/login`) and scoped webhook bearer keys for monitoring; fail-closed FastAPI `Depends(require_role(...))` enforcing `Viewer`, `Approver` (`approver != triggering_author`), and `Administrator`.
- **Q7.40 (API Versioning):** URL major prefix `/api/v1/` (breaking changes only trigger `/v2/`, sharing core domain ports) plus standard HTTP `Deprecation: true` and `Sunset: <date>` headers instead of altering JSON response bodies.
- **Q7.41 (Artifact Abstraction):** Return opaque `artifact_id` and `/api/v1/artifacts/{artifact_id}/download`; FastAPI checks RBAC + `sha256` and streams/redirects without ever leaking `storage_key` paths.

---

## Detailed Section Breakdown (Part D: Event Architecture — Q7.42 – Q7.53)

- **Q7.42 (Full Timeline Reconstruction):** Append immutable milestones (`sequence_number`, `actor`, `action_type`, `step_duration_ms`, `step_cost_usd`, `artifact_ids[]`) to PostgreSQL `incident_timeline`, served via `GET /api/v1/incidents/{id}/timeline?after_seq=0`.
- **Q7.43 (Event-Driven Architecture):** **Temporal** drives workflow orchestration (`worker` $\leftrightarrow$ `executor`) and human `Signal` wakeups; **PostgreSQL Outbox** (`outbox_events` + lightweight dispatcher) fans out live UI SSE updates, Slack/PagerDuty alerts, and metrics without Kafka in MVP.
- **Q7.44 (CloudEvents Standard):** Adopt CNCF **CloudEvents v1.0** (`specversion`, `id`, `source`, `type`, `subject`, `time`, `datacontenttype`, `data`) + `sequence` extension.
- **Q7.45 (Source Identification Without Coupling):** Every event carries `id`, `specversion`, `source` (`ai-sre/api`, `ai-sre/worker/...`, `ai-sre/executor`), `type`, `subject` (`incident_id`), `time`, `sequence`, `traceparent`, and `data`; omit `destination` so publishers never hardcode consumers.
- **Q7.46 (Unique Event Identity):** Fresh `UUIDv7` `event_id` + per-incident `sequence_number` distinguish identical payloads occurring in the same millisecond.
- **Q7.47 (Out-of-Order Sequencing):** Monotonic per-incident `sequence_number` (`1, 2, 3...`) assigned atomically in PostgreSQL (`incidents.state_version`), preventing container clock skew or arrival-order UI flips.
- **Q7.48 (Per-Incident Ordering):** Sequences increment independently per `incident_id` (zero global lock contention across concurrent incidents); admin exports query `(occurred_at, incident_id, sequence_number)`.
- **Q7.49 (Idempotent Consumer):** Inbox table `processed_events(consumer_name, event_id)` PK inserted with `ON CONFLICT DO NOTHING` inside consumer transaction.
- **Q7.50 (Gap Detection & Recovery):** Consumers track `last_processed_seq`: drop `seq <= last_seq`; apply `seq == last_seq + 1`; on gap (`seq > last_seq + 1`), fetch missing `last_seq+1 .. seq-1` from PostgreSQL `incident_timeline` and apply in strict order.
- **Q7.51 (Dashboard Reconnect):** Client tracks `last_seq`, sends `Last-Event-ID` header (or `?after_seq=`) on reconnect, and `api` streams all missed PostgreSQL rows before resuming live delivery.
- **Q7.52 (Real-Time Streaming via SSE):** Confirmed **Server-Sent Events (SSE)** via `GET /api/v1/incidents/{incident_id}/timeline/stream` (`text/event-stream`) with native browser reconnect and `Last-Event-ID`; user mutations continue via standard REST `POST`.
- **Q7.53 (Decoupled from Temporal History):** Never expose Temporal's internal engine events (`ActivityTaskScheduled`, `TimerFired`) as the public timeline; `incident_timeline` preserves clean, RBAC-scoped domain milestones.

---

## Detailed Section Breakdown (Part E: The Distributed Transaction Problem — Q7.54 – Q7.64)

- **Q7.54 (Temporal Unavailable at Intake):** Single PostgreSQL ACID TX inserts both `incidents` and `outbox_events(PENDING)` so `POST /incidents` returns `200 OK <= 500ms`; Dispatcher retries `StartWorkflow` when Temporal recovers (alerting if delayed `> 15s`).
- **Q7.55 (Preventing Ghost Workflows):** Always commit PostgreSQL (`incidents` + `outbox_events`) **before** starting Temporal; starting Temporal first risks `ForeignKeyViolation` in `worker` and orphaned `404` workflows burning LLM budget.
- **Q7.56 (Two-System Atomicity Limits):** PostgreSQL `ROLLBACK` cannot un-send a gRPC `StartWorkflow` call to Temporal; without Outbox, either Temporal starts without a DB row (ghost workflow) or DB commits and crashes before Temporal starts (stranded incident).
- **Q7.57 (Transactional Outbox Pattern):** Persist domain mutation + `outbox_events(PENDING)` atomically inside one PostgreSQL TX; background Dispatcher asynchronously delivers `StartWorkflow` and fan-out notifications.
- **Q7.58 (Dispatcher Polling & Locking):** Dispatcher pulls `WHERE status = 'PENDING' AND next_attempt_at <= now() ORDER BY created_at ASC LIMIT 20 FOR UPDATE SKIP LOCKED` (woken by PostgreSQL `LISTEN/NOTIFY` + short fallback poll), updates `DELIVERED` or applies exponential backoff.
- **Q7.59 (Dispatcher Crash Recovery):** On restart, Dispatcher retries un-marked `PENDING` rows with deterministic `workflow_id = "inc-{incident_id}"`; Temporal returns `WorkflowExecutionAlreadyStarted`, which Dispatcher treats as success and marks `DELIVERED` (15s threshold, max 3 retries `4s -> 8s -> 16s`, then on-call alert).
- **Q7.60 (Idempotent API Mutations):** Record `idempotency_records(key, endpoint, request_hash, response_status, response_json, expires_at=24h)` inside the request TX; repeated client retries return the cached response without repeating side effects.
- **Q7.61 (Idempotency Key Contract):** Client generates `UUIDv4/v7` in `Idempotency-Key` HTTP header; `api` enforces composite unique index `(key, endpoint)` with `24h` TTL.
- **Q7.62 (Key Reuse With Different Payload):** Hash canonical request body (`request_hash`); if an existing key arrives with a mismatched hash, immediately reject with `409 Conflict` (`IDEMPOTENCY_KEY_REUSED`), audit log, and never execute.
- **Q7.63 (Stable Workflow Identifier):** Use deterministic `workflow_id = "inc-{incident_id}"` (never random per-retry UUIDs); Temporal enforces uniqueness among active workflows, guaranteeing zero duplicates across retries.
- **Q7.64 (Kafka Justification Thresholds):** Keep PostgreSQL Outbox while `< 1,000 events/min` AND `< 5` independent consumer groups; migrate to Kafka only when sustained volume hits `>= 1,000 events/min` OR `>= 5` independent consumers require broker isolation.
