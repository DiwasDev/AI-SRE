# AI SRE Platform — Artifact 1: Product Requirements Document

**Layer 1 — Problem Discovery** · Built from: None · *Updated with team decisions, Claude/ChatGPT review, and approved workflow changes*

> **Layer Focus:** People, behaviour, and outcomes. No technologies, frameworks, databases, models, or vendors are specified here.

---

## Reference Scenario

Every section in this document—and every subsequent artifact—is anchored to this scenario:

1. An organization operates a Python web application.
2. An engineer deploys a new version.
3. The deployment changes a configuration value.
4. The application starts returning HTTP 500 errors.
5. The monitoring system detects the incident.

```mermaid
flowchart LR
    A["Python web app<br/>in production"] --> B["Engineer deploys<br/>new version"]
    B --> C["Deploy changes<br/>configuration value"]
    C --> D["App returns<br/>HTTP 500 errors"]
    D --> E["Monitoring detects<br/>incident"]
    style E fill:#fde68a,stroke:#b45309,color:#000
```

---

## 1. Problem Statement

*Addresses: Q1.1, Q1.3, Q1.6, Q1.7, Q1.8*

Engineers responding to production incidents spend most of their time manually gathering evidence, assessing impact and load, forming hypotheses, diagnosing, and trial-patching—rather than making the high-judgment decisions that require human expertise. Three compounding issues drive this:

1. **Alert quality is unmeasured.** Teams decide which alerts are worth solving by gut feel, often without written criteria. Measuring what share of incoming alerts clear a real bar for action is the first step toward separating real incidents from noise.
2. **Diagnostic evidence is scattered.** Information needed to identify root cause—logs, metrics, deployment history, and connected or dependent services—lives across separate systems. Gathering it and assessing impact/load manually is slow.
3. **Familiar symptoms can mask new causes.** Similar symptoms do not guarantee the same root cause. An incorrect diagnosis leads to an unnecessary fix that resolves nothing, can introduce a new failure, and prolongs the outage while business impact, user frustration, and 2 AM team burnout grow.

> **Core problem:** The end-to-end loop from incident detection to verified recovery—evidence gathering, impact/load assessment, diagnosis, and trial patching—is manual, slow, and error-prone. We are building an **autonomous incident-response agent** (not a Q&A assistant) operating inside explicit human-approved boundaries for production changes.

```mermaid
flowchart TD
    P["Core Problem: Detect-to-Verified-Recovery Loop Is Manual, Slow & Error-Prone"]
    P --> P1["1. Unmeasured alert quality<br/>Triaged by gut feel, no written criteria"]
    P --> P2["2. Scattered evidence & manual load assessment<br/>Logs, metrics, deploys, dependent services"]
    P --> P3["3. Familiar symptoms, new causes<br/>Trial-and-error fixes extend outage & risk"]
    P1 --> I["Outcome: Prolonged downtime, business loss, 2 AM team burnout"]
    P2 --> I
    P3 --> I
    style P fill:#fecaca,stroke:#b91c1c,color:#000
    style I fill:#fde68a,stroke:#b45309,color:#000
```

---

## 2. Target Users

*Addresses: Q1.2, Q1.4, Q1.15*

| User Role | Responsibility in the Incident Lifecycle |
|---|---|
| **Designated Engineers (Standard Approvers)** | Review the post-sandbox report (**Approve / Revise / Reject**) for lower-risk, reversible changes, or execute fixes manually in Assisted Mode. No step-by-step babysitting required. |
| **Senior Engineers / Named Risk-Owners** | Approve irreversible or higher-risk changes (based on risk, test coverage, and reversibility) and handle timeout escalations. |
| **Engineering Management & Stakeholders** | Authorize elevated risk thresholds and evaluate whether measurable outcomes justify continued investment. |

### Trust Requirements for Adoption

Engineers do not trust an automated agent with production incidents by default. Adoption requires three non-negotiable guarantees:

- **Visible evidence:** A clear track record of past decisions and outcomes, backed by cited sources.
- **Explicit controls:** No unsupervised production changes; human approval gates every production deployment after sandbox validation succeeds.
- **Reversibility guarantees:** Automatic rollback on post-deployment metric decay, with a rollback path required for every change.

```mermaid
flowchart LR
    subgraph Users
        U1["Designated Engineer<br/>Post-sandbox review (lower-risk) / Assisted Mode"]
        U2["Senior Engineer / Risk-Owner<br/>Irreversible or high-risk approval & escalation"]
        U3["Management / Stakeholders<br/>Risk thresholds & ROI evaluation"]
    end
    subgraph Trust["Trust Guarantees"]
        T1["Visible evidence & sources"]
        T2["Explicit post-sandbox human gate"]
        T3["Auto-rollback on decay"]
    end
    U1 --> T1
    U2 --> T2
    U3 --> T3
    T1 --> A["Agent Adoption"]
    T2 --> A
    T3 --> A
```

---

## 3. User Journey

*Addresses: Q1.4, Q1.5, Q1.6, Q1.7, Q1.20, Q1.21, Q1.22*

### Current Manual Journey

1. Alert fires; engineer acknowledges it.
2. Engineer determines which service is affected and who owns it.
3. Engineer correlates recent deployments and configuration changes with incident timing.
4. Engineer reviews logs, metrics, and dependent services and assesses load/impact.
5. Engineer forms and tests a hypothesis via trial-and-error patching.
6. Engineer communicates status to stakeholders throughout.

Most of this effort is **searching, load/impact assessment, and coordinating rather than reasoning**—the repetitive work the agent takes over.

### Target End-to-End Journey (Reference Scenario)

1. **Detect:** Monitoring detects HTTP 500 errors following the config-changing deployment and alerts the agent.
2. **Deduplicate & Parallel Notify:** Agent checks whether an active incident already matches the same service and symptom. If duplicate, it links the alert to the existing incident and stops; if new, it opens an incident and **immediately notifies the responsible human team in parallel** with investigation (on every declared incident, including security/compliance alerts, so humans are never unaware).
3. **Investigate (Read-Only):** Agent collects bounded, read-only evidence (logs, metrics, recent deploy/sanitized non-secret config changes, impact/load assessment—strictly excluding confidential/secret files), emits an early summary, and separates **correlating evidence** from proven causation (never prescribing scaling or fixes from correlation alone until alternatives are ruled out). If monitoring is unavailable and fallback clues are inconclusive, it alerts the human immediately and waits/polls until monitoring recovers while the incident remains open (`WaitingForProvider`).
4. **Propose Diagnosis & Sandbox Test:** Agent proposes a diagnosis and fix, applies the fix in an isolated sandbox, verifies the initial error is gone, and runs test suites. On sandbox failure, it refines the fix (up to a bounded limit before escalating).
5. **Human Approval Gate (Zero Babysitting):** Once sandbox validation passes, the agent delivers a consolidated report (evidence, diagnosis, proposed fix, sandbox results) to the appropriate human approver—scaled by risk, coverage, and reversibility. The human chooses **Approve**, **Revise** (with feedback), or **Reject** (human takes over).
6. **Gradual Rollout & Decay Watch:** Upon approval, the agent performs a gradual production rollout (where supported) with rollback ready. If metrics decay during the observation window, the agent **automatically rolls back**, notifies the human, and returns to investigation.
7. **Verify & Close:** If the agreed baseline holds for the full observation window with no new errors, the agent closes the incident.
8. **Full Audit Log:** Every retrieval, source, decision, sandbox result, approval, and rollout outcome is logged throughout the lifecycle.

```mermaid
flowchart TD
    D["1. Detect alert"] --> DUP{"2. Duplicate of<br/>active incident?"}
    DUP -- Yes --> LINK["Link to existing incident & stop"]
    DUP -- No --> INV["3. Investigate (read-only)<br/>logs, metrics, deploys, impact"]
    INV --> EVID{"Enough evidence?"}
    EVID -- No --> ASK["Report gaps & ask human"]
    EVID -- Yes --> DIAG["4. Propose diagnosis & fix"]
    DIAG --> SB["Apply & run test suites<br/>in isolated sandbox"]
    SB --> SBP{"Sandbox passed?"}
    SBP -- No --> DIAG
    SBP -- Yes --> HUM{{"5. Human reviews report:<br/>Approve / Revise / Reject"}}
    HUM -- Revise --> DIAG
    HUM -- Reject --> MAN["Hand over to human"]
    HUM -- Approve --> DEP["6. Gradual production rollout<br/>(rollback ready)"]
    DEP --> MON{"7. Baseline held<br/>for agreed window?"}
    MON -- "Decay detected" --> RB["Auto-rollback & notify human"] --> INV
    MON -- "Healthy & held" --> CLOSE(["Close incident + full audit log"])

    style HUM fill:#fde68a,stroke:#b45309,color:#000
    style RB fill:#fecaca,stroke:#b91c1c,color:#000
    style CLOSE fill:#bbf7d0,stroke:#15803d,color:#000
```

### Sequence View (Reference Scenario)

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Deployer
    participant App as Python Web App
    participant Mon as Monitoring
    participant Ag as AI SRE Agent
    participant SB as Isolated Sandbox
    actor Hum as Human Approver
    participant Prod as Production

    Dev->>App: Deploy new version (config changed)
    App-->>Mon: HTTP 500 errors
    Mon->>Ag: Alert: incident detected
    Ag->>Ag: Deduplicate against active incidents
    Ag->>Hum: Notify new incident (early impact summary)
    Ag->>App: Gather read-only logs, metrics & deploy history
    Ag->>Ag: Diagnose root cause & propose fix
    Ag->>SB: Apply fix & run test suites (autonomous)
    SB-->>Ag: Initial error gone & test suites passed
    Ag->>Hum: Send report (Approve / Revise / Reject)
    Hum-->>Ag: Approve
    Ag->>Prod: Gradual rollout (rollback ready)
    Ag->>Mon: Monitor baseline over agreed window
    alt Metric decay detected
        Ag->>Prod: Auto-rollback
        Ag->>Hum: Notify rollback & re-open investigation
    else Baseline held
        Ag->>Hum: Close incident with full audit log
    end
```

---

## 4. Core Use Cases

*Addresses: Q1.9, Q1.10, Q1.11, Q1.12, Q1.13, Q1.14*

| ID | Use Case | Key Behaviour & Outcome |
|---|---|---|
| **UC1** | **Alert Deduplication & Immediate Triage** | Deduplicate repeated alerts against active incidents; for new incidents, identify originating service, assess impact/load, and emit an early summary. |
| **UC2** | **Autonomous Investigation & Sandbox Verification** | Gather read-only evidence, diagnose root cause, propose a fix, apply it in an isolated sandbox, and run test suites—without human babysitting. |
| **UC3** | **Assisted Mode (Human-Executed Fix)** | Agent stops after evidence collection, diagnosis, and fix proposal; the human reviews and applies the change manually. |
| **UC4** | **Full Agent Mode with Risk-Scaled Post-Sandbox Gate** | Human enters only after sandbox validation succeeds, choosing **Approve**, **Revise**, or **Reject**. Approval authority scales by risk, coverage, and reversibility (senior engineer / named risk-owner for irreversible or high-risk changes). |
| **UC5** | **Gradual Rollout, Auto-Rollback & Independent Verification** | Roll out gradually where supported; auto-rollback and re-investigate on metric decay; close only after the agreed baseline holds over the agreed window. |
| **UC6** | **Honest Behaviour Under Incomplete Telemetry** | When evidence is insufficient to establish root cause, state so explicitly, list what is missing, report confidence, and request the specific missing information rather than guessing. |

```mermaid
flowchart LR
    A["Detect & Deduplicate"] --> B["Investigate & Propose"]
    B --> M{"Operating Mode"}
    M -- "UC3: Assisted Mode" --> H1["Human applies fix manually"]
    M -- "UC4: Full Agent Mode" --> S["Autonomous Sandbox Test"]
    S --> G{{"Single Human Gate<br/>(Approve / Revise / Reject)"}}
    G -- "Lower risk / reversible" --> R1["Designated Engineer"]
    G -- "Irreversible / high risk" --> R2["Senior Engineer / Risk-Owner"]
    R1 --> P["UC5: Gradual Deploy, Watch & Verify"]
    R2 --> P
    style G fill:#fde68a,stroke:#b45309,color:#000
```

---

## 5. Product Boundaries

*Addresses: Q1.11, Q1.19, Q1.22*

```mermaid
flowchart LR
    subgraph MAY["Agent MAY (Autonomous, No Babysitting)"]
        M1["Detect & deduplicate alerts"]
        M2["Gather read-only evidence & assess impact"]
        M3["Propose diagnosis & fix"]
        M4["Test fix & run suites in isolated sandbox"]
        M5["Auto-rollback on post-deploy metric decay"]
    end
    subgraph GATED["Requires Human Approval (Post-Sandbox)"]
        G1["Deploy to production / merge code"]
        G2["Lower-risk reversible: designated engineer"]
        G3["Irreversible / high-risk: senior engineer"]
    end
    subgraph PROHIBITED["Agent MAY NOT"]
        X1["Deploy to prod without sandbox pass & approval"]
        X2["Apply any change without rollback path"]
        X3["Close incident on its own claim alone"]
    end
    style MAY fill:#bbf7d0,stroke:#15803d,color:#000
    style GATED fill:#fde68a,stroke:#b45309,color:#000
    style PROHIBITED fill:#fecaca,stroke:#b91c1c,color:#000
```

- **Autonomous (no babysitting):** Detect, deduplicate, gather read-only evidence, diagnose, propose fixes, test in an isolated sandbox, and auto-rollback if post-deploy metrics decay.
- **Human-gated (post-sandbox only):** Merging code or deploying to production. No change bypasses sandbox verification. Approval authority scales by risk, coverage, and reversibility—with senior engineers / named risk-owners required for irreversible or high-risk changes.
- **Prohibited:** Production deployment without prior sandbox validation and human approval; any change lacking a rollback path; closing an incident without holding the agreed baseline over the observation window.

---

## 6. Success Definition

*Addresses: Q1.16, Q1.17, Q1.18*

### Minimum Viable Product (6-Month / Small-Budget Scope)

Apply a Pareto cut: build a **thin, working, end-to-end slice** across the core incident lifecycle (**Detect (+ basic dedup) → Investigate → Propose Diagnosis → Sandbox Test → Human Approve & Deploy → Verify (+ rollback on decay)**) rather than deep coverage of any single stage. Assisted Mode is naturally supported as an early exit after diagnosis/fix proposal.

```mermaid
flowchart LR
    D["Detect + Dedup"] --> I["Investigate"] --> P["Propose & Sandbox Test"] --> A["Human Approve"] --> DP["Gradual Deploy"] --> V["Verify / Rollback"]
    note["MVP: Thin slice across ALL stages<br/>(breadth over depth)"] -.-> D
    note -.-> V
    style note fill:#e0e7ff,stroke:#4338ca,color:#000
```

### End-to-End Stakeholder Demonstration

Run live on the Reference Scenario: HTTP 500s trigger an alert → agent deduplicates and opens incident → agent gathers read-only evidence and diagnoses the config change → agent applies fix in sandbox and passes test suites → human reviews report and approves → agent deploys to production → baseline holds over the observation window → incident closes with full audit log.

### Measurable Outcomes for Management

| Bucket | Metrics |
|---|---|
| **Time** | Time-to-resolve, downtime reduced, mean-time-to-recovery (MTTR) |
| **Cost** | Engineering hours saved, estimated return on investment (ROI) |
| **Resources** | Fewer engineers pulled into manual investigation and triage |

Initial estimates serve as the baseline to justify investment; actual MVP performance is measured against those estimates. *(Open item: exact target numbers and management's investment bar remain to be defined.)*

---

## 7. Explicit Non-Goals

- **No unsupervised production deployment:** The agent does not deploy, merge, or modify production without prior sandbox validation and explicit human approval.
- **No continuous human babysitting:** Engineers are not required to supervise investigation or sandbox testing step-by-step; human review happens at the post-sandbox report gate (or when using Assisted Mode).
- **No unverified minor-change bypass:** Reversible or lower-risk changes still go through sandbox testing and post-sandbox approval rather than skipping validation.
- **No self-certified resolution:** The agent does not close an incident on its own claim alone; the agreed baseline must hold over the agreed window.
- **No deep single-stage build in MVP:** The first release prioritizes end-to-end breadth across the lifecycle over depth in any one stage.

---

## Incident Lifecycle State Model

```mermaid
stateDiagram-v2
    [*] --> Detected
    Detected --> Deduplicated: Matches active incident
    Deduplicated --> [*]
    Detected --> Investigating: New incident opened & team notified
    Investigating --> NeedsMoreData: Evidence incomplete
    NeedsMoreData --> Investigating: Missing info supplied
    Investigating --> DiagnosisProposed
    DiagnosisProposed --> FixProposed
    FixProposed --> SandboxTesting: Apply fix & run suites in sandbox
    SandboxTesting --> FixProposed: Sandbox failed (within retry limit)
    SandboxTesting --> AwaitingHumanReview: Sandbox passed
    AwaitingHumanReview --> FixProposed: Human requests Revise
    AwaitingHumanReview --> HandedToHuman: Human chooses Reject
    HandedToHuman --> [*]
    AwaitingHumanReview --> Deployed: Human chooses Approve (gradual rollout)
    Deployed --> Verifying: Watch agreed baseline window
    Verifying --> RolledBack: Metric decay detected
    RolledBack --> Investigating: Notify human & re-open
    Verifying --> Closed: Baseline held for window
    Closed --> [*]
```

---

## Assumptions Carried Forward (Provisional)

| Assumption | Status | Owner | Validation Condition |
|---|---|---|---|
| Documented qualifying criteria for deciding whether an alert is worth solving exist in the organization | Reclassified as **known, not assumption** | Unassigned | Confirm against the target organization's documentation once chosen |
| Existing incident history is relevant but may be incomplete or only partially cover new issue types | Provisional | Unassigned | Check completeness/quality of historical data once a real data source is available |
| Appropriate approvers (designated engineers and senior risk-owners) exist and are reachable asynchronously | Provisional | Unassigned | Confirm org chart and escalation policy for the target organization |
| An isolated sandbox environment with representative test suites can reproduce production config failures | Provisional | Unassigned | Confirm sandbox parity in Layer 6 (System Architecture) |
| Production supports gradual rollout and fast automated rollback on metric decay | Provisional | Unassigned | Confirm deployment capabilities in Layer 6 (System Architecture) |
| Monitoring and logging exist for all components, though completeness is not guaranteed | Provisional | Unassigned | Confirm during Layer 7 (Data, APIs and Events) |

---

## Key Disagreements & Resolutions (Claude vs. ChatGPT Review)

1. **Qualifying criteria (assumption vs. known):** ChatGPT treated alert-qualifying criteria as an unverified assumption; Claude argued such criteria exist in some form in any real organization and should be verified as a known fact. **Resolved:** Reclassified as a known fact to verify.
2. **Approval model (fixed role vs. risk-scaled post-sandbox gate):** Original draft assumed a single named owner with backup; later discussion explored an on-duty minor-reversible bypass, which was **retired**. **Resolved:** Zero babysitting during investigation/sandbox; human enters once after sandbox success, with approval authority scaled by risk, coverage, and reversibility (senior engineer for irreversible or high-risk changes).

---

## Status

- **Required sections:** 7 of 7 complete.
- **Outstanding before sign-off:**
  - [ ] Assign owners to the provisional assumptions above
  - [ ] Confirm management's quantitative ROI/MTTR bar
  - [ ] Team sign-off

**Reviewed by:** _____________________ **Date:** _____________________
