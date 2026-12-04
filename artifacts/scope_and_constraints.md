# AI SRE Platform — Artifact 2: Scope & Constraints Document

**Layer 2 — Scope & Constraints** · Built strictly from: [Artifact 1: Product Requirements Document](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/product_requirement.md) and [Layer 2 Conversation Log](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/conversation%20log/layer_2_conversation_log.md)

---

## Executive Summary & Alignment with PRD

Artifact 1 (PRD) established the core problem: the end-to-end loop from detecting an incident to a verified recovery is manual, slow, fragmented across scattered telemetry, and dependent on tacit human judgment. To fit a 6-month, small-budget build, the PRD defines a thin, working end-to-end slice across the incident lifecycle (`detect` $\rightarrow$ `investigate` $\rightarrow$ `propose & sandbox test` $\rightarrow$ `human approve` $\rightarrow$ `AI deploy` $\rightarrow$ `verify` $\rightarrow$ `close`).

**Artifact 2 establishes the operational scope, boundaries, budgets, provider assumptions, non-goals, and unresolved dependencies** for that 6-month MVP, strictly reflecting the approved decisions in the Layer 2 Conversation Log and the product boundaries in the PRD.

```mermaid
flowchart LR
    A1["Artifact 1: PRD<br/>(Problem, Lifecycle, Trust & Thin Slice)"] --> A2["Artifact 2: Scope & Constraints<br/>(1 Org / 1 Team / 1 Python App, Cloud VM, Modular Monolith)"]
    style A1 fill:#e0f2fe,stroke:#0369a1,color:#000
    style A2 fill:#fef3c7,stroke:#b45309,color:#000
```

---

## Deliverable Sections Checklist

| Required Deliverable Section | Layer 2 Log Questions Answered | PRD Inputs | Status |
| :--- | :--- | :--- | :---: |
| **2.1 Supported Environments** | Q2.3, Q2.7, Q2.9, Q2.14 | Reference scenario, § 1.4, § 1.5, § 1.6 | ☑ Complete |
| **2.2 Supported Application Types** | Q2.2, Q2.6, Q2.10 | Reference scenario, § 1.3 | ☑ Complete |
| **2.3 Deployment Boundaries** | Q2.1, Q2.4, Q2.5, Q2.6, Q2.8, Q2.13, Q2.14 | § 1.2, § 1.3, § 1.4, § 1.5 | ☑ Complete |
| **2.4 Budget Constraints** | Q2.12, Q2.15, Q2.16, Q2.17, Q2.18 | § 1.6 (6-month / small budget, Time/Cost/Resources) | ☑ Complete |
| **2.5 Provider Assumptions** | Q2.4, Q2.5, Q2.6, Q2.11, Q2.19 | § 1.3, § 1.4, Assumptions carried forward | ☑ Complete |
| **2.6 Explicit Non-Goals** | Q2.1–Q2.14 | § 1.7 Explicit non-goals | ☑ Complete |
| **2.7 Unresolved Dependencies** | Q2.1–Q2.20 (Open Unknowns, Assumptions & Disagreements) | § 1.6 open item, Assumptions carried forward | ☑ Complete |

---

## Reference Scenario Anchor (From PRD)

Every boundary and constraint in this document stays consistent with the PRD reference scenario:

1. An organization operates a Python web application.
2. An engineer deploys a new version.
3. The deployment changes a configuration value.
4. The application starts returning HTTP 500 errors.
5. The monitoring system detects the incident.

---

## 2.1 Supported Environments

*Answers: Q2.3, Q2.7, Q2.9, Q2.14 · Aligns with PRD Reference Scenario, § 1.4–1.6*

* **Cloud-Hosted MVP Only (Q2.3):**
  * The MVP is **cloud-hosted** and monitors **one cloud-hosted Python application**.
  * **Private infrastructure and local self-hosted LLMs are strictly out of scope** for the MVP (dual support compromises the 6-month timeline, and data leakage to external LLMs is tracked as a key compliance risk).
  * Hosting and LLM provider abstractions are kept decoupled to allow private migration later (`[Provisional Assumption]` — see § 2.7).
* **Platform Hosting — Docker Containers on a Single Cloud VM (Q2.9):**
  * **Kubernetes is strictly out of scope for hosting the platform** in the MVP; operational overhead outweighs the benefit for MVP load.
  * The platform runs as **Docker containers on a single cloud VM**, with all components packaged in Docker from day one for future portability (`[Provisional Assumption]` that a single VM container setup handles MVP incident volume).
  * **Kubernetes Revisit Triggers:** Multi-team scale, concurrent incident spikes, or high-availability SLAs.
  * **Target App Runtime:** Whether the monitored target application itself runs on Kubernetes remains an open unknown and does not require the platform host to run on Kubernetes.
* **Ephemeral Disposable Sandbox Environment (Q2.14):**
  * Candidate repairs are tested in an **ephemeral, isolated sandbox container** provisioned fresh per incident and destroyed after verification.
  * **Zero Production Access:** The sandbox has no network route to production, no production credentials, and operates only on **synthetic or sanitized data**.
  * **Lifecycle Flow:** Autonomous sandbox testing (no human approval required to test in sandbox) $\rightarrow$ human approves deployment $\rightarrow$ canary rollout with automated rollback.
* **Testing & Incident Dataset Environments (Q2.7):**
  * **Phase 1 (Development & Harness):** Reproducible **synthetic fixtures** modeling the reference scenario (Python app with an injected configuration bug).
  * **Phase 2 (Validation):** Replay **sanitized historical incidents** with PII and secrets scrubbed.
  * **Live Production Incident Testing Excluded:** Early MVP testing against live production incidents is out of scope due to data leakage and safety risks.

```mermaid
flowchart TD
    subgraph Cloud_VM["Single Cloud VM (Platform Host)"]
        subgraph Containers["AI SRE Platform (Docker Containers — Modular Monolith)"]
            Det["Detection"]
            Tri["Triage & Evidence"]
            Fix["Fix Proposal"]
            App["Approval Gate"]
            Aud["Audit Log"]
        end
    end

    subgraph Sandbox_Env["Isolated Ephemeral Sandbox Container"]
        SB["Fresh Container per Incident<br/>(Synthetic/Sanitized Data, Zero Prod Route)"]
    end

    Target["Target Python Web App<br/>(Cloud-Hosted Production)"]

    Fix -->|"Autonomous Sandbox Test"| SB
    SB -->|"Verification Results"| App
    App -->|"Human Deployment Approval"| Target
    style Containers fill:#eff6ff,stroke:#1d4ed8,color:#000
    style Sandbox_Env fill:#fef2f2,stroke:#dc2626,color:#000
```

---

## 2.2 Supported Application Types

*Answers: Q2.2, Q2.6, Q2.10 · Aligns with PRD Reference Scenario & § 1.3*

* **Programming Language & Configuration Support (Q2.2):**
  * **Any Language for Model Reasoning:** Because the underlying foundation model understands any programming language, the platform is not limited to Python for reading code, logs, or diagnosing issues.
  * **Reference Scenario & Sandbox Focus:** The reference scenario and initial deterministic sandbox/test runners target **Python** (e.g., `3.11+`) and allowlisted non-secret configuration formats (**YAML and JSON**), with decoupled execution runners allowing additional language runtimes to be plugged in incrementally (`[Provisional Assumption]`). **Raw `.env` files, credentials, and confidential/secret files are strictly prohibited from agent access.**
  * **Configuration Formats & Drift:** Configuration files and version drift are tracked risks.
* **Platform Application Architecture — Modular Monolith (Q2.10):**
  * Built as a **modular monolith**: a single deployable unit with decoupled internal modules for **detection, triage, fix, approval, and audit** communicating via direct in-process calls (no internal gRPC in the MVP).
  * Distributed microservices are rejected for the MVP because network latency and distributed debugging defeat SRE tooling objectives.
  * The **test sandbox is the only separate, isolated environment**.
  * Microservices decomposition is deferred until multi-team independent scaling is required (`[Provisional Assumption]` that clean internal module interfaces enable future service extraction).
* **Automated Deployment Requirement (Q2.6):**
  * Supports applications deployed via **one automated CI/CD tool and one Git repository** (e.g., GitHub & GitHub Actions).
  * **Manual deployments are strictly out of scope**, as automated correlation of deploy time with error start, commit diffs, config changes, and rollback versions requires structured CI/CD history.

---

## 2.3 Deployment Boundaries

*Answers: Q2.1, Q2.4, Q2.5, Q2.6, Q2.8, Q2.13, Q2.14 · Aligns with PRD § 1.2–1.5*

* **Single Organization, Single Team, Single Application (Q2.1):**
  * MVP scope is strictly **1 organization, 1 engineering team, and 1 target application**.
  * Multi-organization and cross-team deployments are deferred post-MVP.
* **Multi-Tenant Architecture with Strict Tenant Isolation (Q2.13):**
  * The platform supports **multi-tenancy with strict tenant isolation**.
  * **Data & RAG Isolation:** Tenant data, telemetry, and RAG vector stores are **never pooled across organizations**, enforced via `org_id` tagging and strict tenant-isolated storage and access boundaries (`[Provisional Assumption]` that tenant-isolated partitioning prevents cross-tenant leakage).
* **Monitoring Integration Boundary (Q2.4 & PRD § 1.4–1.5):**
  * Integrates with **one existing monitoring tool** used by the target team via **read-only access**; the platform **does not replace existing monitoring**.
  * **Dual Usage:**
    1. Webhook receives the alert and a bounded API pulls logs/metrics for the incident time window to support root-cause diagnosis.
    2. Post-fix baseline verification confirms recovery against an agreed baseline held for an agreed period (the platform may not declare an incident resolved on its own claim alone).
  * Other monitoring platforms are out of scope.
* **Telemetry & Data Access Boundary (Q2.5 & PRD § 1.3–1.4):**
  * Uses a **dedicated read-only service account** for the target app's logs, metrics, and traces, with **least-privilege permission scoping per data source** and queries bounded strictly to the target application and incident time window.
  * **Raw `.env` files, credentials, private keys, and secret stores are strictly prohibited**; **PII and secrets are redacted prior to LLM processing**, and **all telemetry queries are audit-logged**.
  * Self-hosting an LLM does not substitute for data access controls or PII sanitization.
  * **Incomplete Telemetry Behavior (PRD § 1.4 UC5):** When telemetry is incomplete, the platform explicitly states that it cannot establish a root cause, lists what is missing, reports its confidence level, and requests the missing information rather than guessing.
* **CI/CD & Source Code Access Boundary (Q2.6):**
  * Investigation is **strictly read-only** (correlating deploy timestamps, commit diffs, sanitized non-secret config diffs, and rollback versions). Raw `.env` files and secret values are never exposed; sensitive key changes appear only as redacted key-change metadata.
  * Write access is restricted solely to creating **draft PRs / sandbox branches** for proposed fixes.
* **Human-in-the-Loop Approval & Deployment Boundary (Q2.14 & PRD § 1.3–1.5):**
  * **Autonomous Sandbox Testing:** Proposing and testing fixes in the isolated sandbox runs autonomously with no human approval gate required.
  * **Mandatory Production Deployment Gate:** The AI is strictly forbidden from merging or deploying to production directly. Human authorization is required before production deployment and code merge.
  * **Risk-Scaled Post-Sandbox Approver Accountability (PRD § 4 & § 5):** Continuous babysitting and the minor-reversible bypass are retired; all fixes pass autonomous Agent Incident Sandbox validation first, then enter a single post-sandbox human gate (**Approve / Revise / Reject**) with authority scaled by risk, coverage, and reversibility (senior engineer / named risk-owner for irreversible or high-risk changes). Assisted Mode stops after diagnosis/fix proposal for manual human execution.
  * **AI-Executed Gradual Rollout & Pre-Authorized Auto-Rollback (Q2.14 & PRD § 5):** Once approved by a human, deployment is executed by the AI as a gradual/canary rollout; if post-deploy metrics decay, **automated rollback is pre-authorized** (no waiting for human re-approval) and re-opens investigation.
* **User Interfaces & Approval Gate UX (Q2.8):**
  * Core **HTTP API** + **lightweight single-page Web UI**.
  * Web UI displays: **incident timeline, root-cause evidence, human approval action buttons, recovery status, and audit log**.
  * **CLI is optional (`"may use"`)**, not a mandatory MVP deliverable.
  * **UI Fallback Ladder:** `Single-page Web UI` $\rightarrow$ `Minimal static status viewer` $\rightarrow$ `API-only`.

```mermaid
flowchart TD
    subgraph Instance_1["Single-Tenant Instance (MVP Scope: 1 Org / 1 Team / 1 App)"]
        WebUI["HTTP API + Single-Page Web UI<br/>(Timeline, Evidence, Approval Buttons, Recovery, Audit)"]
        Plat["AI SRE Platform<br/>(org_id Tagged, Isolated Data & RAG Store)"]
        Mon["1 Existing Monitoring Tool<br/>(Read-Only: Alert Intake + Diagnosis + Baseline Verification)"]
        Git["1 Git Repo & 1 Automated CI/CD<br/>(Read-Only Triage + Draft PR / Sandbox Branch Only)"]
        SB["Ephemeral Sandbox<br/>(Autonomous Test)"]
        Prod["Production Target App"]

        WebUI <--> Plat
        Mon -->|"Alert Webhook + Bounded Queries"| Plat
        Plat -->|"Read-Only Commits/Deploys + Draft PR"| Git
        Plat -->|"Autonomous Fix Test"| SB
        SB -->|"Test Results"| WebUI
        WebUI -->|"Human Deploy Approval"| Plat
        Plat -->|"Canary Deploy + Rollback Ready"| Prod
        Mon -->|"Baseline Verification"| Plat
    end
```

---

## 2.4 Budget Constraints

*Answers: Q2.12, Q2.15, Q2.16, Q2.17, Q2.18 · Aligns with PRD § 1.6*

* **Zero Owned GPU Hardware (Q2.12):**
  * **No owned physical GPU infrastructure** for the MVP; rely on **pay-per-use external model APIs**.
  * If strict compliance forbids cloud APIs, **rent cloud GPUs on-demand** (e.g., AWS/Lambda) before purchasing physical hardware.
  * Physical hardware ownership is revisited only with sustained high request saturation and verified CapEx savings (`[Provisional Assumption]` that pay-per-use API costs remain negligible during 6-month single-app testing).
* **Monthly Infrastructure Spending Cap (Q2.15):**
  * Management sets a **monthly spending cap** with threshold alerts at **30%, 50%, and 80%**.
  * **At 100% Budget:** The platform does not go silent; it continues receiving alerts and collecting raw evidence, but **pauses expensive LLM reasoning and new sandbox creation** until human override.
  * Automated TTL teardown is enforced on all sandboxes to prevent idle billing, and monitoring API egress queries are capped.
* **Per-Incident Model Expenditure Freeze & Human Benchmark (Q2.16 & PRD § 1.6):**
  * **Core Benchmark:** The platform **must take less time and cost less money than a human engineer** handling the same incident (supporting PRD measurable outcomes across Time, Cost, and Resources).
  * **Per-Incident Complete Freeze:** If an incident hits the per-incident token/cost limit, the investigation **completely freezes**.
  * **Human Authority:** The on-call engineer receives an immediate notification and decides whether to **keep it frozen** or **authorize an unfreeze/continuation**.
  * Exact numerical cost baselines will be measured and established later based on target business metrics; rule-based alert pre-filtering drops sufficient noise to protect model budget (`[Provisional Assumption]`).
* **Concurrent Incident Capacity & Alert Deduplication (Q2.17):**
  * Sized for a baseline capacity of **3 concurrent active investigations** (`[Provisional Assumption]` that 3 slots satisfy MVP load without exceeding model rate limits).
  * **Alert Grouping / Deduplication:** Multiple alerts triggered by the same deployment or time window are consolidated into a single incident to prevent model thrashing.
  * **Overflow Handling:** Additional incidents enter a priority queue, and an immediate notification is sent to human engineers.
* **Investigation Time Limits & Timeout Handover (Q2.18):**
  * **Core Benchmark:** Investigation duration is bounded to **beat the human engineer baseline time** for incident diagnosis.
  * **Staged Execution Limits:**
    1. **Initial Evidence Digest:** Produced within **< 2 minutes** (aligned with PRD UC1 fast consolidated summary).
    2. **Total Active Reasoning Ceiling:** Capped at **15 minutes** of active reasoning time (excluding `WaitingForProvider` pauses while polling an unavailable monitoring provider at \$0 LLM cost; `[Provisional Assumption]` that 15 minutes provides sufficient time for model inference and sandbox regression tests).
  * **Graceful Timeout Handover:** If the timeout expires, the platform escalates to a human engineer with **all evidence gathered so far, unresolved hypotheses, and confidence level**.

```mermaid
flowchart TD
    A["Alert Received"] --> B["Rule-Based Pre-Filter & Deduplication<br/>(Group by Deployment / Time Window)"]
    B --> C{"Monthly Cap < 100%?"}
    C -- "At 100%" --> D["Continue Alert Intake & Raw Evidence<br/>Pause LLM Reasoning & New Sandboxes"]
    C -- "Below 100%" --> E{"Concurrency < 3?"}
    E -- "At Capacity" --> F["Priority Queue + Notify Human Engineers"]
    E -- "Slot Free" --> G["Run Investigation<br/>(Digest < 2m, Total Ceiling 15m)"]
    G --> H{"Per-Incident Spend Limit Hit?"}
    H -- "Yes" --> I["Complete Freeze + Notify On-Call<br/>(Keep Frozen or Unfreeze)"]
    H -- "No" --> J{"15m Timeout Expired?"}
    J -- "Yes" --> K["Handover: Partial Evidence, Hypotheses & Confidence"]
    J -- "No" --> L["Complete Diagnosis & Sandbox Verification"]
    style D fill:#fee2e2,stroke:#b91c1c,color:#000
    style I fill:#fee2e2,stroke:#b91c1c,color:#000
    style K fill:#fef3c7,stroke:#b45309,color:#000
    style L fill:#dcfce7,stroke:#15803d,color:#000
```

---

## 2.5 Provider Assumptions

*Answers: Q2.4, Q2.5, Q2.6, Q2.11, Q2.19 · Aligns with PRD § 1.3–1.4 & Assumptions Carried Forward*

* **Foundation Model Provider & Connector Abstraction (Q2.11):**
  * **No custom model training or fine-tuning** in the MVP.
  * Integrates an **existing general-purpose LLM via an abstracted, swappable connector**.
  * Domain context is provided via **prompt engineering and RAG (runbooks and past incident context)** (`[Provisional Assumption]` that existing foundation models with RAG achieve acceptable diagnostic accuracy without custom weights).
  * If target organization privacy policy forbids external LLM APIs, an existing **open-source model (e.g., Llama)** can be self-hosted on **rented cloud GPUs** (local self-hosted LLMs on private infrastructure remain out of scope per Q2.3).
* **Model Provider Availability & Failover (Q2.19):**
  * **Failover Sequence:** 3 bounded retries with exponential backoff $\rightarrow$ trip circuit breaker $\rightarrow$ seamlessly switch to an approved secondary model provider (e.g., **Anthropic $\longleftrightarrow$ OpenAI**; `[Provisional Assumption]` that secondary provider achieves compatible reasoning quality).
  * **Never Fail Silently:** If all model providers fail, an urgent notification alerts human engineers that automated reasoning is unavailable.
  * **Continuous Telemetry:** Raw log, metric, and deployment evidence collection continues running uninterrupted regardless of LLM status.
* **Monitoring Provider Assumptions (Q2.4 & Q2.5):**
  * Target team's monitoring tool provides webhook alert dispatch and sufficient read-only API access for bounded time-window queries (logs, metrics, traces) covering both root-cause diagnosis and post-fix baseline verification, within acceptable API rate/cost limits and retention policies (`[Provisional Assumption]`).
  * Organization grants scoped read-only telemetry access via a dedicated service account (`[Provisional Assumption]`).
* **CI/CD & Git Provider Assumptions (Q2.6):**
  * Target automated CI/CD tool and Git repository (e.g., GitHub & GitHub Actions) provide deployment logs granular enough to isolate specific versions, commit diffs, config changes, and rollback targets, plus API support for sandbox branches and draft PRs (`[Provisional Assumption]`).
* **Organizational Readiness Assumptions (Carried Forward from PRD):**
  * A named point of contact (with backup/escalation) exists per service who can approve production changes (`[Provisional Assumption]`).
  * Monitoring and logging exist for all target components, though completeness is not guaranteed (`[Provisional Assumption]`).
  * Existing incident history is relevant to RAG/validation, though it may be incomplete or only partially cover new issue types (`[Provisional Assumption]`).

```mermaid
flowchart TD
    Call["LLM Request via Abstracted Connector"] --> Pri["Primary Provider API<br/>(e.g. Anthropic / OpenAI)"]
    Pri --> Ok1{"Success?"}
    Ok1 -- "Yes" --> Done["Return Reasoning"]
    Ok1 -- "No" --> Ret["Up to 3 Bounded Retries<br/>(Exponential Backoff)"]
    Ret --> Ok2{"Retry Succeeded?"}
    Ok2 -- "Yes" --> Done
    Ok2 -- "No" --> CB["Trip Circuit Breaker"]
    CB --> Sec["Switch to Secondary Provider<br/>(e.g. OpenAI / Anthropic)"]
    Sec --> Ok3{"Secondary Succeeded?"}
    Ok3 -- "Yes" --> Done
    Ok3 -- "No" --> Fail["Urgent Alert to Human Engineers:<br/>Automated Reasoning Unavailable"]
    Fail --> Raw["Continue Raw Log, Metric & Deploy Collection"]
```

---

## 2.6 Explicit Non-Goals

*Answers: Q2.1–Q2.14 · Aligns with PRD § 1.6–1.7*

1. **No multi-organization or cross-team MVP deployment (Q2.1):** Multi-org and cross-team workflows are deferred post-MVP.
2. **No cross-tenant data or RAG pooling (Q2.13):** Multi-tenancy is supported only with strict tenant isolation (`org_id` partitioning); pooled/shared data or RAG vector stores across organizations are prohibited.
3. **No non-Python deterministic sandbox runners in initial reference build (Q2.2):** While the LLM can read and reason about any language, initial deterministic sandbox execution is scoped to Python (`3.11+`) and allowlisted non-secret configs (YAML, JSON); raw `.env` and confidential/secret files are strictly prohibited.
4. **No private infrastructure or local self-hosted LLMs (Q2.3):** MVP is strictly cloud-hosted.
5. **No replacing existing monitoring or integrating multiple monitoring tools (Q2.4):** Integrates read-only with one existing monitoring tool.
6. **No manual deployments (Q2.6):** Only automated CI/CD deployments are in scope.
7. **No live production incident testing in early MVP (Q2.7):** Development and validation use synthetic fixtures (Phase 1) and sanitized historical replays (Phase 2).
8. **No mandatory CLI or complex analytics dashboards (Q2.8):** Core HTTP API + lightweight single-page Web UI; CLI is optional (`"may use"`).
9. **No Kubernetes for hosting the platform (Q2.9):** Platform runs as Docker containers on a single cloud VM.
10. **No distributed microservices for platform core (Q2.10):** Built as a modular monolith; only the test sandbox is isolated.
11. **No custom model training or fine-tuning (Q2.11):** Uses existing foundation models with prompt engineering and RAG.
12. **No owned physical GPU infrastructure (Q2.12):** Relies on pay-per-use APIs, with on-demand cloud GPU rental as the compliance stepping stone.
13. **No autonomous production merges/deployments and no unverified closure (Q2.14 & PRD § 1.7):** AI never merges or deploys to production without human approval, and never treats its own claim alone as proof of resolution.
14. **No full-depth coverage at every stage in the first build (PRD § 1.6–1.7):** MVP prioritizes a thin working slice across the full lifecycle over depth in any single stage.

---

## 2.7 Unresolved Dependencies, Assumptions & Decisions

*Answers: Q2.1–Q2.20 · Aligns with PRD § 1.6 Open Item & Assumptions Carried Forward*

### Fixed Requirements vs. Provisional Assumptions Governance (Q2.20)

A formal **Requirements & Assumptions Register** separates non-negotiable safety/compliance guardrails from working hypotheses:

* **Fixed Requirements (Non-Negotiable Guardrails — Checked Continuously in CI Test Suites):**
  * Human-in-the-loop approval gate before production deployment and code merge (reconciling Q2.20 summary phrasing *"gates for fix and deploy"* with Q2.14 and PRD § 1.5: fix testing in the sandbox is autonomous; production deployment and merge are strictly human-gated).
  * Isolated ephemeral sandboxes (zero production network route, zero production credentials, synthetic/sanitized data).
  * Read-only telemetry and source investigation (writes limited strictly to sandbox branches / draft PRs).
  * Automated rollback readiness and independent recovery verification against an agreed baseline (PRD § 1.5).
  * PII/secrets sanitization prior to LLM processing and audit logging of telemetry queries (Q2.5).
* **Provisional Assumptions (Working Hypotheses):**
  * Operational and technical assumptions (e.g., Python `3.11+`, 3 concurrent incidents, 15-minute ceiling). Each must carry an assigned owner, a concrete validation condition, and a milestone deadline before production release.

### Open Unknowns & Provisional Assumptions Register (Layer 2 Conversation Log)

All 20 entries below come directly from the Layer 2 Conversation Log (`Open Unknowns & Owner` column). Because the log currently records owners as `*Unassigned*`, assigning named owners and milestone dates before production release remains an open action.

| Question | Open Unknown | Provisional Assumption | Status | Owner | Validation Condition | Milestone Deadline |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Q2.1** | Cross-org requirement variance. | Clean configuration avoids rewrites when expanding past 1 org / 1 team / 1 app. | `Provisional` | *Unassigned* | Review configuration isolation against multi-team requirements prior to post-MVP expansion. | *TBD — before production release* |
| **Q2.2** | Exact Python version of target app. | Decoupled execution runners make adding languages incremental. | `Provisional` | *Unassigned* | Inspect target application repository and confirm Python version family and runner isolation. | *TBD — before production release* |
| **Q2.3** | Customer policy on sending logs/code to cloud LLMs. | Decoupled hosting & LLM provider abstraction allows private migration later. | `Provisional` | *Unassigned* | Obtain target organization policy decision on cloud LLM data transmission and verify connector swap. | *TBD — before production release* |
| **Q2.4** | Target team's exact monitoring tool, API rate/cost limits, retention policy. | Target monitoring tool provides sufficient read-only API access for diagnosis & baseline verification. | `Provisional` | *Unassigned* | Confirm target monitoring tool API capabilities, rate limits, and retention via read-only test queries. | *TBD — before production release* |
| **Q2.5** | IAM approval timeline; sensitive data in logs. | Organization grants scoped read-only telemetry access. | `Provisional` | *Unassigned* | Complete IAM approval for dedicated read-only service account and validate PII/secrets sanitization on sample logs. | *TBD — before production release* |
| **Q2.6** | Where target app configs/secrets are hosted (Git vs. env vars/secret manager). | Target team's deployment logs are granular enough to isolate specific versions and changes. | `Provisional` | *Unassigned* | Inspect target CI/CD logs and config storage to verify version, diff, and rollback correlation. | *TBD — before production release* |
| **Q2.7** | Availability of historical sanitized incident logs from target team. | Synthetic fixtures accurately simulate real noise, partial logs, and metric baselines. | `Provisional` | *Unassigned* | Compare synthetic fixture runs against available sanitized historical incident replays. | *TBD — before production release* |
| **Q2.8** | UI development bandwidth in team. | Stakeholders will accept a clean operational single-page UI over complex analytics. | `Provisional` | *Unassigned* | Confirm UI scope (or fallback ladder step) with stakeholders and engineering team capacity. | *TBD — before production release* |
| **Q2.9** | Whether target application runs on Kubernetes. | Single VM container setup handles MVP incident volume. | `Provisional` | *Unassigned* | Confirm target app hosting and benchmark single-VM Docker container setup under MVP load. | *TBD — before production release* |
| **Q2.10** | Long-term platform roadmap and component scaling variance. | Clean internal module interfaces enable seamless future service extraction. | `Provisional` | *Unassigned* | Review internal module boundaries (detection, triage, fix, approval, audit) for coupling. | *TBD — before production release* |
| **Q2.11** | Target org's data privacy mandate regarding external LLM APIs. | Existing foundation models with RAG achieve acceptable diagnostic accuracy without custom weights. | `Provisional` | *Unassigned* | Confirm org privacy mandate and benchmark foundation model + RAG accuracy on reference scenario fixtures. | *TBD — before production release* |
| **Q2.12** | Target org's data compliance constraints regarding cloud APIs. | Pay-per-use API costs remain negligible during 6-month single-app testing. | `Provisional` | *Unassigned* | Verify compliance rules and track projected token/API spend during testing against budget cap. | *TBD — before production release* |
| **Q2.13** | Long-term SaaS tenancy model (dedicated VPCs vs. logical row-level multi-tenancy). | Single-tenant deployments eliminate cross-tenant data leakage risks. | `Provisional` | *Unassigned* | Verify isolated per-instance deployment, `org_id` tagging, and non-pooled RAG stores. | *TBD — before production release* |
| **Q2.14** | Availability of representative staging/sandbox environments in the target team. | Ephemeral Docker sandbox accurately mirrors target production runtime. | `Provisional` | *Unassigned* | Reproduce reference scenario HTTP 500 config bug inside an ephemeral Docker sandbox container. | *TBD — before production release* |
| **Q2.15** | Exact dollar budget allocation per component. | Component cost estimates accurately reflect real usage patterns. | `Provisional` | *Unassigned* | Set monthly cap values with management and validate 30/50/80/100% alert/pause behavior. | *TBD — before production release* |
| **Q2.16** | Target team's baseline cost per incident (engineer hourly rate $\times$ MTTR). | Rule-based alert pre-filtering drops sufficient noise to protect model budget. | `Provisional` | *Unassigned* | Measure target team baseline incident cost and validate noise-filtering rate on sample alerts. | *TBD — before production release* |
| **Q2.17** | Historical peak concurrent incident frequency of target application. | 3 concurrent incident slots satisfy MVP load without exceeding model rate limits. | `Provisional` | *Unassigned* | Review target app's historical concurrent incident frequency and test deduplication/overflow queueing. | *TBD — before production release* |
| **Q2.18** | Historical human baseline time across incident types in target team. | 15 minutes provides sufficient time for model inference and sandbox regression tests. | `Provisional` | *Unassigned* | Measure target team's historical human diagnosis time and benchmark end-to-end investigation duration. | *TBD — before production release* |
| **Q2.19** | Pre-approved secondary model provider and API credential provisioning. | Secondary provider achieves compatible reasoning quality on diagnostic prompts. | `Provisional` | *Unassigned* | Provision secondary provider credentials and pass diagnostic prompt parity + failover testing. | *TBD — before production release* |
| **Q2.20** | Formal stakeholder sign-off date for initial PRD fixed requirements. | Explicit tracking prevents unvalidated assumptions from masquerading as system constraints. | `Provisional` | *Unassigned* | Set formal PRD fixed-requirement sign-off date and maintain this register with named owners. | *TBD — before production release* |

### Additional Assumptions & Open Items Carried Forward from PRD (Artifact 1)

| Source in PRD | Open Item / Assumption | Status | Owner | Validation Condition |
| :--- | :--- | :--- | :--- | :--- |
| **PRD § 1.6** | Exact initial estimate numbers and management's bar for "worth investing in" (ROI / Time / Cost / Resources). | `Open` | *Unassigned* | Align with engineering management on baseline metrics and investment threshold. |
| **PRD Assumptions** | Existing incident history is relevant but may be incomplete or only partially cover "new" issue types. | `Provisional` | *Unassigned* | Check completeness/quality of historical data once a real data source is available. |
| **PRD Assumptions** | A named point of contact exists per application/service who can approve production changes. | `Provisional` | *Unassigned* | Confirm org chart / on-call tooling for the target organization. |
| **PRD Assumptions** | The team has the technical capability to deliver the MVP within the 6-month/budget window. | `Provisional` | *Unassigned* | Revisit once scope and technical design are evaluated against team capacity. |
| **PRD Assumptions** | Monitoring and logging exist for all components, though completeness is not guaranteed. | `Provisional` | *Unassigned* | Confirm telemetry coverage across target application components. |

### Where Claude, ChatGPT, and Team Input Differed (and Resolutions)

1. **Q2.3 — Cloud vs. Private Infrastructure:** Claude recommended picking **Cloud only** for speed and demo readiness; ChatGPT recommended picking **one** based on the customer. **Resolution:** Selected a **Cloud-hosted MVP** monitoring one cloud-hosted Python app, placing private infrastructure and local self-hosted LLMs out of scope while keeping hosting and LLM abstractions decoupled.
2. **Q2.8 — User Interfaces & CLI Role:** Both agents recommended Backend + HTTP API first with a simple single-page dashboard; Claude flagged that the dashboard must host approval gates and added a fallback ladder (`Web UI -> Minimal static status viewer -> API-only`); **User Edit** established that the **CLI is an optional `"may use"`** convenience for engineers rather than a required deliverable.
3. **Q2.11 & Q2.12 — Model Hosting & GPU Path:** Claude differentiated custom training vs. fine-tuning vs. self-hosting an open-source model, and introduced **renting cloud GPUs on-demand** as the stepping stone before purchasing physical hardware if compliance forbids external APIs. **Resolution:** Adopted pay-per-use external LLM APIs with RAG first, rented cloud GPUs for open-weights models only if required by compliance, and zero owned physical GPUs.
4. **Q2.13 — Multi-Tenancy vs. Multi-Instance:** **User Clarity** distinguished **multi-instance (isolated servers)** from shared-cluster multi-tenancy; combined with Claude's `org_id` tagging recommendation, the team mandated strict single-tenant multi-instance isolation with zero pooling of data or RAG vector stores.
5. **Q2.14 / Q2.1 / Q2.20 — Approval Gate Consistency:** Claude flagged PRD gate/state inconsistencies in Q2.1 and explicitly tied the disposable sandbox in Q2.14 to the **single deployment approval gate** (autonomous sandbox testing $\rightarrow$ human deployment approval $\rightarrow$ canary rollout $\rightarrow$ automated rollback). Q2.20's summary phrase (*"gates for fix and deploy"*) is reconciled to match this model: autonomous sandbox fix testing, single human gate before production deploy/merge.
6. **Q2.16 & Q2.18 — Time & Cost Benchmarks:** **User Input** anchored both model expenditure and investigation duration directly to **beating the human engineer baseline on time and cost**, added a **complete freeze** on per-incident spend with **on-call engineer unfreeze authority**, and deferred exact numerical cost margins until target business metrics are measured.

---

## 2.8 Traceability Matrix (Layer 2 Conversation Log $\rightarrow$ Artifact 2)

| Question | Layer 2 Log Artifact Section | Artifact 2 Section(s) | Approved Decision Summary |
| :--- | :--- | :--- | :--- |
| **Q2.1** | § 2.1 Deployment Scope | § 2.3, § 2.6, § 2.7 | 1 org, 1 engineering team, 1 target application; multi-org & cross-team deferred post-MVP. |
| **Q2.2** | § 2.2 Programming Languages | § 2.2, § 2.6, § 2.7 | Any language for LLM reasoning; initial deterministic sandbox/test runners scoped to Python (`3.11+`) + YAML/JSON/`.env`. |
| **Q2.3** | § 2.3 Deployment Environments | § 2.1, § 2.6, § 2.7 | Cloud-hosted MVP only; private infrastructure & local self-hosted LLMs out of scope. |
| **Q2.4** | § 2.4 Monitoring Integrations | § 2.3, § 2.5, § 2.6, § 2.7 | 1 existing monitoring tool (read-only, does not replace monitoring); dual use for diagnosis & baseline verification. |
| **Q2.5** | § 2.5 Telemetry & Data Access | § 2.3, § 2.5, § 2.7 | Dedicated read-only service account; least-privilege scoping; PII/secrets sanitized; all queries audit-logged. |
| **Q2.6** | § 2.6 CI/CD & Code Repository Access | § 2.2, § 2.3, § 2.5, § 2.6, § 2.7 | 1 automated CI/CD tool & 1 Git repo; read-only triage; manual deploys out of scope; writes limited to draft PRs / sandbox branches. |
| **Q2.7** | § 2.7 Testing & Incident Datasets | § 2.1, § 2.6, § 2.7 | Phase 1 synthetic fixtures; Phase 2 sanitized historical replays; live production testing out of scope for early MVP. |
| **Q2.8** | § 2.8 User Interfaces & Approval Gate UX | § 2.3, § 2.6, § 2.7 | Core HTTP API + lightweight single-page Web UI (with fallback ladder); CLI optional (`"may use"`). |
| **Q2.9** | § 2.9 Platform Infrastructure & Containerization | § 2.1, § 2.6, § 2.7 | Kubernetes strictly out of scope for platform hosting; Docker containers on single cloud VM + revisit triggers. |
| **Q2.10** | § 2.10 Application Architecture | § 2.2, § 2.6, § 2.7 | Modular monolith (detection, triage, fix, approval, audit); test sandbox is only separate isolated environment. |
| **Q2.11** | § 2.11 AI Model Architecture & Sourcing | § 2.5, § 2.6, § 2.7 | No custom training/fine-tuning; swappable LLM connector + prompt engineering/RAG; open-weights fallback if privacy requires. |
| **Q2.12** | § 2.12 Hardware & Compute Infrastructure | § 2.4, § 2.6, § 2.7 | Zero owned GPUs; pay-per-use APIs first; rent cloud GPUs on-demand before purchasing physical hardware. |
| **Q2.13** | § 2.13 Tenancy & Enterprise Isolation | § 2.3, § 2.6, § 2.7 | Multi-tenant with strict tenant isolation (`org_id` tagging); never pool data or RAG vector stores across organizations. |
| **Q2.14** | § 2.14 Sandbox Execution & Safety Guardrails | § 2.1, § 2.3, § 2.6, § 2.7 | Ephemeral isolated sandbox (zero prod route/creds); autonomous sandbox test $\rightarrow$ human deploy approval $\rightarrow$ canary + rollback. |
| **Q2.15** | § 2.15 Infrastructure Cost Guardrails | § 2.4, § 2.7 | Monthly spending cap with 30/50/80% alerts; pause LLM/sandbox at 100% while keeping alert intake alive; sandbox TTL + capped egress. |
| **Q2.16** | § 2.16 Incident Expenditure Limits | § 2.4, § 2.7 | Must beat human engineer on time & cost; complete freeze at per-incident limit with on-call unfreeze authority. |
| **Q2.17** | § 2.17 Concurrency & Alert Storm Management | § 2.4, § 2.7 | Baseline 3 concurrent active investigations; deploy/time-window deduplication; overflow priority queue + human notification. |
| **Q2.18** | § 2.18 Investigation Timeouts & Human Escalation | § 2.4, § 2.7 | Must beat human baseline time; `< 2 min` digest, `15 min` total ceiling (provisional); graceful handover with evidence, hypotheses, confidence. |
| **Q2.19** | § 2.19 Provider Redundancy & Fault Tolerance | § 2.5, § 2.7 | 3 bounded retries with exponential backoff $\rightarrow$ circuit breaker $\rightarrow$ secondary provider failover; never fail silent; continuous telemetry. |
| **Q2.20** | § 2.20 Requirements & Assumptions Governance | § 2.7 | Formal register distinguishing CI-checked fixed guardrails from owned, testable provisional assumptions with deadlines. |

---

## Status & Open Sign-Off Actions

* **Completed:** All 7 required Scope & Constraints sections (`2.1`–`2.7`), all 20 Layer 2 Conversation Log questions (`Q2.1`–`Q2.20`), PRD alignment, and agent/user disagreement resolutions are documented.
* **Outstanding before final team sign-off:**
  * [ ] Assign named owners and milestone deadlines to all `*Unassigned*` provisional assumptions in `§ 2.7` (and update `Owner` in the Layer 2 Conversation Log).
  * [ ] Get team sign-off on Artifact 2.

**Reviewed by:** _____________________ **Date:** _____________________
