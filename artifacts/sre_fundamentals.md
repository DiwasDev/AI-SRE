# AI SRE Platform — Artifact 3: Incident and Evidence Catalog

**Layer 3 — SRE Fundamentals** · Built from: [PRD](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/product_requirement.md), [Scope & Constraints](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/scope_and_constraints.md), [Layer 3 Log](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/conversation%20log/layer_3_conversation_log.md)

---

## 3.1 Initial Alert
*Q3.9, Q3.10, Q3.31, Q3.33*

- **Intake:** Webhook push (real-time) + bounded REST pull (`API Gateway`).
- **Scope:** MVP automated triage handles **5xx server errors** only (`4xx` surges and network drops escalate).
- **Pre-Filter (\$0 LLM cost):** Deduplicate against active incidents first; declare only if $\ge 1$ condition holds; **notify humans in parallel on every declared incident** (including security/compliance breaches, while AI runs read-only investigation).

```text
Alert --> Active-Incident Duplicate? --Yes--> Link & drop ($0)
            | No
            v
     Pre-Filter ($0):
       [1] Error % (>5%) + min volume floor
       [2] Critical business path down (auth/checkout)
       [3] Complete unavailability (0% success)
       [4] Latency SLA breach (p95/p99 > threshold, even at 0% errors)
       [5] Security / compliance breach
            |-- None met --> Log & drop ($0)
            +-- Any met  --> Open Incident + Parallel Human Notify (< 2m summary)
```

---

## 3.2 Service Context
*Q3.1–Q3.5, Q3.22*

```mermaid
flowchart LR
    subgraph OOS["Out-of-Scope / Blocked"]
        E["1-4, 9: Browser, DNS, TLS, CDN, 4xx"]
        SEC["Raw .env, Secrets, Credentials (HARD BLOCK)"]
    end
    subgraph INS["In-Scope (Read-Only, Steps 5-7)"]
        S5["5. LB / Gateway"] --> S6["6. Python App"] <--> S7["7. DB Health & Allowlisted Config"]
    end
    E --> S5
    style INS fill:#dcfce7,stroke:#15803d,color:#000
    style OOS fill:#fee2e2,stroke:#b91c1c,color:#000
```

- **7-Stage Internal Pipeline:** `1. Route (404)` $\rightarrow$ `2. Auth (401)` $\rightarrow$ `3. Authz (403)` $\rightarrow$ `4. Validate (400)` $\rightarrow$ `5. Business Logic (500)` $\rightarrow$ `6. Dependencies (500/502/503)` $\rightarrow$ `7. Log & Respond`. Early failure halts later steps; `5xx` is a **clue, never proof** of config error.
- **Ingress & Monolith:** External callers hit one **HTTP REST API Gateway**; internal modules call each other **in-process** (Modular Monolith, **no internal gRPC**).
- **State Split:** Relational DB (durable) vs. Session Store (volatile) vs. Cookie (session ID only).
- **5 Severity Dimensions:** Endpoint criticality, error trend, user impact count, revenue loss (\$/min), and duration.

---

## 3.3 Logs
*Q3.3, Q3.17, Q3.20*

Logs capture **WHAT happened** (stack traces/context); metrics capture **HOW OFTEN** (scanning raw logs to count frequency is prohibited).

```json
{
  "timestamp": "2026-11-23T13:45:00.123Z",
  "log_level": "ERROR",
  "service_name": "python-web-app",
  "environment": "production",
  "release_version": "a1b2c3d",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "span_id": "00f067aa0ba902b7",
  "user_id": "usr_anon_98234",
  "event_description": "Unhandled exception reading configuration value",
  "stack_trace": "File 'app/config.py', line 42, in load_setting\nKeyError: 'TIMEOUT_MS'",
  "context": { "endpoint": "/checkout", "http_status": 500 }
}
```

- **Rules:** Anonymize `user_id`, redact secrets/PII before storage or LLM input, isolate `environment` (`production` vs. `sandbox`), and normalize legacy app logs via the Log Adapter (`request_id` fallback; `null` for missing fields).

---

## 3.4 Metrics
*Q3.11, Q3.18, Q3.20, Q3.21, Q3.23–Q3.25, Q3.28–Q3.29*

| Signal | Standard / Threshold | Diagnostic Rule |
| :--- | :--- | :--- |
| **Error Rate** | $(\text{Failed} / \text{Total}) \times 100$ by endpoint/status | Tracks partial (clustered) vs. 100% outage (`/health` check) |
| **Latency** | **p50, p95, p99** + TTFB *(averages banned)* | Detects slowdowns (e.g., $100\text{ ms} \rightarrow 8\text{ s}$) at `0%` errors |
| **CPU Saturation** | `Load Avg > Cores` **AND** `Run Queue > 0` (or cgroup throttled) | High CPU % alone is healthy; **correlation $\ne$ causation** (don't blindly advise scaling unless code/DB causes are ruled out) |
| **Memory / OOM** | Growth slope, GC pauses, swap, OOM kill (exit `137`) | Containers have **fixed** memory limits (no auto-scale) |
| **Queue Lag** | Queue depth, enqueue vs. dequeue rate, **Oldest Job Age** | Oldest Job Age measures true SLA breach |

- **Dashboard:** Loads in `< 3 s`; zoomable (5 min–30 days); per-service breakdown; drill-down to logs/traces.

---

## 3.5 Traces
*Q3.19, Q3.30, Q3.33*

```text
Gateway (creates trace_id) --[traceparent header]--> Service A (span) --> Service B (span)
```

- **Standard:** **OpenTelemetry SDK** + **W3C `traceparent`** propagated on all outbound HTTP calls (never start a new root trace when `traceparent` exists).
- **Usage:** Step 5 in cheapest-first collection—fetched only for sampled failing requests when logs are ambiguous.

---

## 3.6 Deployment Changes
*Q3.6–Q3.8, Q3.14, Q3.26*

- **Deploy Record (via automated CI/CD):** `timestamp`, `commit_sha`, `code_diff`, `sanitized_non_secret_config_diff` (raw `.env`/secrets blocked), `previous_stable_version_id`, `deployer`, `db_migrations` (backward-compatible).
- **Two Distinct Sandboxes:** `CI Pre-Deploy Staging Check` (release pipeline) $\ne$ `Agent Incident Sandbox` (isolated ephemeral container for incident fix validation).
- **Config vs. Code Isolation:** Diff non-secret config $\rightarrow$ match exact spike timestamp $\rightarrow$ confirm key in stack trace $\rightarrow$ test revert in Agent Sandbox. Use **Git Bisect** in sandbox for multi-commit releases.
- **Rollout & Auto-Rollback:** Forward production deploys require the post-sandbox human gate; **post-deploy metric decay triggers pre-authorized auto-rollback** via CI/CD, notifies humans, and re-opens investigation.

---

## 3.7 Expected Root Cause
*Q3.7, Q3.12, Q3.13, Q3.27*

- **Reference Scenario Root Cause:** Recent CI/CD deploy changed a non-secret configuration value while code remained valid, causing unhandled `HTTP 500` exceptions.
- **Correlation $\ne$ Causation:** Timing overlap (deploy + errors, or traffic spike + CPU saturation) is **correlating evidence only**. `HIGH` causal confidence requires direct proof (stack trace cites changed key/code, errors began at/after deploy, sandbox fix passes suites, alternatives ruled out).
- **Two-Track Resolution:** **Track A** (immediate mitigation/rollback) restores availability; **Track B** (sandbox-tested permanent fix) closes the incident only after baseline holds.

---

## 3.8 Supporting Evidence
*Q3.32–Q3.34*

- **Ports & Adapters (in-process, vendor-neutral):** `get_logs(service, start, end, cursor, limit, filters)`, `get_metrics(...)`, `get_traces(trace_id)`.
- **Two-Part Time Window + Pagination:** Compare baseline `[deploy - 30m, deploy]` vs. incident `[alert - 15m, now]` using **cursor pagination + hard item caps + signature deduplication** (prevents token/API blowups during 500 storms).

```text
Cheapest-First Order (stop advancing once root cause is confirmed):
  1. Alert Metadata ($0) -> 2. Deploy Record -> 3. Aggregate Metrics
  -> 4. Filtered/Paginated ERROR Logs -> 5. Sampled Traces -> 6. Runbooks -> 7. Evidence Gap Report
```

- **5 Ranked Deploy Confirmations (strongest first; #1 or #3 required with #2):** (1) Stack trace names changed code/config key, (2) First error at/after deploy, (3) Error specific to changed path, (4) Absent in pre-deploy baseline, (5) No concurrent infra/traffic/dependency event.

---

## 3.9 Contradicting Evidence
*Q3.2, Q3.10, Q3.35*

- **5 Ranked Deploy Disproofs (strongest first):** (1) Same errors existed **before** deploy, (2) Stack trace hits unchanged code/dependency, (3) All services degraded together (infra/network), (4) Config-only deploy vs. unrelated code failure, (5) Reproduces on build without deploy.
- **Pivot Rule:** Immediately pivot to the next hypothesis (code/DB contention, traffic overload correlation, dependency outage, or out-of-scope edge tier) without prescribing unverified scaling actions.

---

## 3.10 Expected Escalation Behavior
*Q3.12, Q3.15, Q3.16, Q3.36, Q3.37*

### Categorical Confidence Labels *(replaces `%` thresholds)*

| Label | Criteria | Action |
| :--- | :--- | :--- |
| **`HIGH`** | Direct causal link + timing + sandbox pass + alternatives ruled out | Send report to post-sandbox human gate (`Approve / Revise / Reject`) |
| **`MEDIUM`** | Correlating timing/pattern, but no direct proof or sandbox pass yet | Gather targeted evidence / test; never claim causation |
| **`LOW / INCONCLUSIVE`** | Missing/blocked telemetry, contradictions, or multiple uneliminated causes | Escalate with gap report (or enter `WaitingForProvider`) |

### Provider Outage (`WaitingForProvider`) & Stop Triggers

- **Provider Down:** Retry (`1s, 2s, 4s`) $\rightarrow$ pull fallback sources (CI/CD, Git, error webhook, cached data with staleness warning). If **inconclusive**: **notify human immediately** and enter **`WaitingForProvider`** (\$0 LLM cost, excluded from 15-min active reasoning cap). **Poll continuously while incident is open** and auto-resume if monitoring recovers.
- **Active Stop Triggers:** `15-min active reasoning cap`, `hypothesis exhaustion / LOW`, `per-incident cost cap` (freeze + notify on-call), or `out-of-scope / blocked secret file`. Every stop emits an **Immutable Handoff Ledger** (hypotheses, evidence, gaps, next action).
- **Risk-Scaled Post-Sandbox Gate (Zero Babysitting):** **Assisted Mode** stops after proposal for manual fix; **Full Agent Mode** gates production deploy on human `Approve / Revise / Reject` *after* sandbox passes (designated engineer for lower-risk reversible; **senior engineer / named risk-owner** for irreversible or high-risk).

```mermaid
stateDiagram-v2
    [*] --> Detected
    Detected --> Deduplicated: Active match ($0)
    Deduplicated --> [*]
    Detected --> Investigating: Pre-filter pass + parallel human notify
    Investigating --> WaitingForProvider: Provider down & inconclusive (notify human)
    WaitingForProvider --> Investigating: Provider recovers while open
    WaitingForProvider --> Closed: Human closes / takes over
    Investigating --> Escalated: 15m active cap / cost cap / LOW / OOS
    Escalated --> [*]
    Investigating --> SandboxTesting: Diagnosis + FixProposed
    SandboxTesting --> SandboxTesting: Fail (retry within limit)
    SandboxTesting --> AwaitingHumanReview: Pass (HIGH confidence)
    AwaitingHumanReview --> SandboxTesting: Revise
    AwaitingHumanReview --> Escalated: Reject
    AwaitingHumanReview --> Deployed: Approve (gradual rollout)
    Deployed --> Verifying: Watch baseline window
    Verifying --> RolledBack: Decay (auto-rollback)
    RolledBack --> Investigating: Notify & re-open
    Verifying --> Closed: Baseline held
    Closed --> [*]
```

---
Human can also choose takeover which stops the agent and human takerover then.

## Layer 3 Requirements & Assumptions Register

| ID | Item | Type | Owner | Validation |
| :--- | :--- | :---: | :---: | :--- |
| **REQ-3.1** | OpenTelemetry + W3C `traceparent` propagation | Req | Tech Lead | Multi-service test (Sprint 2) |
| **REQ-3.2** | In-process Ports & Adapters + paginated queries (no gRPC) | Req | Tech Lead | Mock adapter tests (Sprint 2) |
| **REQ-3.3** | Append-only state machine incl. `WaitingForProvider` | Req | Tech Lead | Audit transition tests (Sprint 2) |
| **REQ-3.4** | Hard block on `.env`, credentials & secrets | Req | Tech Lead | Negative security tests (Sprint 2) |
| **REQ-3.5** | \$0 pre-filter/dedup + parallel human notify on every incident | Req | Tech Lead | 100-alert noise test (Sprint 2) |
| **ASM-3.1** | Logs normalized by adapter (`environment`, `release_version`) | Asm | Tech Lead | Test copy fault run (Sprint 2) |
| **ASM-3.2** | CI/CD exposes deploy & sanitized config diffs | Asm | DevOps | Webhook payload test (Sprint 3) |
| **ASM-3.3** | App supports pre-authorized gradual/canary rollback | Asm | DevOps | Staging rollback test (Sprint 3) |
| **ASM-3.4** | Monitoring API exposes p50/p95/p99 & paginated logs | Asm | DevOps | API query validation (Sprint 3) |
| **ASM-3.5** | Org defines volume floor, latency SLA & criticality tags | Asm | Eng Mgr | Threshold sign-off (Sprint 1) |