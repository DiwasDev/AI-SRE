# AI SRE Platform — Artifact 10: Inference and Retrieval Specification

**Layer 10 — Inference Engineering and Knowledge Retrieval** · Built from [Artifact 2: Scope and Constraints](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/scope_and_constraints.md) and [Artifact 9: Agent Design Specification](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/agent_design_specification.md) *(with data alignment to [Artifact 7: Data & Interface Specification](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/data_and_interface_specification.md))* · *Compiled from [Layer 10 Conversation Log](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/conversation%20log/layer_10_conversation_log.md) · Revisit items tracked in [Layer 10 Revisit Notes](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/revisit/layer_10_revisit_notes.md).*

---

## Executive Summary & Deliverable Traceability

Layer 10 solves two coupled engineering problems inside the `worker` runtime:
1. **Inference Engineering (`§ 10.1–10.8`, `§ 10.12`):** How the AI SRE calls external LLMs (**Anthropic Claude** primary, **OpenAI GPT-4o** failover, post-MVP **Tinker** experimentation) reliably, deterministically, and within strict cost, concurrency, timeout, and reproducibility guarantees—without owning GPU infrastructure in the MVP.
2. **Knowledge & Context Engineering (`§ 10.9–10.11`, `§ 10.13`):** How the platform ingests, chunks, permission-filters, retrieves (**BM25** MVP), and assembles runbooks alongside live telemetry—using **Guided Random Access (`Map + Seek` + `next_cursor`)**, lossless provenance, and contradiction preservation.

```mermaid
flowchart LR
    A2["Artifact 2: Scope & Constraints<br/>(Cloud MVP, No Owned GPUs, No MVP Training)"] --> A10["Artifact 10: Inference & Retrieval Spec<br/>(Gateway, Adapters, Budgets, BM25, Context)"]
    A9["Artifact 9: Agent Design Spec<br/>(Coordinator, Model Gateway, Tools, Critic, Audit)"] --> A10
    A7["Artifact 7: Data & Interface Spec<br/>(model_attempts, incident_budgets, budget_reservations)"] -.-> A10
```

| Required Section | Layer 10 Questions Answered | Primary Focus |
| :--- | :--- | :--- |
| **[§ 10.1 Provider Capability Matrix](#101-provider-capability-matrix)** | Q10.1–Q10.5, Q10.7, Q10.9, Q10.22, Q10.24 | Autoregressive LLM vs. GPU, managed vs. self-hosted, capability matrix |
| **[§ 10.2 Model Gateway Contracts](#102-model-gateway-contracts)** | Q10.10–Q10.18, Q10.21 | `ModelGateway`, `ModelRequest`, `ModelResult`, discriminated blocks, `ToolCallIntent`, refusals |
| **[§ 10.3 Claude Adapter](#103-claude-adapter)** | Q10.2–Q10.4, Q10.11–Q10.12, Q10.22–Q10.23 | Primary Anthropic Messages adapter, snapshot pinning, prompt caching, strict tools |
| **[§ 10.4 Tinker Adapter](#104-tinker-adapter)** | Q10.5, Q10.7–Q10.8, Q10.11, Q10.22 | Post-MVP Tinker fine-tuning/sampling adapter & rented-GPU `vLLM` escape hatch |
| **[§ 10.5 Budget Policy](#105-budget-policy)** | Q10.27–Q10.29, Q10.36, Q10.39 | `$20 / 500k / 50` caps *(REV-10.1)*, atomic 3m `budget_reservations`, fallback gating |
| **[§ 10.6 Concurrency Policy](#106-concurrency-policy)** | Q10.30–Q10.31 | Global RPM/TPM token-bucket + Temporal semaphore, per-incident concurrency cap |
| **[§ 10.7 Retry and Timeout Policy](#107-retry-and-timeout-policy)** | Q10.17, Q10.19–Q10.20, Q10.32–Q10.33, Q10.37–Q10.39 | `effective_timeout`, single-layer `3+2` retries, permanent `4xx` stop, truncation handling |
| **[§ 10.8 Token Accounting](#108-token-accounting)** | Q10.14, Q10.25–Q10.26, Q10.34–Q10.36 | 4-bucket token billing (`uncached`, `cache_write`, `cache_read`, `output/reasoning`), missing-usage fallback |
| **[§ 10.9 BM25 Ingestion and Search](#109-bm25-ingestion-and-search)** | Q10.40–Q10.42, Q10.45–Q10.50, Q10.52–Q10.56 | Ingestion pipeline, BM25/IDF, immutable snapshots, ACL pre-filtering, soft-deletes |
| **[§ 10.10 Chunking Strategy](#1010-chunking-strategy)** | Q10.43–Q10.44 | Heading-aware splitting, breadcrumb paths, code-block atomicity |
| **[§ 10.11 Context Assembly](#1011-context-assembly)** | Q10.40, Q10.53, Q10.57–Q10.63 | Guided Random Access (`Map + Seek`), epistemic sections, `AGAINST` preservation, compaction, provenance |
| **[§ 10.12 Prompt Versioning](#1012-prompt-versioning)** | Q10.23, Q10.52, Q10.64 | 4-pillar replay manifest for 6-month forensic reproduction |
| **[§ 10.13 Retrieval Evaluation](#1013-retrieval-evaluation)** | Q10.51, Q10.54 | Golden dataset (`Recall@K`, `Precision@K`, `MRR/NDCG@K`) & automated staleness signals |
| **[§ 10.14 Provisional Assumptions, Conflicts & Revisit Notes](#1014-provisional-assumptions-conflicts--revisit-notes)** | All | Named owners, validation criteria, cross-artifact conflict resolutions, `REV-10.1–10.4` |

---

## 10.1 Provider Capability Matrix

*Covers: Q10.1–Q10.5, Q10.7, Q10.9, Q10.22, Q10.24 · Separates computational model, provider, interface, and delivery infrastructure.*

### Foundational Architectural Distinctions
1. **Computational Model vs. Hardware (`Q10.1`):** An **autoregressive Large Language Model (LLM)** transforms input tokens into generated output tokens sequentially. The **GPU** is only the hardware executing matrix computations. In the MVP, the LLM acts strictly as a stateless proposer accessed via external HTTPS APIs.
2. **Model vs. Provider vs. Interface (`Q10.2`):**
   * **Model:** Trained architecture/weights identified by `model_id` + **pinned `model_snapshot`** (never log bare `"claude"`).
   * **Provider:** Serving party managing GPUs, auth, rate limits, SLAs, and data retention.
   * **Interface:** Wire format/SDK hidden inside `ModelGateway` adapters.
3. **Managed Inference vs. Self-Hosted (`Q10.3`, `Q10.4`, `Q10.7`, `Q10.9`):**
   * **MVP Default:** Managed inference via external APIs (zero owned GPUs per [Artifact 2](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/scope_and_constraints.md#L178)). Provider runs GPUs, serving, scaling, and API-level prompt caching; our app runs PII redaction, context assembly, budgets, timeouts, retries, and validation.
   * **Self-Hosted Fallback (`vLLM` on rented cloud GPUs):** Excluded from MVP; activated *only* for non-cost compliance/data-residency mandates or custom fine-tuned weights at small volume (`Q10.7`).

### Provider Capability Matrix (`Q10.22`, `Q10.24`)

`ModelGateway` checks this matrix **before** dispatching any `ModelRequest` (`CapabilityUnsupportedError` fails fast rather than routing tool-calling skills to an incompatible endpoint).

| Capability / Criterion | Anthropic (`Claude` — MVP Primary) | OpenAI (`GPT-4o` — MVP Failover) | Tinker (`Post-MVP Training/Sampling`) | Rented-GPU `vLLM` (`Compliance Fallback`) |
| :--- | :--- | :--- | :--- | :--- |
| **Delivery Model** | Managed external inference API | Managed external inference API | Managed external fine-tuning & sampling API | Self-hosted serving engine on rented cloud GPUs |
| **Role in Platform** | Primary reasoning, diagnosis, patch | Failover (`3+2`) & optional isolated `CriticSkill` | Post-MVP small-router / critic distillation (`§ 10.4`) | Air-gapped / strict-residency escape hatch |
| **Context Window** | `>= 200k` tokens (`<= 100k` app cap) | `128k` tokens (`<= 100k` app cap) | Model-dependent (open weights) | Model-dependent (VRAM-bounded) |
| **Native Tool Calling** | Yes (strict tool use) | Yes (strict function calling) | Depends on base open model + adapter | Depends on open weights + parser |
| **Strict JSON Schema** | Yes (`tool_use` / structured output) | Yes (`json_schema` strict mode) | Prompt + Pydantic validation | Guided decoding (`Outlines` / `xgrammar`) + Pydantic |
| **Prompt Caching** | Yes (explicit cache-control breakpoints) | Yes (automatic prefix caching) | N/A for training; runtime dependent | Engine prefix caching (APC) |
| **Snapshot Pinning** | Yes (dated snapshot IDs) | Yes (dated snapshot IDs) | Yes (exact checkpoint / LoRA weight ID) | Yes (immutable weight digest) |
| **Data Residency / ZDR** | External API (ZDR / enterprise terms + PII scrub) | External API (ZDR / enterprise terms + PII scrub) | External API (data still leaves VPC unless exported!) | Stays inside our VPC (still requires PII scrub) |

---

## 10.2 Model Gateway Contracts

*Covers: Q10.10–Q10.18, Q10.21 · Single internal interface isolating vendor SDKs, wire formats, and untrusted proposals.*

```mermaid
flowchart LR
    CO["Coordinator / Skill Wrapper"] -->|"ModelRequest"| GW["ModelGateway Middleware<br/>(Capability Check, Redact, Budget Hold, Retry, Audit)"]
    GW -->|"Canonical Request"| AD{"Provider Adapter<br/>(Claude / GPT-4o / Tinker)"}
    AD -->|"Vendor HTTP/SDK"| API["External Provider API"]
    API -->|"Raw Payload"| AD
    AD -->|"Canonical ModelResult + Raw Blob Ref"| GW
    GW -->|"Pydantic v2 Validate"| CO
```

1. **Interface vs. Middleware Split (`Q10.10`, `Q10.11`):** The frozen protocol `ModelGateway.generate(request: ModelRequest) -> ModelResult` defines **only** the contract. Cross-cutting policies (capability check, secret redaction, `budget_reservations`, concurrency semaphore, `3+2` retries, `model_attempts` logging) wrap pluggable vendor adapters (`ClaudeAdapter`, `OpenAIAdapter`, `TinkerAdapter`). Vendor SDK exceptions and JSON shapes never leak past the adapter.
2. **Canonical Pydantic v2 Contracts (`Q10.12–Q10.18`, `Q10.21`):**

```python
from typing import Any, Literal, Annotated, Union
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


class MessagePart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant", "tool_result"]
    content: str
    is_untrusted_external: bool = False  # Wrapped in UNTRUSTED_EXTERNAL_DATA if True


class ToolSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    description: str
    input_schema: dict[str, Any]


class ModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Audit & Correlation
    incident_id: UUID
    logical_call_id: UUID
    step_role: Literal["HYPOTHESIS", "DIAGNOSIS", "CRITIC", "PATCH", "SUMMARIZE"]
    prompt_template_git_sha: str
    retrieval_index_version: str | None = None

    # Prompting & Capabilities
    system_instruction: str
    messages: list[MessagePart]
    tools: list[ToolSpec] = Field(default_factory=list)
    response_schema: dict[str, Any] | None = None

    # Routing & Execution Controls
    model_profile: Literal["primary_reasoning", "failover_reasoning", "critic", "experimental_tinker"]
    temperature: float = Field(default=0.0, ge=0.0, le=1.0)
    max_tokens: int = Field(default=4096, ge=1, le=16384)
    timeout_ms: int = Field(default=120_000, ge=1000, le=120_000)
    enable_prompt_cache: bool = True


# Discriminated Union Content Blocks (Q10.15)
class TextBlock(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ToolProposalBlock(BaseModel):
    """Untrusted proposal normalized for Execution Harness validation (Q10.16)."""
    type: Literal["tool_call"] = "tool_call"
    tool_call_id: str = Field(min_length=1, max_length=128)
    tool_name: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any]
    rationale: str | None = None


class StructuredDataBlock(BaseModel):
    type: Literal["json"] = "json"
    payload: dict[str, Any]


class RefusalBlock(BaseModel):
    """Stores provider refusal explanation; prompt span is optional/best-effort (Q10.17)."""
    type: Literal["refusal"] = "refusal"
    refusal_reason: str
    refused_prompt_span: str | None = None


ContentBlock = Annotated[
    Union[TextBlock, ToolProposalBlock, StructuredDataBlock, RefusalBlock],
    Field(discriminator="type"),
]


class TokenUsage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_tokens: int = Field(ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(ge=0.0)
    usage_estimated: bool = False


class ModelResult(BaseModel):
    """Per-attempt immutable result matching Artifact 7 model_attempts (Q10.14)."""
    model_config = ConfigDict(extra="forbid")

    logical_call_id: UUID
    attempt_id: UUID
    attempt_number: int = Field(ge=1, le=5)
    provider: Literal["anthropic", "openai", "tinker"]
    model_id: str
    model_snapshot: str
    content_blocks: list[ContentBlock]
    stop_reason: Literal["COMPLETED", "MAX_TOKENS", "TOOL_USE", "REFUSAL", "INCOMPLETE_STREAM"]
    outcome_status: Literal["SUCCEEDED", "SCHEMA_INVALID", "REFUSED", "TIMEOUT", "RATE_LIMITED", "PROVIDER_ERROR"]
    refusal_reason: str | None = None
    validation_error: str | None = None
    usage: TokenUsage
    duration_ms: int = Field(ge=0)
    response_artifact_id: UUID | None = None
```

3. **Two-Stage Validation (`Q10.16`, `Q10.21`):**
   * **Stage A (Gateway / Skill Wrapper):** Validates JSON syntax and strict Pydantic v2 schema (`extra="forbid"`, types, ranges). Rejects invalid payloads into the `3+2` retry loop with `validation_error`.
   * **Stage B (Execution Harness):** Validates `ToolProposalBlock` against phase allow-lists, injects `incidents.service_id`, and checks the duplicate-call ledger before touching Zone 1 read-only adapters.

---

## 10.3 Claude Adapter

*Covers: Q10.2–Q10.4, Q10.11–Q10.12, Q10.22–Q10.23 · Primary MVP inference adapter over Anthropic Messages API.*

* **Target Interface:** Anthropic Messages API (non-streaming HTTP by default for atomic structured-output framing, `Q10.19`).
* **Pinned Identity (`Q10.2`, `Q10.23`):** Adapter always resolves logical profiles (e.g., `primary_reasoning`) to an explicit **pinned snapshot** (e.g., `claude-sonnet-4-<pinned-date>`) and records the returned snapshot string in `ModelResult.model_snapshot`.
* **Request Mapping (`Q10.12`):**
  * Maps `system_instruction` + static `tools[]` schema definitions with `cache_control: {"type": "ephemeral"}` breakpoints when `enable_prompt_cache=True` (`Q10.4` correction: Anthropic supports API-level prompt caching).
  * Wraps every `MessagePart(is_untrusted_external=True)` inside `<UNTRUSTED_EXTERNAL_DATA>` delimiters.
  * When `response_schema` is set without external tool calls, enforces structured output via strict tool-use / JSON schema mode.
* **Response Normalization (`Q10.12`, `Q10.18`):**
  * Maps Anthropic `content[]` (`text` $\rightarrow$ `TextBlock`, `tool_use` $\rightarrow$ `ToolProposalBlock` preserving `id` as `tool_call_id`).
  * Maps `stop_reason`: `end_turn` $\rightarrow$ `COMPLETED`, `max_tokens` $\rightarrow$ `MAX_TOKENS`, `tool_use` $\rightarrow$ `TOOL_USE`, `refusal` $\rightarrow$ `REFUSAL`.
  * Extracts `input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, and `output_tokens` directly into `TokenUsage`.
* **SDK Retry Suppression (`Q10.37`):** Instantiates the Anthropic client with `max_retries=0` so `ModelGateway` owns the single authoritative retry budget.

---

## 10.4 Tinker Adapter

*Covers: Q10.5, Q10.7–Q10.8, Q10.11, Q10.22 · Post-MVP fine-tuning/sampling adapter and self-hosted `vLLM` boundary.*

* **Architectural Boundary (`Q10.5`):** Unlike Claude (managed inference over closed frontier weights), **Tinker** is a managed training/fine-tuning/sampling API over open-weight models. **Privacy reminder (`Q10.5` conflict resolved):** Tinker is still an external third-party cloud API—incident telemetry sent to Tinker leaves our VPC unless trained weights/LoRA adapters are exported and served internally.
* **MVP Status:** Disabled for live MVP incident diagnosis per [Artifact 2](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/scope_and_constraints.md#L230) (`Q2.11`: zero custom training in MVP).
* **Adapter Responsibilities (Post-MVP):**
  * **Offline Training/Distillation Pipeline:** Consumes curated `(prompt_artifact_id, response_artifact_id, step_role, outcome_status)` exports from `model_attempts` to train small specialist adapters (e.g., fast log-triage router or secondary critic).
  * **Online Sampling (`TinkerAdapter`):** Implements the same `ModelGateway` adapter interface, checks the Capability Matrix (`supports_tools`, `supports_strict_json_schema`), normalizes outputs into `ModelResult`, and applies strict Pydantic v2 validation (`Q10.22`) because smaller open-weight models lack guaranteed constrained decoding unless paired with guided decoding.
* **Rented-GPU `vLLM` Escape Hatch (`Q10.7`, `Q10.8`):** If a compliance mandate forbids all external APIs, exported open weights run behind a **`vLLM`** adapter on rented cloud GPUs utilizing **PagedAttention** (non-contiguous KV-cache paging) and **continuous batching** (iteration-level scheduling).

---

## 10.5 Budget Policy

*Covers: Q10.27–Q10.29, Q10.36, Q10.39 · Multi-cap limits and atomic pre-authorization holds prevent parallel and loop overruns.*

1. **Per-Incident Hard Caps (`Q10.27`, `Q10.28`):** Consistent with [Artifact 7](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/data_and_interface_specification.md#L298-L300) (`incident_budgets`) and [Artifact 9 § 9.10](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/agent_design_specification.md#L359), every incident enforces three simultaneous hard ceilings alongside the `org_monthly_budgets` cap:
   * **`hard_cap_usd = $20.00`** *(anchored bottom-up by phase call cost + `3+2` retry headroom, and top-down by MTTR value vs. monthly org budget)*
   * **`hard_cap_tokens = 500,000`**
   * **`hard_cap_calls = 50`**
   * *(Note: `REV-10.1` tracks revisiting whether token/call caps stay hard limits alongside USD post-MVP.)*
2. **Atomic Pre-Authorization Holds (`Q10.29`, `Q10.36`):**
   * Before **every** provider call (including retries and parallel branches), `ModelGateway` opens a PostgreSQL transaction against `incident_budgets` + `org_monthly_budgets` and inserts a `budget_reservations` row (`status = RESERVED`, `expires_at = now + 3m`).
   * **Admission check:** `spent_usd + active_reserved_usd + worst_case_hold <= hard_cap_usd` (and likewise for tokens/calls). Worst-case hold prices `estimated_input_tokens + request.max_tokens`.
   * **Settlement (`Q10.36`):** On completion, atomically transition reservation to `SETTLED` with actual cost and release unused remainder. **Never** release a `RESERVED` hold back to `$0` if the provider may have executed the request without returning usage (`Q10.35`, `Q10.36`); settle conservatively instead.

```mermaid
sequenceDiagram
    participant GW as ModelGateway
    participant PG as PostgreSQL (budget_reservations)
    participant API as Provider API

    GW->>PG: Atomic TX: spent + reserved + worst_case_hold <= $20?
    alt Insufficient Budget
        PG-->>GW: Deny -> Stop Loop (Inconclusive)
    else Budget OK
        PG-->>GW: Insert RESERVED hold (3m TTL)
        GW->>API: Execute ModelRequest (effective_timeout)
        alt Usage Returned
            API-->>GW: ModelResult + TokenUsage
            GW->>PG: TX: Settle actual USD/tokens, release excess
        else Usage Missing / Ambiguous
            GW->>PG: TX: Settle conservative local estimate (never release to $0)
        end
    end
```

---

## 10.6 Concurrency Policy

*Covers: Q10.30–Q10.31 · Prevents burst-load provider `429` throttling and noisy-neighbor incident starvation.*

* **Global Concurrency & Rate Pacing (`Q10.30`):** Across all `worker` replicas, outgoing calls share a **distributed semaphore + token-bucket rate limiter** sized below each provider's RPM (requests/min) and TPM (tokens/min) tier, reinforced by Temporal worker activity-slot limits. On `429`, honor `Retry-After` or apply exponential backoff + full jitter.
* **Per-Incident Concurrency Cap (`Q10.31`):** Each incident enforces an **in-flight call semaphore** (`max_in_flight_per_incident = 1` under the sequential MVP `InvestigationCoordinator`, expandable to `<= 2` if parallel hypothesis checks are introduced). This prevents one runaway incident from starving global slots for concurrent incidents.

---

## 10.7 Retry and Timeout Policy

*Covers: Q10.17, Q10.19–Q10.20, Q10.32–Q10.33, Q10.37–Q10.39 · Single-layer bounded retries, clamped timeouts, and safe failover.*

1. **Two-Level Time Limits (`Q10.32`, `Q10.33`):**
   * **Incident Deadline (`deadline_at`):** Temporal `IncidentInvestigationWorkflow` `2h` total SLA and `15m` triage ceiling. Checked before *every* request; expiry aborts LLM calls immediately $\rightarrow$ `Inconclusive`.
   * **Per-Request Timeout:** `2m` (`120_000 ms`) cap per HTTP call, **clamped** to remaining incident time:
     $$\text{effective\_timeout} = \min(\text{request.timeout\_ms},\ \text{deadline\_at} - \text{now})$$
2. **Single-Layer Retry Budget (`Q10.37`):** Retries live **exclusively** inside `ModelGateway` (`3` primary `Claude` attempts + up to `2` failover `GPT-4o` attempts = `attempt_number 1..5` in `model_attempts`). Provider SDK `max_retries=0` and Temporal LLM-activity retries are disabled to prevent $3 \times 3 \times 3$ retry amplification.
3. **Failure Classification & Handling (`Q10.17`, `Q10.19`, `Q10.20`, `Q10.38`):**

| Failure Type | Retryable? | Policy Action |
| :--- | :--- | :--- |
| **Permanent `4xx` (`401`, `403`, invalid `model_id`)** (`Q10.38`) | **No (0 retries)** | Fail fast, emit `ProviderConfigError` alert to ops, transition incident to `Inconclusive`. |
| **Model Refusal (`REFUSAL`)** (`Q10.17`) | **No blind identical retry** | Store `refusal_reason` in `ModelResult` + `model_attempts`. Quarantine suspected untrusted span or fail closed to `Inconclusive`. |
| **Incomplete Stream (`INCOMPLETE_STREAM`)** (`Q10.19`) | **Yes (within `3+2` cap)** | Discard partial buffer immediately (never parse partial JSON); retry via `ModelGateway`. |
| **Truncated Output (`MAX_TOKENS`)** (`Q10.20`) | **Yes (with adjustment)** | **Never** send truncated JSON to a small model to "patch". Raise `max_tokens` (within cap) or request concise output. |
| **Malformed / Invalid JSON (`SCHEMA_INVALID`)** (`Q10.20`, `Q10.21`) | **Yes (within `3+2` cap)** | Feed exact Pydantic `validation_error` back to `ModelGateway` retry; fail closed to `Inconclusive` if exhausted. |
| **Transient (`429`, `5xx`, `TIMEOUT`)** (`Q10.33`, `Q10.39`) | **Yes (within `3+2` cap)** | Exponential backoff + jitter within `effective_timeout`; trip per-provider circuit breaker on sustained failures. |

4. **Cross-Provider Fallback Gate (`Q10.39`):** Although [Artifact 9](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/agent_design_specification.md#L55) defines `Claude 3x -> GPT-4o 2x`, blind automatic failover risks prompt/schema drift, different ZDR/cost profiles, and secondary `429` storms. Failover to `GPT-4o` is gated behind a feature flag + capability matrix check, requires parity-benchmark sign-off, and triggers **only** on transient primary exhaustion (`5xx`/`429`/timeout)—never on `401`/`403` or `REFUSAL`.

---

## 10.8 Token Accounting

*Covers: Q10.14, Q10.25–Q10.26, Q10.34–Q10.36 · Exact four-bucket attribution and conservative missing-usage reconciliation.*

* **Unit & Pricing (`Q10.25`):** Track native **tokens** and convert to **USD** using a versioned provider pricing table (`pricing_version`) stored alongside each attempt.
* **Four-Bucket Breakdown (`Q10.26`):**
  1. `input_tokens` (uncached prompt tokens)
  2. `cache_write_tokens` (prompt cache creation surcharge)
  3. `cache_read_tokens` (discounted, **still counts toward context limits and cost**)
  4. `output_tokens` (including `reasoning_tokens` tracked for visibility and billed at output rates)
* **Per-Attempt vs. Cumulative Split (`Q10.14`, `Q10.34`):**
  * `model_attempts` records per-attempt usage tagged by `step_role` (`HYPOTHESIS | DIAGNOSIS | CRITIC | PATCH | SUMMARIZE`) for component cost attribution.
  * `incident_budgets` and `org_monthly_budgets` atomically accumulate incident/monthly totals in the same DB settlement transaction.
* **Missing Usage Fallback (`Q10.35`, `Q10.36`):** If a completed or timed-out call omits provider usage metadata, compute a conservative local tokenizer upper bound (`ceil(chars / 3)`) over `prompt_artifact` + received output, mark `usage_estimated = True`, settle the reservation conservatively (never releasing to `$0`), and reconcile asynchronously if billing logs arrive later.

---

## 10.9 BM25 Ingestion and Search

*Covers: Q10.40–Q10.42, Q10.45–Q10.50, Q10.52–Q10.56 · Zero-vector-DB MVP retrieval built for exact identifiers, ACLs, and immutable replay.*

* **Why BM25 for MVP (`Q10.45`, `Q10.46`, `Q10.50`):** SRE runbook lookups rely heavily on exact error codes (`ERR_PG_40P01`), stack-trace symbols, and config flags. **BM25** uses **IDF (Inverse Document Frequency)** to give rare identifiers high weight while down-weighting boilerplate terms—paired with heading/title field boosting and identifier-preserving tokenization (`_`, `-`, camelCase). It requires **zero embedding API cost, zero separate vector DB, deterministic debugging, and instant updates**. *(Post-MVP hybrid parallel BM25 + ANN dense vector search + Reciprocal Rank Fusion (`RRF`) is tracked in `REV-10.3` per `Q10.47–Q10.49`.)*
* **Ingestion Pipeline (`Q10.42`):**

```text
Git / Runbook Sources
  --> [1. Extract & Normalize] (preserve code blocks, CLI flags, error IDs)
  --> [2. Heading-Aware Chunk] (§ 10.10)
  --> [3. Stamp Metadata]      (doc_id, doc_version_sha, service_id, org_id, allowed_roles, content_sha256, is_deleted)
  --> [4. Publish Immutable Snapshot] (retrieval_index_version = "bm25_v<N>_<sha>")
```

* **Immutable Revisions & Deletions (`Q10.52`, `Q10.53`, `Q10.55`):**
  * Indexes are published as **immutable snapshots** (`retrieval_index_version`). Each investigation pins the active snapshot ID at start so 6-month replays query the exact frozen index.
  * Deleted documents are **tombstoned / excluded (`is_deleted = TRUE`)** from the active index immediately so live investigations never see them, while frozen cited text spans in `ArtifactStorage` (`Q10.53`) remain untouched for historical audits.
* **Document-Level Permissions (`Q10.56`):** ACLs (`org_id`, `service_id`, `allowed_roles`) are authored at the document level, stamped onto every chunk, and enforced as a **mandatory pre-filter inside the BM25 query** before scoring—never filtered post-LLM.
* **Advisory Boundary (`Q10.40`, `Q10.41`):** Exposed via Tier 1 `lookup_runbooks`; retrieved SOPs are `ADVISORY_ONLY` and must be corroborated by live telemetry.

---

## 10.10 Chunking Strategy

*Covers: Q10.43–Q10.44 · Structure-preserving segmentation so technical instructions never lose their headings or code blocks.*

1. **Heading-Aware Splitting (`Q10.44`):** Parse Markdown/HTML AST boundaries (`H1` $\rightarrow$ `H2` $\rightarrow$ `H3`) rather than slicing at arbitrary fixed token counts.
2. **Hierarchical Breadcrumb Prepending (`Q10.44`):** Prepend the full section path (e.g., `[Service: payments-api > Runbook: DB Pool > Remediation Step 2]`) and attach `parent_section_id` to every chunk so sub-chunks retain context and sibling chunks can be fetched together.
3. **Code-Block Atomicity & Recursive Fallback (`Q10.43`):** Keep fenced code blocks, CLI commands, and YAML configs intact inside a single chunk. Only if a single prose section exceeds `max_chunk_tokens` (e.g., `512` tokens), apply recursive paragraph splitting with `10–15%` overlap while repeating the heading breadcrumb on each child chunk.

---

## 10.11 Context Assembly

*Covers: Q10.40, Q10.53, Q10.57–Q10.63 · Deterministic context selection, Guided Random Access (`Map + Seek`), epistemic isolation, and lossless provenance.*

### 1. Pre-Filtering & Guided Random Access (`Q10.57`, `Q10.61` — Approved Refinement)
* **Cheapest-First Deterministic Filtering (`Q10.57`):** `CollectEvidenceSkill` scopes queries to `service_id` and onset `query_window_start/end`, collecting `metadata -> CONFIG_DIFF -> METRIC -> targeted ERROR LOGS -> sampled TRACE -> BM25 runbooks` (handling long-horizon cascading failures via config/deploy diff history rather than dumping months of raw logs).
* **Guided Random Access (`Map + Seek` + `next_cursor`):** Sequential cursor pagination forces linear page walks (`Page 1 -> 2 -> 3 -> 4`). For large logs/traces, `ToolResultEnvelope` pairs **a compact index map** on the first response with **seekable query parameters** (`start_time`, `end_time`, `page`, `order="asc|desc"`, `severity`), keeping `next_cursor` for stepping within a filtered slice:

```text
Call 1: Tool returns Page 1 + Bucket Map { total_pages: 12, error_buckets: { "10:00": 0, "10:08": 412 } }
Call 2: Model jumps directly via seek(start_time="10:08") or seek(page=4) -> Error Slice in O(1)!
```

### 2. Epistemic Assembly & Contradiction Preservation (`Q10.58`, `Q10.59`)
The deterministic `ContextAssembler` renders prompts into strictly separated sections (`<= 100k` input tokens):
1. **Incident Scope** (`incident_id`, `service_id`, `onset_time`)
2. **Live Telemetry** (`evidence_id`, `observed_at`, `reliability_tier`, wrapped in `UNTRUSTED_EXTERNAL_DATA` delimiters)
3. **Historical Advisory Context** (`lookup_runbooks` citations tagged `ADVISORY_ONLY`, never mixed with live events)
4. **Contradictions & Collection Gaps** (`FOR` vs. `AGAINST` links preserved side-by-side; `NOT_CHECKED` / `TIMEOUT` gaps explicit). Stage 1 `DeterministicVerifySkill` and `CriticSkill` (`CONTRADICTION_IGNORED`) block promotion if any `AGAINST` link is silently ignored.

### 3. Priority Allocation, Compaction & Lossless Provenance (`Q10.60–Q10.63`)
* **Token Budget Allocator (`Q10.61`):** Packs `[System + Scope]` $\rightarrow$ `[CONFIG_DIFF + Error Spikes around observed_at]` $\rightarrow$ `[Top-K BM25 Runbooks]` $\rightarrow$ `[Additional Logs]`, setting `truncated=True` + Bucket Map + `next_cursor` on omitted tails.
* **Two-Stage Compaction (`Q10.60`):** Run **deterministic compaction first** (collapse repeated identical stack traces with count, strip noisy headers, downsample flat metrics while retaining spikes/IDs). Only invoke bounded LLM summarization if still over budget.
* **Structural Provenance & Canonical Separation (`Q10.62`, `Q10.63`):** Summarizers must emit Pydantic `SummaryItem(text, evidence_ids: list[UUID])`, deterministically checked against the incident's `evidence_records`. Summaries are **working-memory views only**—canonical `evidence_records` + immutable `ArtifactStorage` blobs (`content_sha256`, `observed_at`, frozen runbook `doc_version_sha` + `text_span` per `Q10.53`) remain the immutable ground truth.

---

## 10.12 Prompt Versioning

*Covers: Q10.23, Q10.52, Q10.64 · 4-pillar replay manifest for 6-month forensic reproduction.*

Every `model_attempts` row and investigation run pins a **4-pillar replay manifest** (UUIDs live in PostgreSQL/ArtifactStorage, adding zero prompt token bloat):

| Replay Pillar | Preserved Fields | Where Stored |
| :--- | :--- | :--- |
| **1. Model** | `provider`, `model_id`, pinned `model_snapshot`, `temperature`, `max_tokens`, `pricing_version` | `model_attempts` |
| **2. Prompts & Schemas** | `prompt_template_git_sha` (Skill, Critic, Summarizer prompts), Pydantic contract version | `model_attempts` / Git |
| **3. Assembled Context** | `evidence_ids[]`, `prompt_artifact_id`, `response_artifact_id` (immutable sanitized blobs) | `ArtifactStorage` (`90d+` cold archive) |
| **4. Retrieval** | `retrieval_index_version`, frozen `doc_id`, `doc_version_sha`, `start..end_offset`, `text_span` | `evidence_records` / `ArtifactStorage` |

---

## 10.13 Retrieval Evaluation

*Covers: Q10.51, Q10.54 · Offline IR metrics separated from LLM generation, plus live staleness detection.*

1. **Offline Golden-Set Evaluation (`Q10.51`):** Maintain a curated golden dataset of `(incident_query, service_id, expected_chunk_ids[])` and evaluate retrieval **independently** from LLM generation using:
   * **`Recall@10`:** Fraction of required runbook chunks present in top-10 (guards against missing critical SOPs).
   * **`Precision@10`:** Fraction of top-10 chunks that are relevant (guards against context noise).
   * **`MRR / NDCG@10`:** Ranking quality (ensures the decisive procedure ranks near `#1`).
2. **Automated Staleness Detection (`Q10.54`):** Combine (a) **`last_verified_at` TTL warnings** (`> 90 days`), (b) **Git/Service drift checks** (flagging runbooks referencing deleted config keys, endpoints, or symbols), and (c) **runtime contradiction feedback** (emitting `stale_runbook_flag` when verified telemetry or `SandboxVerifySkill` contradicts a cited SOP).

---

## 10.14 Provisional Assumptions, Conflicts & Revisit Notes

### Provisional Assumptions Registry *(Acceptance Check Requirement)*

| ID | Provisional Assumption | Named Owner | Validation Condition |
| :--- | :--- | :--- | :--- |
| **`ASM-10.1`** | Anthropic `Claude` + OpenAI `GPT-4o` snapshot pinning & ZDR terms satisfy MVP security and 6-month replay stability (`Q10.2`, `Q10.23`, `Q10.24`). | Platform / Inference Lead | Verify vendor ZDR contracts & snapshot deprecation SLAs before MVP launch. |
| **`ASM-10.2`** | Cross-provider `GPT-4o` failover (`3+2` cap) achieves acceptable schema/diagnosis parity on `ModelGateway` prompts (`Q10.39`). | AI SRE Eval Owner | Pass parity eval suite (`>= 90%` Pydantic validity & no accuracy cliff vs. Claude) before enabling auto-failover flag. |
| **`ASM-10.3`** | `BM25` with heading-aware chunking meets `Recall@10` targets on MVP runbooks without dense vector embeddings (`Q10.42`, `Q10.50`). | Retrieval / Context Owner | Measure `Recall@10` on golden SRE query set; trigger `REV-10.3` hybrid vectors if recall misses target. |
| **`ASM-10.4`** | `$20 / 500k tokens / 50 calls` per incident accommodates Guided Random Access seeks without premature `Inconclusive` stops (`Q10.27`, `Q10.57`). | Platform / Inference Lead | Benchmark token/call distributions across 20+ replay incidents (`REV-10.1`, `REV-10.2`). |

### Key Cross-Artifact Conflict Resolutions
Full transcript conflict logs live in [Layer 10 Conversation Log](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/conversation%20log/layer_10_conversation_log.md#where-proposals-conflicted--how-resolved):
* **`Q10.4`, `Q10.5`, `Q10.7` (Scope & Privacy):** Managed external APIs (**Claude** primary, **GPT-4o** failover) are MVP default; **Tinker** (`§ 10.4`) is post-MVP only (data still leaves VPC), and **`vLLM` on rented GPUs** is strictly a compliance fallback per [Artifact 2](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/scope_and_constraints.md#L54).
* **`Q10.6`, `Q10.14`, `Q10.20`, `Q10.29` (Gateway & Budgets):** Timeouts (`2m`), `3+2` validation retries (never small-model JSON patching), atomic `budget_reservations`, and per-attempt `ModelResult` accounting live in our app/DB per [Artifact 7](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/data_and_interface_specification.md#L285) & [Artifact 9](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/agent_design_specification.md#L43).
* **`Q10.42`, `Q10.53`, `Q10.55` (Retrieval):** MVP uses **BM25** (deferring vector DBs to `REV-10.3`); deletions tombstone the live index while preserving immutable `ArtifactStorage` citations.

### Revisit Tracker (`revisit/layer_10_revisit_notes.md`)
* **`REV-10.1`:** Reconcile `$20` USD vs. `500k` tokens / `50` calls hard caps (`Q10.27`).
* **`REV-10.2`:** Calibrate Guided Random Access (`Map + Seek`) bucket size and page limits (`Q10.57`, `Q10.61`).
* **`REV-10.3`:** Trigger criteria for adding parallel dense vector search + RRF (`Q10.42`, `Q10.47–Q10.50`).
* **`REV-10.4`:** Post-MVP activation gates for `TinkerAdapter` and rented-GPU `vLLM` (`Q10.4`, `Q10.5`, `Q10.7`, `Q10.8`).

---

## Acceptance Checks Before Submission

- [x] **Every required section (`10.1–10.13`) is present and complete.**
- [x] **Every section lists the questions it answers, and every question (`Q10.1–Q10.64`) is mapped to at least one section.**
- [x] **Every `[Provisional]` assumption (`ASM-10.1–ASM-10.4`) has a named owner and validation condition.**
- [x] **Every conflict/disagreement across transcripts, models, and Artifacts 2/7/9 is recorded with its resolution.**
- [x] **Artifact is consistent with Artifacts 2, 7, and 9 (`REV-10.1–10.4` explicitly logged for deferred refinements).**
- [x] **Artifact produced via coding agent and saved in repository (`artifacts/inference_and_retrieval_specification.md`).**
