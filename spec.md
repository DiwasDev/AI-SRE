# AI SRE — Living Specification

> **Status:** Layer 1 (Problem Discovery) settled. Refined progressively as each layer is resolved.

---

## 1. Problem & Goal

On-call engineers lose incident time manually gathering scattered logs, metrics, and deploy/config history, forming hypotheses, and trial-patching under pressure.

In **v1**, the agent handles that repetitive investigation and sandbox verification loop for a simulated e-commerce web app, then hands a verified fix to a single human approver to approve or reject.

---

## 2. Minimal v1 Flow

```mermaid
flowchart TD
    A["Alert fires (simulated e-commerce app)"] --> B["Investigate (bounded, read-only)<br/>logs, metrics, recent non-secret deploy/config changes"]
    B --> C{"Enough evidence?"}
    C -- No --> STOP1(["Stop & report missing evidence (no guessing)"])
    C -- Yes --> D["Propose diagnosis & fix (cited sources)"]
    D --> E["Test fix in isolated sandbox"]
    E --> F{"Sandbox passed?"}
    F -- "No (within retry limit)" --> D
    F -- "No (retries exhausted)" --> STOP2(["Stop & report failed attempts"])
    F -- Yes --> G{{"Human Gate: Approve or Reject"}}
    G -- Reject --> H(["Stop & hand over to human"])
    G -- Approve --> I["Apply fix directly to simulated prod app"]
    I --> HC{"Post-apply health check passed?"}
    HC -- Yes --> J(["Save run record & finish"])
    HC -- No --> STOP3(["Stop & report post-apply failure"])

    style G fill:#fde68a,stroke:#b45309,color:#000
    style STOP1 fill:#fecaca,stroke:#b91c1c,color:#000
    style STOP2 fill:#fecaca,stroke:#b91c1c,color:#000
    style STOP3 fill:#fecaca,stroke:#b91c1c,color:#000
    style J fill:#bbf7d0,stroke:#15803d,color:#000
```

---

## 3. v1 Requirements (Layer 1 Settled)

1. **One alert = one incident run.** No alert deduplication or batching in v1.
2. **Bounded, read-only investigation.** Read logs, metrics, and sanitized non-secret deploy/config diffs for the affected service; never read secrets.
3. **Honest failure on missing evidence.** If monitoring/logs are missing or inconclusive, stop immediately and state what is missing—never guess and never poll in the background.
4. **Sandbox verification with bounded retries.** Test every proposed fix in an isolated sandbox before asking a human. On failure, refine the hypothesis/fix up to a fixed retry limit; if retries exhaust, stop and report.
5. **Single human gate (`Approve` / `Reject`).** Present one consolidated report (cited evidence, diagnosis, proposed fix, sandbox result). No step-by-step babysitting, no `Revise` loop, no multi-tier approver routing.
6. **Direct apply + post-apply health check.** On `Approve`, apply the verified fix directly to the simulated production app, then run a short health check to confirm the app is healthy and errors stopped. If the health check fails, stop and report the failure to the human (no GitHub PRs, no CI/CD, no gradual rollout, no auto-revert).
7. **Run trace.** Record evidence citations, diagnosis, sandbox results, human decision, apply outcome, and health check result.

---

## 4. v1 Demo & Verification Scenarios

| Scenario | Trigger | Expected Outcome |
|---|---|---|
| **S1: Config-induced HTTP 500** | Simulated e-commerce app deploy changes a config value, causing HTTP 500s | Agent investigates, finds config change, verifies fix in sandbox, gets `Approve`, applies fix to simulated prod app, and confirms recovery via post-apply health check |
| **S2: Incomplete telemetry** | Alert fires while logs or deploy history are missing/unavailable | Agent stops without guessing and reports the exact missing evidence |

---

## 5. Explicitly Deferred to Later Layers

- **Intake & Triage:** Alert deduplication, parallel early human notifications, traffic/load impact assessment, `WaitingForProvider` background polling.
- **Approval Workflow:** Multi-tier risk-scaled approvers (Designated vs. Senior Risk-Owner), escalation timeouts, `Revise` feedback loop, separate Assisted Mode.
- **Deployment & Rollback:** GitHub PR creation, CI/CD triggers, gradual/canary traffic rollout, post-deploy observation window, auto-rollback on metric decay.
- **Analytics & Failure Breadth:** Management ROI/MTTR tracking, alert-quality scoring, non-config failure classes (DB failures, scaling, deep code bugs).

---

## 6. Layer Progression Log

- **Layer 1 (Problem Discovery):** Settled minimal v1 loop, single human gate, direct apply to simulated e-commerce app, and deferred scope bloat. *(Source rough note: `artifacts/product_requirement.md`)*
