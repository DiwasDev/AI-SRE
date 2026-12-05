# AI SRE (Slice 0)

Canonical domain vocabulary for automated incident intake, bounded investigation, isolated verification, and human-gated recovery.

## Language

**Alert**:
An inbound monitoring signal reporting an observed symptom on a service route at a point in time.
_Avoid_: Event, alarm, ping

**Incident**:
A tracked outage record opened from a qualifying **Alert**, grouping duplicate **Alerts** for the same organization, service, symptom, and route.
_Avoid_: Ticket, case, issue

**EvidenceBundle**:
The bounded, read-only, secret-scrubbed collection of logs and allowlisted code or config diffs gathered for an **Incident**.
_Avoid_: Context dump, telemetry blob

**SecretChangeSignal**:
Opaque deploy metadata indicating that a restricted secret or environment file changed without revealing key names or values.
_Avoid_: Env diff, secret leak

**ConfidenceRank**:
A qualitative certainty tier (`HIGH`, `MEDIUM`, or `LOW`) grounded in cited **EvidenceBundle** items and **SandboxRun** proof rather than numeric percentages.
_Avoid_: Probability, percentage score

**AbstentionReport**:
A structured handover emitted instead of a patch whenever an **Incident** cannot be safely diagnosed (`LOW` **ConfidenceRank** or missing proof), listing what was checked, why investigation stopped, ruled-out paths, and a human starting point.
_Avoid_: Bare failure, raw error

**SandboxRun**:
An isolated verification pass confirming whether the target symptom reproduces and whether a candidate patch clears both error scans and tests.
_Avoid_: Staging deploy, live test

**HumanGate**:
The mandatory post-sandbox decision point where an engineer chooses `Approve`, `Revise`, or `Reject` before any deterministic change runs outside the sandbox.
_Avoid_: Auto-deploy, AI rollout

**AuditStore**:
The deterministic, append-only provenance log recording every **Alert**, **EvidenceBundle**, **SandboxRun**, **AbstentionReport**, and **HumanGate** decision.
_Avoid_: LLM memory, chat log
