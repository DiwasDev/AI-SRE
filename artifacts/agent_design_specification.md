# AI SRE Platform — Artifact 9: Agent Design Specification

**Layer 9 — Agent Architecture and Engineering Reasoning** · Built from [Artifact 3: SRE Fundamentals](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/sre_fundamentals.md), [Artifact 7: Data & Interface Specification](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/data_and_interface_specification.md), and [Artifact 8: Workflow Specification](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/WORKFLOW%20SPECIFICATION.md) · *Compiled from [Layer 9 Conversation Log](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/conversation%20log/layer_9_conversation_log.md) · Revisit items tracked in [Layer 9 Revisit Notes](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/revisit/layer_9_revisit_notes.md).*

---

## Executive Summary & Deliverable Traceability

A plain LLM is stateless, non-deterministic, and untrusted—it generates candidate text, not verified engineering truth. Layer 9 defines how the AI SRE platform turns API-hosted LLM calls (**Anthropic Claude** primary + **OpenAI GPT-4o** failover via `Model Gateway`) into a **bounded, auditable, evidence-grounded engineering agent** inside the `worker` process while keeping authorization, policy, and production writes (`executor`) strictly outside agent control.

```mermaid
flowchart LR
    A3["Artifact 3: SRE Fundamentals<br/>(7-Step Order, Causal Rules, Fallbacks)"] --> A9["Artifact 9: Agent Design Spec<br/>(Coordinator, Skills, Contracts, Tools, Critic, Eval)"]
    A7["Artifact 7: Data & Interface Spec<br/>(Pydantic v2, 24 Tables, model_attempts)"] --> A9
    A8["Artifact 8: Workflow Spec<br/>(Temporal Activities, Caps, Reconciliation)"] --> A9
```

| Deliverable Section | Layer 9 Questions | Primary Focus |
| :--- | :--- | :--- |
| **[§ 9.1 Coordinator](#91-coordinator)** | Q9.1–Q9.4, Q9.7–Q9.12 | Deterministic control loop, state split, policy & credential boundary |
| **[§ 9.2 Skill Definitions](#92-skill-definitions)** | Q9.12–Q9.13, Q9.18 | Deterministic vs. cognitive skills, trusted prompt + Pydantic wrapper |
| **[§ 9.3 Typed Contracts](#93-typed-contracts)** | Q9.5–Q9.6, Q9.14, Q9.37 | Request–Validate–Execute–Return protocol, `Model Gateway` schemas |
| **[§ 9.4 Tool Registry](#94-tool-registry)** | Q9.5, Q9.10, Q9.39–Q9.47 | Deny-by-default registry, 4 risk tiers, injected scope, prompt-injection defense |
| **[§ 9.5 Evidence Schema](#95-evidence-schema)** | Q9.15, Q9.20–Q9.22, Q9.27 | Provenance, `observed_at` vs. `collected_at`, SHA-256 drift, outage resilience |
| **[§ 9.6 Hypothesis Schema](#96-hypothesis-schema)** | Q9.16, Q9.23–Q9.25 | `3 CANDIDATE + 1 OTHER_UNKNOWN`, `FOR/AGAINST` links, active falsification *(REV-9.2)* |
| **[§ 9.7 Diagnosis Schema](#97-diagnosis-schema)** | Q9.17, Q9.26, Q9.28–Q9.29 | Atomic claims, causal checks *(REV-9.3)*, DB ownership & composite FK guard, gate *(REV-9.1)* |
| **[§ 9.8 Critic Schema](#98-critic-schema)** | Q9.30–Q9.32, Q9.34, Q9.36–Q9.37 | 2-stage hybrid review, isolated context, `ACCEPT \| REVISE \| ESCALATE` |
| **[§ 9.9 Revision Policy](#99-revision-policy)** | Q9.33, Q9.35 | `max_critic_revisions = 2`, defect-scoped routing, no-progress stop *(REV-9.2)* |
| **[§ 9.10 Loop Termination Policy](#910-loop-termination-policy)** | Q9.4, Q9.38, Q9.47 | Success criteria vs. deterministic `Inconclusive` stops |
| **[§ 9.11 Agent Evaluation Metrics](#911-agent-evaluation-metrics)** | Q9.48–Q9.53 | Accuracy vs. groundedness, coverage, unsupported claims, escalation, critic lift, efficiency |
| **[§ 9.12 Revisit Later Notes](#912-side-notes--items-to-revisit-later)** | Q9.17, Q9.23, Q9.26, Q9.33 | `REV-9.1` confidence gate, `REV-9.2` hypothesis replacement, `REV-9.3` `±30s` window |

---

## 9.1 Coordinator

*Covers: Q9.1–Q9.4, Q9.7–Q9.12 · Deterministic orchestration separates control flow from untrusted LLM proposals.*

### Architectural Role & Control Split

1. **Macro Orchestration (Temporal `IncidentInvestigationWorkflow`):** Owns durable lifecycle transitions (`Detected` → `Closed`), hard `2h` incident SLA, `1h` approval TTL timers, human Signals, and `rejection_loops < 3`.
2. **Micro Investigation Loop (`InvestigationCoordinator` inside `worker` Activities):** Deterministic Python code that executes **Observe → Hypothesize → Decide → Act → Evaluate**.
3. **LLM as Proposer Only (`Q9.7`):** The API-hosted LLM (`Claude` primary, `GPT-4o` failover via `Model Gateway`, `<= 100k` input tokens, `2m` per-call timeout) never owns loop control, budgets, or write authority. It proposes hypotheses, next checks, diagnoses, and diffs; deterministic code decides every transition.
4. **Externalized State (`Q9.8`):**
   * **Temporal Event History** tracks completed activities, timers, and crash-resume replay (`0` duplicate LLM calls).
   * **PostgreSQL + `ArtifactStorage`** tracks `incidents`, `evidence_records`, `hypotheses`, `diagnoses`, `patches`, `approvals`, `incident_budgets`, and `model_attempts` (passing lightweight IDs across activities via the **Claim-Check pattern**).
5. **Policy & Credential Separation (`Q9.9`, `Q9.19`, `ADR-08`):** `worker` holds **zero production deploy credentials** and zero SQL/shell access. Production execution lives exclusively in `executor` (`AI Deployment Executor`) behind the human gate + SHA-256 `H_0` check.

```mermaid
flowchart TB
    WF["Temporal: IncidentInvestigationWorkflow<br/>(2h Deadline, Signals, Activity Checkpoints)"] --> CO["InvestigationCoordinator (Deterministic worker Code)<br/>(Owns Loop, Budgets, Schemas, Tool Ledger, Stop Rules)"]

    CO -->|"1. Cheapest-first fetch"| EC["Evidence Collector (Read-Only Adapters)"]
    EC -->|"evidence_ids[] + metadata"| PG[("PostgreSQL + ArtifactStorage")]
    CO -->|"2. Curated context + tool schemas"| MG["Model Gateway (Claude 3x -> GPT-4o 2x)<br/>(Redact Secrets, $20 / 500k / 50 Cap)"]
    MG -->|"Proposer JSON"| CO
    CO -->|"3. Validated Zone 1/2 call"| HAR["Execution Harness (Allow-List + Scope)"]
    HAR -->|"UNTRUSTED_EXTERNAL_DATA"| CO
    CO -->|"4. Gate + Critic + Sandbox"| SB["4-Step Docker Sandbox (Zone 2)"]
    SB -.->|"Human Gate (H_0 + 1h TTL)"| EX["executor (Zone 3 Prod Only)"]
```

---

## 9.2 Skill Definitions

*Covers: Q9.12–Q9.13, Q9.18 · Capabilities are split whenever jobs, risk tiers, or validation rules differ.*

A Markdown skill file alone is only soft instruction text—it cannot guarantee valid JSON or block unsafe tools. Every capability in the agent runtime is packaged as a **Skill Unit** pairing a trusted, Git-versioned prompt (for cognitive skills) with a **deterministic Python wrapper** enforcing Pydantic schemas, tool subsets, and limits.

| Skill ID | Kind | Purpose | Allowed Tools | Output Contract |
| :--- | :--- | :--- | :--- | :--- |
| **`CollectEvidenceSkill`** | Deterministic Code | Cheapest-first telemetry retrieval (`ROUND_1 <= 60s`, `ROUND_2 <= 3m`, `VERIFICATION`) + gap recording | Zone 1 Read-Only Adapters (`TelemetryPort`, `GitPort`, `CICDPort`) + BM25 `RunbookLookup` | `EvidenceBatchRef` + immutable `evidence_records` |
| **`HypothesisSkill`** | Cognitive LLM + Wrapper | Generate/update up to `3 CANDIDATE + 1 OTHER_UNKNOWN` hypotheses + `next_differentiating_check` | None (operates on curated DB evidence slice) | `HypothesisSetOutput` |
| **`DiagnosisSkill`** | Cognitive LLM + Wrapper | Weigh `FOR`/`AGAINST` evidence, reject rivals, emit atomic claims + evidence IDs | None | `DiagnosisProposalOutput` |
| **`DeterministicVerifySkill`** | Deterministic Code | Verify DB `evidence_id` existence, `incident_id` match, `AGAINST` flags, causal/symbol rules | PostgreSQL read-only query | `DeterministicGateResult` |
| **`CriticSkill`** | Cognitive LLM + Wrapper *(Isolated)* | Fresh-context audit of claims vs. evidence (`0` prior CoT); optionally cross-provider (`GPT-4o` on `Claude`) | None *(Tool-free; returns `EvidenceRequest` to Coordinator)* | `CriticVerdictOutput` (`ACCEPT \| REVISE \| ESCALATE`) |
| **`PatchSkill`** | Cognitive LLM + Wrapper | Formulate minimal canonical `unified_diff` + `rollback_spec` from accepted diagnosis | Read-only repo file slice (scoped to service) | `PatchPackageOutput` |
| **`SandboxVerifySkill`** | Deterministic Code | Execute 4-step reproduction & test suite in secret-free ephemeral Docker (`30m` TTL) | Docker Sandbox Runner (`Zone 2`) | `SandboxResult` (`PASSED \| FAILED \| TIMEOUT`) |

> [!IMPORTANT]
> **Trust Rule for Skill Files:** All cognitive skill prompt files are **immutable, Git-versioned platform assets**. They are never loaded from target application repositories, tickets, or logs.

---

## 9.3 Typed Contracts

*Covers: Q9.5–Q9.6, Q9.14, Q9.37 · Every model interaction follows Request → Validate → Execute → Return.*

```mermaid
sequenceDiagram
    autonumber
    participant CO as Coordinator / Model Gateway
    participant LLM as Claude / GPT-4o (Untrusted)
    participant H as Execution Harness (Pydantic)
    participant AD as Zone 1 Adapter

    CO->>LLM: System Skill + Curated Evidence + Allowed Tool Schemas
    LLM-->>CO: JSON ToolCallIntent (tool_call_id, tool_name, arguments)
    CO->>H: Validate Pydantic InputSchema + Phase + Service Scope + Budget
    alt Invalid Schema or Disallowed
        H-->>CO: Reject fail-closed (feed validation_error within 3+2 retry cap)
    else Valid
        H->>AD: Run scoped read with platform credentials
        AD-->>H: Raw output
        H->>H: Save evidence_records, mask secrets, wrap UNTRUSTED_EXTERNAL_DATA
        H-->>CO: ToolResultEnvelope (tool_call_id, status, payload/error)
    end
```

### Canonical Pydantic v2 Interaction Contracts

```python
from datetime import datetime
from typing import Any, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


class ToolCallIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_call_id: str = Field(min_length=1, max_length=128)
    tool_name: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any]


class ToolResultEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_call_id: str
    tool_name: str
    status: Literal["SUCCEEDED", "REJECTED_VALIDATION", "REJECTED_POLICY", "CACHED", "TIMEOUT", "UNAVAILABLE"]
    evidence_ids: list[UUID] = Field(default_factory=list)
    truncated: bool = False
    next_cursor: str | None = None
    untrusted_payload_text: str | None = None  # Always wrapped in UNTRUSTED_EXTERNAL_DATA
    error_message: str | None = None


class ModelCallAuditTag(BaseModel):
    """Aligns with model_attempts + artifacts logging for audit, replay, and future fine-tuning."""
    incident_id: UUID
    logical_call_id: UUID
    step_role: Literal["HYPOTHESIS", "DIAGNOSIS", "CRITIC", "PATCH"]
    provider: Literal["anthropic", "openai"]
    model_id: str
    prompt_artifact_id: UUID
    response_artifact_id: UUID | None = None
```

> [!NOTE]
> **Database Alignment (`model_attempts`):** [Artifact 7](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/data_and_interface_specification.md#L969-L987) already logs `model_attempts` (`provider`, `model_id`, `outcome_status`, `validation_error`, `input_tokens`, `output_tokens`, `cost_usd`, `duration_ms`) with `prompt_artifact_id` / `response_artifact_id` pointers to `ArtifactStorage`. Adding `step_role` enables clean `(prompt, response, outcome)` dataset exports for post-MVP evaluation or small-router fine-tuning without bloating PostgreSQL rows.

---

## 9.4 Tool Registry

*Covers: Q9.5, Q9.10, Q9.39–Q9.47 · Deny-by-default capability control with layered prompt-injection isolation.*

### 1. Side-Effect Classification (`Q9.40`)

| Tier | Side-Effect Class | Who Invokes It | Examples |
| :--- | :--- | :--- | :--- |
| **Tier 1** | `EXTERNAL_READ_ONLY` | **Model-callable** (via Harness) | `get_logs`, `get_metrics`, `get_traces`, `get_deploy_diff`, `lookup_runbooks` |
| **Tier 2** | `INTERNAL_PERSISTENCE` | **Deterministic App Code Only** | Insert `evidence_records`, `hypotheses`, `diagnoses`, `model_attempts` |
| **Tier 3** | `NON_PROD_SANDBOX_WRITE` | **Worker Sandbox Verifier Only** | Spawn ephemeral Docker container, run 4-step test suite (`30m` TTL) |
| **Tier 4** | `PROD_MUTATION` | **Isolated `executor` Only** *(0 model path)* | `execute_canary_release`, `execute_rollback` (requires `H_live == H_0` + `<= 1h` TTL) |

### 2. Registry Schema & Registered Tools (`Q9.39`, `Q9.41–Q9.43`)

| Tool Name | Phase Allowed | Model-Editable Parameters | Harness-Injected / Fixed Bounds | Timeout |
| :--- | :--- | :--- | :--- | :--- |
| `get_logs` | `Investigating` | `start_time`, `end_time`, `level`, `cursor` | **`service_id` injected**; `start < end`; default `t-30m..t+15m`; **`<= 200` lines/page** | `15s` |
| `get_metrics` | `Investigating`, `Verifying` | `metric_names[]`, `start_time`, `end_time` | **`service_id` injected**; allow-listed metric keys; max span bound | `15s` |
| `get_traces` | `Investigating` (`ROUND_2`) | `trace_id` or `start_time`/`end_time`, `cursor` | **`service_id` injected**; **`<= 50` spans/page** | `20s` |
| `get_deploy_diff` | `Investigating` (`ROUND_1`) | `base_commit_sha` / `window` | **`service_id` + `repo_url` injected**; read-only Git/CI adapter; truncated excerpt | `15s` |
| `lookup_runbooks` | `Investigating` | `keywords[]`, `limit <= 5` | **`service_id` injected**; in-process BM25 index over static Markdown runbooks | `5s` |

### 3. Security & Redundancy Guardrails (`Q9.10`, `Q9.42`, `Q9.44–Q9.47`)

* **Hard Prohibitions:** Zero arbitrary shell tool, zero direct AI SQL connection, zero outbound URL fetching (blocks cloud metadata SSRF `169.254.169.254`).
* **Out-of-Band IAM Credentials (`Q9.44`):** Secrets reside in an External Secrets Store and are injected per process (`worker`: read-only telemetry + LLM keys; `Sandbox`: 0 secrets; `executor`: exclusive prod CI/CD key). The LLM never sees credentials.
* **Prompt-Injection Defense (`Q9.46`):** All retrieved text passes `redact_secrets()` and `Flag-Never-Drop` suspicious-pattern tagging (`is_sanitized = TRUE`), then enters prompts wrapped inside `UNTRUSTED_EXTERNAL_DATA` delimiters. Because the model holds zero write/shell tools, injected instructions cannot execute writes.
* **Tool Call Ledger (`Q9.47`):** Coordinator hashes `(tool_name, normalized_params, query_window)` per `incident_id`. Exact repeats return the cached `evidence_records` result (`status="CACHED"`); repeated redundant attempts past a threshold are refused (`status="REJECTED_POLICY"`).

---

## 9.5 Evidence Schema

*Covers: Q9.15, Q9.20–Q9.22, Q9.27 · Immutable, provenance-complete snapshots with outage resilience.*

* **Provenance Fields (`evidence_records`):** `evidence_id`, `incident_id`, `evidence_type` (`LOG | METRIC | TRACE | CONFIG_DIFF`), `source_system`, `source_locator`, `query_window_start`, `query_window_end`, **`observed_at`** (when event occurred in target system), **`collected_at`** (when platform fetched it), `collection_round` (`ROUND_1 | ROUND_2 | VERIFICATION`), `collection_status` (`COLLECTED | NOT_CHECKED | TIMEOUT`), `reliability_tier` (`AUTHORITATIVE | DERIVED | CLIENT_REPORTED`), `content_sha256`, `is_sanitized`, `payload` (Pydantic-validated `JSONB`), and `artifact_id` (raw offload).
* **Immutability & Drift Detection (`Q9.22`):** Compute `content_sha256` at fetch time and never overwrite rows. Re-fetching during `VERIFICATION` recomputes SHA-256; on mismatch, insert a new `evidence_records` snapshot and flag drift.
* **Monitoring Provider Outage (`Q9.27`, [Artifact 3 § 7.5](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/sre_fundamentals.md#L350-L355)):** Log failure as `collection_status = 'NOT_CHECKED'` or `'TIMEOUT'` (never as `AGAINST` evidence), alert on-call, continue investigating via cached telemetry + fallback adapters (`CI/CD`, `Git`, error tracker), state the blind spot in every report, and escalate as `Inconclusive` if missing data is decisive.

---

## 9.6 Hypothesis Schema

*Covers: Q9.16, Q9.23–Q9.25 · Competing falsifiable explanations compared over shared evidence.*

```python
class HypothesisEvidenceLinkSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hypothesis_id: UUID
    evidence_id: UUID
    stance: Literal["FOR", "AGAINST"]  # Strictly FOR or AGAINST (no NEUTRAL enum; unrelated items stay unlinked)
    effective_weight: float = Field(default=1.0, ge=0.0, le=10.0)
    rationale: str = Field(min_length=5, max_length=1000)


class HypothesisOutputSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal["CANDIDATE", "OTHER_UNKNOWN"]
    rank_order: int = Field(ge=1, le=4)
    candidate_cause: str = Field(min_length=5, max_length=500)
    confidence_rank: Literal["HIGH", "MEDIUM", "LOW"]
    assumptions: list[str] = Field(default_factory=list)
    evidence_links: list[HypothesisEvidenceLinkSchema] = Field(default_factory=list)
    next_differentiating_check: str | None = Field(default=None, max_length=500)


class HypothesisSetOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hypotheses: list[HypothesisOutputSchema] = Field(min_length=2, max_length=4)  # <=3 CANDIDATE + 1 OTHER_UNKNOWN
```

* **Active Falsification (`Q9.23`):** `next_differentiating_check` prioritizes tests that can **disprove** the leading candidate rather than confirming it.
* **Contradictory Evidence (`Q9.25`):** Conflicting telemetry is persisted as `stance="AGAINST"`. Deterministic code flags any diagnosis whose selected hypothesis holds unaddressed `AGAINST` links.
* *(See [REV-9.2](#912-side-notes--items-to-revisit-later): potential future allowance to generate fresh hypotheses replacing prior ones during revisions/retries.)*

---

## 9.7 Diagnosis Schema

*Covers: Q9.17, Q9.26, Q9.28–Q9.29 · Single active, claim-grounded diagnosis with deterministic ownership & causal checks.*

```python
class AtomicClaimSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(min_length=1, max_length=32)
    statement: str = Field(min_length=5, max_length=1000)
    cited_evidence_ids: list[UUID] = Field(min_length=1)  # Must exist & match active incident_id
    causal_role: Literal["CAUSE", "CORRELATION_ONLY", "SYMPTOM", "CONTEXT"]


class DiagnosisProposalOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    selected_hypothesis_rank: int = Field(ge=1, le=4)
    confirmation_status: Literal["CONFIRMED_ROOT_CAUSE", "LIKELY_ROOT_CAUSE", "INCONCLUSIVE"]
    confidence_rank: Literal["HIGH", "MEDIUM", "LOW"]  # Provisional gate >= MEDIUM (see REV-9.1)
    root_cause_summary: str = Field(min_length=10, max_length=2000)
    atomic_claims: list[AtomicClaimSchema] = Field(min_length=1)
    rejected_alternatives_rationale: dict[int, str]
    known_gaps_and_blind_spots: list[str] = Field(default_factory=list)
```

### Mandatory Deterministic Grounding & Causal Rules

1. **Single Active Diagnosis (`uq_diagnoses_one_active`):** Promotes at most 1 non-`OTHER_UNKNOWN` diagnosis (`is_active = TRUE`).
2. **DB Evidence Ownership & Composite FK Fix (`Q9.28–Q9.29`):** Prompts expose only this incident's `evidence_id`s. Code queries PostgreSQL to verify **every** cited ID exists, matches `evidence.incident_id == active_incident_id`, and matches `service_id` (failing closed on mismatch).
   > [!IMPORTANT]
   > **Schema Action Item (Alembic):** In [Artifact 7 Appendix A](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/data_and_interface_specification.md#L839-L843), `diagnosis_evidence_links`, `hypothesis_evidence_links`, and `patch_evidence_links` currently have separate FKs to each parent table. Add a composite unique key `(incident_id, evidence_id)` on `evidence_records` and composite FKs (or `BEFORE INSERT` triggers) on all three link tables so cross-incident references are blocked at the SQL layer too.
3. **Causal Reasoning Rule (`Q9.26` — Approved Framework):** Temporal proximity (e.g., deployment right before outage) is treated strictly as **correlation, not proof of causation**. Diagnosis must evaluate:
   * Whether the suspected change connects directly to the failing component (`symbol match`);
   * Whether timing and observed error behavior align consistently (errors did not precede the change);
   * Whether supporting evidence and sandbox reproduction confirm the mechanism;
   * Whether competing explanations (`DB failure`, `traffic spike`, `3rd-party outage`) were tested and falsified.
   * If causation cannot be established, mark the link `CORRELATION_ONLY` (never `CONFIRMED_ROOT_CAUSE`). *(See [REV-9.3](#912-side-notes--items-to-revisit-later) regarding the `±30s` deploy-window threshold.)*
4. **Confidence Gate (`Q9.17`):** Weigh `FOR`/`AGAINST` evidence strength separately from model fluency; provisional gate requires `confidence_rank >= MEDIUM` + deterministic rule pass + sandbox pass *(see [REV-9.1](#912-side-notes--items-to-revisit-later))*.

---

## 9.8 Critic Schema

*Covers: Q9.30–Q9.32, Q9.34, Q9.36–Q9.37 · Two-stage independent review (deterministic checks + isolated bounded Critic).*

```mermaid
flowchart LR
    DG["DiagnosisProposalOutput"] --> S1["Stage 1: DeterministicVerifySkill<br/>(IDs Exist, Same Incident, AGAINST Flags, Causal/Symbol Checks)"]
    S1 -->|Fail| REJ1["Reject -> Bounded Retry / Collect"]
    S1 -->|Pass| S2["Stage 2: Isolated CriticSkill<br/>(Fresh Context: Evidence + Diagnosis Only, 0 Prior CoT)"]
    S2 -->|ACCEPT| SB["Proceed to Patch & 4-Step Sandbox"]
    S2 -->|"REVISE (<= 2)"| RT{"Defect Scope?"}
    RT -->|"Citation / Logic"| DG
    RT -->|"EvidenceRequest (Approved by Coordinator)"| EC["CollectEvidenceSkill"] --> DG
    S2 -->|ESCALATE| INC["Inconclusive Handover"]
```

```python
class CriticDefectSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_id: str
    defect_type: Literal[
        "UNSUPPORTED_CLAIM",
        "CONTRADICTION_IGNORED",
        "CORRELATION_AS_CAUSATION",
        "UNJUSTIFIED_ASSUMPTION",
        "MISSING_ALTERNATIVE",
        "MISSING_EVIDENCE",
    ]
    explanation: str = Field(min_length=5, max_length=1000)


class EvidenceRequestSchema(BaseModel):
    """Tool-free request evaluated by Coordinator against scope, allow-list & budget."""
    model_config = ConfigDict(extra="forbid")

    evidence_type: Literal["LOG", "METRIC", "TRACE", "CONFIG_DIFF"]
    source_hint: str
    query_window_note: str
    rationale: str = Field(min_length=5, max_length=500)


class CriticVerdictOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["ACCEPT", "REVISE", "ESCALATE"]
    defects: list[CriticDefectSchema] = Field(default_factory=list)
    evidence_requests: list[EvidenceRequestSchema] = Field(default_factory=list)
    summary: str = Field(min_length=5, max_length=1000)
```

* **Independence Guarantees (`Q9.30`, `Q9.36`):** Critic receives **zero** diagnoser chain-of-thought and **zero** tools (optionally routed to the secondary provider, e.g., `OpenAI GPT-4o` reviewing `Anthropic Claude`). Because two LLMs sharing identical inputs still have correlated errors, **final ground truth remains empirical** (hash-verified evidence + 4-step Docker sandbox + canary recovery metrics).
* **Invalid Critic Output (`Q9.37`):** Validated with Pydantic; `Model Gateway` retries (`3` Claude + `2` GPT-4o) with `validation_error`. On `ProviderExhausted`, **fail closed** to `Inconclusive` (never treat invalid output as `ACCEPT`).

> [!NOTE]
> **Alignment With `ADR-11`:** [ADR-11](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/adr/ADR-11-deterministic-diagnosis-verification-over-llm-debate.md) originally deferred open-ended multi-round LLM debate (`0` rounds). Layer 9 adopts a **bounded hybrid extension**: deterministic code checks first + **at most 1 initial Critic pass and 2 revision passes (`<= 2` revisions)** in isolated context, with the Docker sandbox remaining the final empirical arbiter.

---

## 9.9 Revision Policy

*Covers: Q9.33, Q9.35 · Bounded defect-driven revisions with strict no-progress termination.*

1. **Hard Revision Cap (`Q9.35`):** **`max_critic_revisions = 2`** (tracked via `diagnoses.revision`, closing the unbounded `CHECK (revision >= 1)` gap in [Artifact 7](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/data_and_interface_specification.md#L825)). This is separate from **`incidents.rejection_loops < 3`** for human rejections at `AwaitingDeployApproval`.
2. **Defect-Scoped Routing (`Q9.32`, `Q9.33`):**
   * *Citation, causal-wording, or claim-decomposition defect:* Re-run `DiagnosisSkill` only (`revision += 1`) with the `CriticDefectSchema[]` feedback.
   * *Contradictory (`AGAINST`) or missing telemetry (`EvidenceRequest`):* Coordinator checks remaining budget/rounds; if permitted, runs `CollectEvidenceSkill`, persists new `evidence_records`, then re-runs `DiagnosisSkill` (`revision += 1`).
3. **No-Progress Stop (`Q9.35`):** Before triggering a revision or after receiving `revision + 1`, Coordinator verifies **material change** (new `evidence_id` collected *or* previously flagged `claim_id` defects resolved). If identical defects repeat or zero progress occurs, halt immediately and escalate as `Inconclusive`.
4. *(See [REV-9.2](#912-side-notes--items-to-revisit-later): future option to generate new hypotheses replacing prior ones during revisions/retries.)*

---

## 9.10 Loop Termination Policy

*Covers: Q9.4, Q9.38, Q9.47 · Explicit exit gates prevent thrashing, budget overruns, and silent failures.*

| Outcome | Trigger Condition | Coordinator Action | Target State |
| :--- | :--- | :--- | :--- |
| **Success (Validated Diagnosis)** | `>= 1` valid `evidence_record`, deterministic checks pass, ordinal confidence `>= MEDIUM` *(REV-9.1)*, Critic returns `ACCEPT` | Promote 1 active diagnosis; invoke `PatchSkill` → `SandboxVerifySkill` | `DiagnosisProposed` → `SandboxTesting` |
| **Hard Resource Cap Reached** | `15m` triage ceiling, `$20` USD, `500,000` tokens, or `50` model calls reached (`2h` total workflow cap) | Stop LLM calls immediately; commit partial findings + gap dossier | `Inconclusive` |
| **All Hypotheses Falsified** | All `CANDIDATE` hypotheses marked `FALSIFIED` / `PRUNED_BY_RULE`; only `OTHER_UNKNOWN` remains | Commit ruled-out ledger + handover dossier | `Inconclusive` |
| **No Discriminating Check Left** | Every active hypothesis has empty/exhausted `next_differentiating_check` and collection rounds (`ROUND_1`, `ROUND_2`) spent | Stop instead of repeating calls; handover dossier | `Inconclusive` |
| **Revision / Redundancy / Provider Exhaustion** | `critic_revisions > 2`, no-progress detected, repeated tool ledger blocks, or `ProviderExhausted` | Fail closed; handover dossier | `Inconclusive` |
| **Decisive Telemetry Unreachable** | Critical source `NOT_CHECKED` / `TIMEOUT` and fallback adapters (Git/CI/cache) insufficient | Escalate with exact missing telemetry list | `Inconclusive` |

---

## 9.11 Agent Evaluation Metrics

*Covers: Q9.48–Q9.53 · Offline benchmarks and online telemetry separating groundedness, accuracy, critic lift, and efficiency.*

| Metric | Definition / Formula | What It Guards Against | Target / Alert Signal |
| :--- | :--- | :--- | :--- |
| **Diagnosis Accuracy (`Q9.48`)** | $\frac{\text{Top-1 Match vs. Verified Post-Incident Root Cause}}{\text{Total Evaluated Incidents}}$ *(by incident class)* + `HIGH`/`MEDIUM` calibration | Confusing *groundedness* (citing real logs) with *correctness* (finding the true bug) | Track alongside `Inconclusive` rate & wrong-diagnosis rate |
| **Evidence Coverage (`Q9.49`)** | $\frac{\text{Expected Categories Checked} + \text{Explicit Gaps Logged}}{\text{Expected Categories for Incident Class}}$ *(per 7-step order)* + `AGAINST` search rate | Stopping prematurely or mistaking raw record count for coverage | Alert on missing required category without gap entry |
| **Unsupported Claim Rate (`Q9.50`)** | $\frac{\text{Unsupported Atomic Factual Claims}}{\text{Total Atomic Factual Claims}}$ *(verified by DB checks + human audit)* | Fabricated IDs, cross-incident citations, ungrounded prose | Target `0%` invalid IDs; audit semantic rate via labeled sample |
| **Escalation Quality (`Q9.51`)** | Confusion matrix (`should_have_escalated` vs. `did_escalate`), weighting **False Negatives > False Positives**, + **handover completeness** + **time-to-human** | Silent failures (FNs) or alert fatigue from over-escalating solvable bugs (FPs) | Prioritize low FN rate; 100% handover dossier completeness |
| **Critic Effectiveness (`Q9.52`)** | Precision, Recall, False-Reject Rate on **fault-injected + human-labeled** diagnoses + **Revision Lift** (`% REVISE` fixing wrong → right) | A "quiet" critic that rubber-stamps errors or nitpicks without accuracy gain | Require positive revision lift & unique catches beyond deterministic code |
| **Investigation Efficiency (`Q9.53`)** | Model calls (`<= 50`), tool calls, tokens (`<= 500k`), USD (`<= $20`), duration (`<= 15m`), redundant-call rate, and **useful-call ratio** **per correctly resolved incident** | Gaming efficiency via wrong fast answers or breaching `hard_cap_calls = 50` | Alert immediately if any run approaches `50` calls or high redundancy |

---

## 9.12 Side Notes & Items to Revisit Later

> [!NOTE]
> The items below are explicitly flagged for follow-up refinement in [revisit/layer_9_revisit_notes.md](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/revisit/layer_9_revisit_notes.md):
> 1. **`REV-9.1` — Confidence Scale & Gate (`Q9.17`, `Q9.38`):** Currently reconciled provisionally as `>= MEDIUM` in PostgreSQL (`HIGH | MEDIUM | LOW`), while [Artifact 3](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/sre_fundamentals.md#L254) mentions `>70%` and [Artifact 8](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/WORKFLOW%20SPECIFICATION.md#L242) mentions `>=60%`. Revisit and calibrate once empirical incident data exists.
> 2. **`REV-9.2` — Hypothesis Replacement During Revisions / Retries (`Q9.23`, `Q9.33`, `Q9.35`):** Currently revisions refine the diagnosis or collect targeted evidence over the active `3+1` hypothesis pool. Revisit to allow generating **fresh hypotheses that replace prior ones** when a Critic rejection or human rejection loops back to `Investigating`.
> 3. **`REV-9.3` — `±30s` Deploy-to-Error Window (`Q9.26`, `ADR-11`):** Approved ChatGPT's causal-reasoning framework for Q9.26 (temporal proximity = correlation unless component link, behavior fit, supporting evidence, and falsification checks hold). Revisit the fixed `±30s` heuristic window in `ADR-11` later for slow rollouts or delayed config reloads.
