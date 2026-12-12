# AI SRE Platform — Artifact 11: Safe Remediation Specification

**Layer 11 — Patch Generation, Sandboxing, Approval and Execution** · Built from [Artifact 5: Threat Modeling](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/threat_modeling.md), [Artifact 8: Workflow Specification](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/WORKFLOW%20SPECIFICATION.md), and [Artifact 9: Agent Design Specification](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/agent_design_specification.md) *(with schema/API alignment to [Artifact 3](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/sre_fundamentals.md), [Artifact 4](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/requirement_specification.md), [Artifact 7](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/artifacts/data_and_interface_specification.md), and [ADR-12](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/adr/ADR-12-composite-sha256-patch-and-state-fingerprint.md))* · *Compiled from [Layer 11 Conversation Log](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/conversation%20log/layer_11_conversation_log.md) · Revisit items tracked in [Layer 11 Revisit Notes](file:///c:/Users/diwas/OneDrive/Desktop/Projects/ai-sre/revisit/layer_11_revisit_notes.md).*

---

## Executive Summary & Deliverable Traceability

Layer 11 enforces **end-to-end separation of duties** across remediation: the AI (`worker` / `PatchSkill`) proposes minimal diffs, deterministic host code compiles and tests them inside a secret-free networkless sandbox (`SandboxVerifySkill`), an authenticated peer human signs off on a cryptographically pinned digest (`api` Human Gate), an isolated release process (`executor`) reloads immutable records and dispatches idempotent production writes, and a separate deterministic verifier (`verify_canary_recovery`) validates multi-dimensional recovery or triggers pre-authorized rollback. **No single component may both propose and authorize a production change.**

```mermaid
flowchart LR
    A5["Artifact 5: Threat Model<br/>(Trust Zones, H_0, 0-Secret Sandbox, RBAC)"] --> A11["Artifact 11: Safe Remediation Spec<br/>(Patch, Sandbox, Gate, Executor, Verify, Rollback)"]
    A8["Artifact 8: Workflow Spec<br/>(Temporal Queues, OCC, Reconciliation)"] --> A11
    A9["Artifact 9: Agent Design Spec<br/>(PatchSkill, SandboxVerifySkill, Tool Tiers)"] --> A11
```

| Required Section | Layer 11 Questions Answered | Primary Focus |
| :--- | :--- | :--- |
| **[§ 11.1 Patch Schema](#111-patch-schema)** | Q11.1, Q11.4, Q11.6, Q11.7, Q11.10–Q11.12 | `PatchPackage`, hunk rationales, path boundaries, `<= 3` bounded candidates |
| **[§ 11.2 Diff and Hashing Strategy](#112-diff-and-hashing-strategy)** | Q11.2, Q11.3, Q11.5, Q11.8, Q11.9 | Deterministic `git diff -U3` compilation, `H_0` composite SHA-256, drift/tamper checks |
| **[§ 11.3 Sandbox Threat Model](#113-sandbox-threat-model)** | Q11.13, Q11.14, Q11.21–Q11.23, Q11.31–Q11.34 | Zero prod secrets, no `docker.sock`, host pre-staging, kernel vs. gVisor/Firecracker |
| **[§ 11.4 Resource Isolation](#114-resource-isolation)** | Q11.14–Q11.21, Q11.24–Q11.30 | Namespaces (`mnt/pid/net/ipc`), host cgroups v2, `--cap-drop=ALL`, `--tmpfs`, reaper |
| **[§ 11.5 Trusted Test Harness](#115-trusted-test-harness)** | Q11.6, Q11.12, Q11.35–Q11.48 | 4-step `Fail-Before -> Pass-After`, `:ro` test mount, flake rules, Claim-Check `SANDBOX_REPORT` |
| **[§ 11.6 Approval API](#116-approval-api)** | Q11.49, Q11.53–Q11.56, Q11.58, Q11.60–Q11.64 | Dossier contract, digest-only `POST /approve`, OCC race handling, `REVOKED` & audit tuple |
| **[§ 11.7 Authorization Matrix](#117-authorization-matrix)** | Q11.49–Q11.52, Q11.57, Q11.59, Q11.66 | AuthN vs. AuthZ, `Viewer/Approver/Admin` split, peer check, runtime IAM/policy revalidation |
| **[§ 11.8 Immutable Action Schema](#118-immutable-action-schema)** | Q11.67, Q11.68, Q11.70, Q11.91 | `proposed_actions`, `action_operations`, deterministic `operation_id`, `rollback_spec` |
| **[§ 11.9 Dispatcher Contract](#119-dispatcher-contract)** | Q11.65–Q11.69, Q11.73, Q11.78 | `executor` (`Tier 4`) pre-flight gates, DB reload, rev A/B CAS lock, At-Most-Once rules |
| **[§ 11.10 Idempotency Ledger](#1110-idempotency-ledger)** | Q11.70–Q11.72, Q11.74, Q11.77 | Write-ahead `execution_attempts`, target `idempotency_key` + `request_sha256` ledger |
| **[§ 11.11 Reconciliation Strategy](#1111-reconciliation-strategy)** | Q11.74–Q11.78 | Timeout ambiguity, `probe_external_deployment` (`2s->4s->8s`), `ORPHANED_AMBIGUOUS` freeze |
| **[§ 11.12 Verification Predicates](#1112-verification-predicates)** | Q11.79–Q11.88, Q11.92 | Independent LLM-free verifier, `15–30m` window, `<= +5%` SLOs, `INCONCLUSIVE_TELEMETRY` |
| **[§ 11.13 Rollback Strategy](#1113-rollback-strategy)** | Q11.87, Q11.89–Q11.92 | Pre-authorized canary auto-rollback, `ROLLBACK` linking (`rollback_action_id`), escalation |
| **[§ 11.14 Provisional Assumptions, Conflicts & Traceability](#1114-provisional-assumptions-conflicts--traceability)** | Q11.1–Q11.92 | Assumptions register, resolved conflicts, full `Q11.1–Q11.92` mapping |

---

## 11.1 Patch Schema

*Answers: Q11.1, Q11.4, Q11.6, Q11.7, Q11.10, Q11.11, Q11.12 · Aligns with Artifact 7 `patches` & Artifact 9 § 9.2.*

### Canonical `PatchPackage` Contract

Rather than letting an LLM overwrite entire files (as in Slice 0's simplified `FilePatch(path, new_content)`), Layer 11 models every candidate repair as a typed **`PatchPackage`** linked `N:1` to an active `diagnosis_id` + `incident_id`:

```python
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


class StructuredEditOp(BaseModel):
    """Exact search-and-replace block proposed by PatchSkill; compiled deterministically to unified_diff."""
    model_config = ConfigDict(extra="forbid")

    target_path: str = Field(min_length=1, max_length=512)
    search_block: str = Field(min_length=1)
    replace_block: str
    why_changed: str = Field(min_length=10, max_length=1000)
    diagnosis_claim_id: str = Field(min_length=1, max_length=32)
    cited_evidence_ids: list[UUID] = Field(min_length=1)


class HunkRationale(BaseModel):
    """Per-hunk justification stored in PostgreSQL/ArtifactStorage, never injected into source code comments."""
    model_config = ConfigDict(extra="forbid")

    hunk_index: int = Field(ge=0)
    file_path: str
    old_start: int = Field(ge=1)
    new_start: int = Field(ge=1)
    why_changed: str = Field(min_length=10, max_length=1000)
    diagnosis_claim_id: str
    cited_evidence_ids: list[UUID] = Field(min_length=1)


class PatchPackage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patch_id: UUID
    incident_id: UUID
    diagnosis_id: UUID
    action_id: UUID
    attempt_number: int = Field(ge=1, le=3)  # Artifact 7 hard cap: 1..3
    strategy_summary: str = Field(min_length=5, max_length=500)
    base_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    target_path: str
    env_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    unified_diff: str
    patch_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    hunk_rationales: list[HunkRationale] = Field(min_length=1)
    blast_radius: dict[str, int | list[str]]
    rollback_spec: dict[str, str]
```

### Editable File Boundaries & Candidate Bounds (`Q11.4`, `Q11.6`, `Q11.10–Q11.12`)

1. **Deterministic Two-Layer Path Policy (`Q11.4`, `Q11.6`):** Evaluated on canonicalized relative paths (`Path.resolve()` + `is_relative_to(repo_root)`) *before* sandbox launch and *before* approval:
   * **Layer 1 — Service-Scoped Allowlist (Deny-by-Default):** Only paths inside the active incident's `service_id` application source and non-secret configuration directories (`src/...`, `config.yaml`, etc.).
   * **Layer 2 — Protected Deny-List:** Unconditionally rejects absolute paths, `..` traversal, symlinks escaping root, `.env`/secret files, `tests/` / `test_*`, CI/CD workflows (`.github/`, deploy scripts), security/RBAC policies, `Dockerfile`, and `verify_sandbox.py`.
2. **1-to-Many Diagnosis-to-Patch Association (`Q11.10`):** `patches` links to `diagnoses(diagnosis_id)` with composite incident verification (`patch.incident_id == diagnosis.incident_id`). At most **one** passing candidate per cycle promotes to `proposed_actions` / `AwaitingDeployApproval`.
3. **Bounded Sequential Candidate Generation (`Q11.11`, `Q11.12`):**
   * Hard cap **`max_candidates = 3`** (`attempt_number 1..3`, matching `Artifact 7 line 876`).
   * Candidates generate and test **sequentially with early-stop on the first `PASSED`**, feeding deterministic sandbox stderr/test errors into attempt `N+1` only after checking `budget_reservations` (`$20 / 500k / 50`) and `deadline_at` (`2h`).
   * If all `3` attempts fail (or `15m`/budget ceiling expires), **`AwaitingDeployApproval` remains unreachable** and the workflow transitions fail-closed to **`Inconclusive`** with an `AbstentionReport` / Handover Dossier (`Artifact 8 § 8.3`).

---

## 11.2 Diff and Hashing Strategy

*Answers: Q11.2, Q11.3, Q11.5, Q11.8, Q11.9 · Implements ADR-12 & Artifact 5 § 6.*

### Deterministic Diff Compilation & Display (`Q11.2`, `Q11.3`)

```text
compile_canonical_patch(repo_root, base_commit_sha, edit_ops):
  1. Checkout clean detached tree at base_commit_sha in isolated host temp dir
  2. For each op in edit_ops:
       validate_patch_target(op.target_path)        // allowlist + deny-list
       verify op.diagnosis_claim_id & evidence_ids  // belong to active incident_id
       apply exact unique search_block -> replace_block
  3. Run: git diff --no-ext-diff -U3 --no-color
  4. Enforce minimality guard (changed_lines <= service_churn_limit; reject full-file rewrites)
  5. Normalize canonical_diff_bytes (UTF-8, LF '\n', sorted file order)
  6. Compute composite H_0 = sha256_framed(base_commit_sha, target_path, canonical_diff_bytes, env_hash)
```

* **UI Review Display (`Q11.2`):** `GET /api/v1/incidents/{id}/patches/{pid}` renders the `-U3` unified diff with `-`/`+` line markers, paired side-by-side with `HunkRationale`, clickable `evidence_ids[]`, `blast_radius` / `SecretChangeSignal` flags, and `SandboxRun` status—all escaped as **plain text** (never executable HTML or live external URLs per `Artifact 5 § 3`).

### Composite SHA-256 Fingerprinting & Anti-Tampering (`Q11.5`, `Q11.8`, `Q11.9`)

Hashing `unified_diff` bytes alone fails when identical diff text applies to two different commits (`Commit A` vs. `Commit B`). Both `patches.patch_sha256` and `approvals.approved_hash_h0` use a **length-prefixed composite SHA-256** (`ADR-12`):

$$H_0 = \text{SHA256}\big(\text{len}(\text{base\_commit\_sha}) \parallel \text{base\_commit\_sha} \parallel \text{len}(\text{target\_path}) \parallel \text{target\_path} \parallel \text{len}(\text{canonical\_diff\_bytes}) \parallel \text{canonical\_diff\_bytes} \parallel \text{len}(\text{env\_hash}) \parallel \text{env\_hash}\big)$$

| Stage | Cryptographic Check | On Mismatch |
| :--- | :--- | :--- |
| **1. Post-Sandbox Lock (`Q11.9`)** | `patches` row + `patch_sha256` (`H_0`) become immutable once `sandbox_status = 'PASSED'`. Any model revision creates a brand-new `patch_id` requiring full re-test. | Block promotion; must run Sandbox Step 1–4 on new `patch_id`. |
| **2. Human Sign-Off (`Q11.9`, `Q11.54`)** | `POST /approve` requires `expected_patch_sha256` + `expected_state_version`. | Reject with **`409 Conflict`** if UI diff is stale. |
| **3. Pre-Deploy `executor` Gate (`Q11.5`, `Q11.9`)** | Recompute `H_live` against live `repo.head_sha()`, `env_hash`, and stored diff bytes. | Abort fail-closed (`INVALIDATED_DRIFT`); loop back to `Investigating` if within `$20 / 500k / 2h` caps (`Artifact 8 § 8.6`), else `Inconclusive`. |

---

## 11.3 Sandbox Threat Model

*Answers: Q11.13, Q11.14, Q11.21, Q11.22, Q11.23, Q11.31, Q11.32, Q11.33, Q11.34 · Aligns with Artifact 5 § 2, § 4 & `docker_runner.py`.*

Executing unverified AI code (which may be buggy or tainted by prompt injection in incident logs) directly on production exposes **live credentials, customer databases/PII, internal VPC services, and availability**. The sandbox operates under an **untrusted execution perimeter**:

1. **Zero Production Secrets (`Q11.22`):** Host runner strips `.env` and secret paths (`_copy_sanitized_workspace`) before mounting; container `--env` holds only synthetic/mock config. Scrubbing is never an excuse to pass real credentials into the sandbox.
2. **Zero Host Socket / Zero DinD (`Q11.23`):** `/var/run/docker.sock` and Docker-in-Docker are **strictly forbidden**. Mounting `docker.sock` grants unauthenticated root control over the host Docker daemon (`docker run -v /:/host_root ...` = instant host breakout).
3. **Host-Side Pre-Staging & Default-Deny Egress (`Q11.14`, `Q11.21`):** Dependencies are pre-baked at image build time. The trusted `worker` checks out `base_commit_sha`, applies the validated patch locally, and launches the container with **`--network=none`** (exposing only `127.0.0.1` loopback; zero internet downloads, zero reverse shells, zero cloud metadata SSRF `169.254.169.254`). Any ephemeral test Postgres sits solely on an `--internal` Docker bridge with zero internet/VPC routing.
4. **Exclusive Platform Authority & Launcher Protection (`Q11.33`, `Q11.34`):** The platform (`worker` / DevOps config) owns all container flags, cgroups, and mounts—any model output proposing sandbox flags is rejected fail-closed. Sandbox launcher/verifier code lives in the **platform image/repo** separate from target app repos, target `Dockerfile`/CI/verifier edits are blocked by `validate_patch_target`, and `verify_sandbox.py` is mounted `:ro`.
5. **Container Kernel Limitation & MicroVM Escalation Path (`Q11.31`, `Q11.32`):** Ordinary containers share one host Linux kernel (a kernel syscall exploit enables host breakout). Hardened Docker (plus optional dedicated sandbox VM per `ADR-06`) suffices for the single-tenant internal Python MVP. Evaluate **gVisor (`runsc`)** (user-space syscall interceptor) or **Firecracker MicroVMs** (dedicated KVM guest kernel) *before* onboarding multi-tenant workloads, arbitrary untrusted native binaries, or public untrusted repos—never waiting for a breach.

---

## 11.4 Resource Isolation

*Answers: Q11.14–Q11.21, Q11.24–Q11.30 · Matches `src/ai_sre/sandbox/docker_runner.py` & Artifact 8 § 8.5.*

```mermaid
flowchart LR
    HOST["Trusted Host Runner (worker)\n• Creates fresh mkdtemp dir & new --rm container per step\n• Enforces wall-clock timer (30s–120s / 15m TTL) + docker rm -f\n• Periodic reaper sweeps ai_sre.expires_at < now()"]
    --> CONT["Ephemeral Hardened Container\n• Namespaces: mnt (/workspace:ro), pid (PID 1), net (--network=none), ipc, uts\n• Host cgroups v2: --cpus=1.0, --memory=256m --memory-swap=256m, --pids-limit=64\n• Privileges: --user 10001:10001, --cap-drop=ALL, --security-opt=no-new-privileges\n• Storage: --read-only rootfs + --tmpfs /tmp:rw,noexec,nosuid,size=64m"]
```

| Isolation Control | Mechanism & Exact Runtime Flag | Threat Mitigated |
| :--- | :--- | :--- |
| **Filesystem & Process Visibility (`Q11.15`, `Q11.16`, `Q11.18`)** | **Mount (`mnt`)**, **PID (`CLONE_NEWPID`)**, **IPC**, **UTS**, and **Network (`net`)** namespaces. | Hides host filesystem, prevents `/proc` inspection/`kill`/`ptrace` of host or sibling processes, isolates shared memory and network stack. |
| **CPU Quota & Independent Cgroup Hierarchy (`Q11.17`, `Q11.19`, `Q11.24`)** | Host-managed **cgroups v2** per-container node (`--cpus=1.0`, kernel `cpu.max`); all child processes inherit the cgroup. *(Never nested cgroups inside the container.)* | Prevents infinite CPU loops from starving host `worker` or sibling runs. |
| **Memory & Swap Lock (`Q11.17`, `Q11.25`)** | **`--memory=256m --memory-swap=256m`** (disables disk swap spill). | Triggers container-scoped Linux **OOM-killer** (`exit 137`) on memory exhaustion without touching host RAM. |
| **Process Count (`Q11.26`)** | **`--pids-limit=64`** (`pids.max`). | Stops `fork()` bombs (`EAGAIN`) before exhausting the host PID table. |
| **Disk Storage Cap (`Q11.27`)** | **`--read-only`** rootfs + `/workspace:ro` + **`--tmpfs /tmp:rw,noexec,nosuid,size=64m`** (zero persistent host volumes). | Bounds temporary writes (`ENOSPC` above 64MB), blocks binary execution in `/tmp`, and destroys scratch files on exit. |
| **Privilege Lock (`Q11.20`)** | **`--user 10001:10001`**, **`--cap-drop=ALL`**, **`--security-opt=no-new-privileges`**, plus seccomp profile. | Eliminates host-mapped UID `0`, strips `CAP_NET_ADMIN`/`CAP_SYS_ADMIN`/`CAP_SYS_PTRACE`, and blocks `setuid` binaries. |
| **Wall-Clock Timeouts & Clean Teardown (`Q11.28`, `Q11.29`, `Q11.30`)** | Fresh `--rm` container per step (`base` then `patch`); per-step timeout (`30s–120s`) + `15m` Temporal cap (`30m` container TTL) -> `SIGTERM` -> **`SIGKILL` + `docker rm -f`** + host **orphan reaper** on `ai_sre.expires_at`. | Catches 0%-CPU hangs/deadlocks, ensures zero state carryover across patches, and cleans up orphans after `worker` crashes. |

---

## 11.5 Trusted Test Harness

*Answers: Q11.6, Q11.12, Q11.35–Q11.48 · Implements Artifact 4 § 4.6, Artifact 5 § 4, Artifact 8 § 8.2/8.5.*

### Four-Step Verification Protocol (`Fail-Before -> Pass-After`)

1. **Step 1 — Baseline Failure Reproduction (`Q11.38`, `Q11.39`):** Spin up an ephemeral container with **unpatched `base_commit_sha`** + a deterministic Failure Reproduction Fixture built from sanitized incident evidence (`route`, `method`, scrubbed payload, non-secret config, synthetic DB seed). Assert the original symptom (`HTTP 500`) **reproduces**. If it does *not* reproduce, abort immediately as **`INCONCLUSIVE / CANNOT_REPRODUCE`** (no valid before/after proof).
2. **Step 2 — Post-Patch Symptom Verification (`Q11.39`, `Q11.40`):** Spin up a second fresh container with the **patched workspace**, run the identical reproduction fixture, and assert **`HTTP 200`** + **`error_scan_clean == True`** (zero uncaught exception traces).
3. **Step 3 — Supplementary New Check (`Q11.40`, `Q11.42`):** Optionally run quarantined AI-suggested regression tests in `suggested_tests/`. *Never* sufficient proof on its own and *never* allowed to alter or waive trusted suite results.
4. **Step 4 — Immutable Trusted Test Suite (`Q11.6`, `Q11.35`, `Q11.36`, `Q11.37`, `Q11.41`, `Q11.42`, `Q11.43`):** Run the **read-only (`:ro`) baseline-pinned suite**: fast **unit tests** (`Q11.35`, isolated functions), **integration tests** (`Q11.36`, against ephemeral containerized PostgreSQL on `--internal` network), and **regression tests** (`Q11.37`, `Q11.41`, blast-radius behavioral checks + static lint/type scans).

### Flaky Tests, Crash Classification & Result Persistence (`Q11.42`, `Q11.44–Q11.48`)

* **Flaky Test Policy (`Q11.42`):** The LLM may **never** dismiss a failing test as "flaky." Flakiness is handled deterministically via clean per-run state, bounded baseline re-run checks (`FLAKY_TEST_DETECTED` flag), and CI flake metadata—surfacing suspected flakes to the human (`INCONCLUSIVE`) rather than waiving failures.
* **Incremental Claim-Check Persistence (`Q11.44`, `Q11.45`):** Each step persists incrementally (`~2–5 ms`) in PostgreSQL + `ArtifactStorage` (never buffered until investigation end, preserving crash survival and live SSE). Every `SandboxRun` / `SANDBOX_REPORT` binds `(sandbox_run_id, patch_id [FK], executed_patch_sha256, base_commit_sha, sandbox_image_digest)` and sanitizes all `stdout`/`stderr` excerpts as untrusted data.
* **Crash, Timeout & Incomplete Dependency Classification (`Q11.46`, `Q11.47`, `Q11.48`):**
  * **Infra/Runner Crash (`Q11.46`):** `1` bounded clean Temporal retry (`Artifact 8 § 8.5`); if still failing -> **`INCONCLUSIVE` (`SANDBOX_INFRA_ERROR`)**.
  * **Patched-App Crash (`137`/`139`/corrupt output):** **`FAILED` (`PATCH_RUNTIME_CRASH`)**, consuming `1` of the `3` patch attempts with exit code + `stderr` feedback.
  * **Deadlock / Hang (`Q11.47`):** Host wall-clock timeout captures partial logs, runs `SIGKILL` + `docker rm -f`, classifies **`TIMEOUT`**, and consumes `1` patch attempt.
  * **Unavailable Dependency (`Q11.48`):** Block `AwaitingDeployApproval`; emit **`INCONCLUSIVE`** (`verification_incomplete = true`) listing `executed_passed`, `executed_failed`, and `skipped_or_blocked` (`DEPENDENCY_UNAVAILABLE` + missing dependency name) for human handover.

---

## 11.6 Approval API

*Answers: Q11.49, Q11.53–Q11.56, Q11.58, Q11.60–Q11.64 · Aligns with Artifact 7 § 7.3–7.4, Artifact 8 § 8.6, ADR-12.*

### Endpoints & Strict Input Contracts (`Q11.54`, `Q11.61–Q11.63`)

* **Approval Dossier (`Q11.53`):** Before calling `POST /approve`, `GET /api/v1/incidents/{id}/patches/{pid}` + `/incidents/{id}` present (and hash into `dossier_sha256`): target scope (`incident_id`, `service_id`, `environment`, `base_commit_sha`, `target_path`, `state_version`), active diagnosis + `confidence_rank` + `evidence_ids[]` + `AGAINST` warnings, `unified_diff` + `HunkRationale` + `H_0` + `blast_radius` + `rollback_spec`, and `SandboxRun` proof.
* **Zero Patch Content in Approval API (`Q11.61`):** `ApproveRequest` uses `ConfigDict(extra="forbid")` accepting **only** `patch_id`, `expected_patch_sha256` (`64-char hex`), `expected_state_version`, and optional `notes`—rejecting any payload carrying diff bytes so an attacker cannot bypass sandbox verification or swap patches post-review.

```python
class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patch_id: UUID
    expected_patch_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_state_version: int = Field(ge=1)
    notes: str | None = Field(default=None, max_length=2000)


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patch_id: UUID
    expected_state_version: int = Field(ge=1)
    category: Literal["UNSAFE_BLAST_RADIUS", "WRONG_ROOT_CAUSE", "BAD_TIMING", "OTHER"]
    reason: str = Field(min_length=5, max_length=2000)
```

### State Binding, Expiry, Concurrency, Revocation & Audit (`Q11.55–Q11.64`)

1. **Target & Revision Pinning (`Q11.55`, `Q11.56`):** `approvals` binds `(incident_id, service_id, environment, target_path, env_hash, base_commit_sha, approved_hash_h0, dossier_sha256, policy_version)` inherited deterministically from the validated `Incident` and `PatchPackage` (never model-chosen).
2. **`1h` TTL Expiry (`Q11.58`):** Temporal parks with a durable `1h` server timer (`0` worker RAM) bounded by the `2h` incident ceiling; expiry inserts `approvals(decision='EXPIRED')`, transitions to `Inconclusive`, and frees the concurrency slot. `executor` also verifies `now() <= expires_at`.
3. **Simultaneous Decisions & OCC (`Q11.60`, `Q11.62`):** FastAPI enforces PostgreSQL OCC (`WHERE state = 'AwaitingDeployApproval' AND state_version = :expected_state_version`). First valid commit updates `state_version += 1`; simultaneous duplicates receive **`409 Conflict`**. Rejection atomically records `approvals(REJECTED)` + `proposed_actions(REJECTED)` and moves `incidents.state` to `Investigating` (`rejection_loops < 3`) or `Inconclusive`, signalling Temporal immediately.
4. **Append-Only Revocation (`Q11.63`):** Before CI/CD dispatch starts, an approver can withdraw via `POST /revoke` (or `/cancel`), inserting a new `approvals(decision='REVOKED', supersedes_approval_id=orig_id)` row + OCC state transition (`executor` aborts fail-closed on any superseding `REVOKED` row). Once `Deployed`, withdrawal triggers `POST /cancel (SOFT)` rollback.
5. **Immutable Audit Tuple (`Q11.64`):** `approvals` and `AUDIT_LEDGER` (`BEFORE UPDATE OR DELETE` trigger) permanently record **Who** (`approver_user_id`, `approver_role`, `triggering_deploy_author_id`), **When** (`requested_at`, `decided_at`, `expires_at`), **What** (`incident_id`, `diagnosis_id`, `action_id`, `patch_id`, `approved_hash_h0`, `base_commit_sha`, `target_path`, `env_hash`, `dossier_sha256`), **Policy** (`policy_version`), and **Outcome** (`decision`, `decision_notes`, `rejection_category`, `supersedes_approval_id`).

---

## 11.7 Authorization Matrix

*Answers: Q11.49, Q11.50, Q11.51, Q11.52, Q11.57, Q11.59, Q11.66 · Aligns with Artifact 5 § 5, Artifact 9 § 9.4, ADR-08, ADR-12.*

* **Authentication (`AuthN`, `Q11.50`) vs. Authorization (`AuthZ`, `Q11.51–Q11.52`):** Identity is established strictly via **individual email/password accounts + expiring cryptographic JWT/session tokens** (never client-body `user_id`, zero shared accounts). RBAC and service ACLs run *after* AuthN.
* **Component Capability Isolation (`Q11.66`):** `api` (DB/Temporal gate), `worker` (LLM + read-only telemetry + local sandbox), `Sandbox` (`0` secrets, `--network=none`), and `executor` (exclusive prod CI/CD deploy token, `0` LLM exposure).

| Actor / Component | View Incidents / Diffs (`GET`) | Trigger Sandbox (`Tier 3`) | Approve / Reject / `SOFT` Cancel | `HARD` Cancel / Budget / Roles / Audit UI | Direct Prod Write (`Tier 4`) | Additional Guards (`Q11.51`, `Q11.57`, `Q11.59`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`Viewer`** | Allow | Deny | Deny (`403`) | Deny (`403`) | Deny | Scoped to onboarded `service_id`. |
| **`Approver`** | Allow | Deny | Allow *(Sign-Off Only)* | Deny (`403`) | Deny | Must match `service_id` + `environment` ACL **and** `!= triggering_deploy_author_id`. |
| **`Administrator`** | Allow | Deny | **Deny unless also `Approver`** | Allow | Deny | Resolves `Artifact 5 § 5` vs. `Artifact 7/8` conflict (`§ 11.14`). |
| **`worker` / LLM Agent** | Read `Tier 1` | Allow (`worker` code only) | **Deny (Proposer Only)** | Deny | **Deny (`0` creds)** | `Tier 4` tools absent from LLM registry (`Q11.65`). |
| **`executor` (`AI Deployment Executor`)** | Read DB only | Deny | Deny | Deny | **Allow (Gated)** | Revalidates `APPROVED`, `H_live == H_0`, live `policy_version`, & active `Approver` IAM before CI/CD call (`Q11.57`, `Q11.59`). |

> [!IMPORTANT]
> **Runtime IAM & Policy Revalidation (`Q11.57`, `Q11.59`):** `approvals` records `policy_version` at sign-off for auditability, **and** `executor` re-evaluates the **current live security policy** and **`approver_user_id`'s live active `Approver` status** right before execution. If policy tightened to forbid the change or the approver lost prod permissions in the interim, `executor` marks the approval **`INVALIDATED`** and aborts fail-closed.

---

## 11.8 Immutable Action Schema

*Answers: Q11.67, Q11.68, Q11.70, Q11.91 · Aligns with Artifact 7 `proposed_actions` & `action_operations`.*

Once a candidate `PatchPackage` passes `SandboxVerifySkill`, `worker` materializes an immutable remediation plan in PostgreSQL:

```python
class ImmutableActionOperation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    operation_id: UUID          # Pre-persisted deterministic UUIDv5(action_id, sequence_order, type, base_commit_sha)
    action_id: UUID             # Parent proposed_actions.action_id
    sequence_order: int = Field(ge=1)
    operation_type: Literal[
        "CONFIG_DIFF",
        "CODE_PATCH",
        "ALEMBIC_MIGRATION_DIFF",
        "CANARY_DEPLOY",
        "ROLLBACK",
    ]                           # Closed allowlist (Q11.67)
    target_resource: str        # Canonical service + environment + path/deployment target
    base_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    patch_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    change_payload: dict[str, str]
    rollback_spec: dict[str, str]  # Mandatory pre-verified rollback target (rollback_ref, steps)
    idempotency_key: UUID       # Stable across all retries of this exact step (Q11.70)
    idempotency_mode: Literal["IDEMPOTENT", "NON_IDEMPOTENT"]
```

* **Stable Multi-Operation Identity (`Q11.70`):** Because a single `action_id` targeting one `(service_id, base_commit_sha)` may contain sequential steps (`CONFIG_DIFF` -> `CANARY_DEPLOY` -> `ROLLBACK`), each step derives a distinct, retry-stable `operation_id` and `idempotency_key` from `(action_id, sequence_order, operation_type, target_resource, base_commit_sha)` **before** any dispatch occurs.
* **Reload From Trusted Storage (`Q11.68`):** Temporal and queues transmit only `{incident_id, approval_id, operation_id}`—never raw diffs or payloads. `executor` reloads `ImmutableActionOperation` + `patches` + `approvals` directly from PostgreSQL/`ArtifactStorage`.

---

## 11.9 Dispatcher Contract

*Answers: Q11.65, Q11.66, Q11.67, Q11.68, Q11.69, Q11.73, Q11.78 · Executed exclusively by `executor` on `release-tasks`.*

```text
execute_canary_release(incident_id, approval_id, operation_id):
  # 1. Reload immutable records from trusted PostgreSQL (Q11.68)
  approval = db.get_latest_approval_chain(approval_id)
  op       = db.get_action_operation(operation_id)
  patch    = db.get_patch(approval.patch_id)
  inc      = db.get_incident(incident_id)

  # 2. Pre-Flight Revalidation (Q11.69, Q11.73) — Fail-Closed on ANY mismatch
  assert approval.decision == "APPROVED" and not approval.has_superseding_revocation()
  assert inc.state not in ("Cancelled", "Closed", "Inconclusive")
  assert now() <= approval.expires_at and now() <= inc.deadline_at
  assert repo.head_sha(op.target_resource) == approval.base_commit_sha   # Rev A == live Rev (Q11.73)
  assert compute_h_live(patch, repo, env) == approval.approved_hash_h0   # H_live == H_0
  assert live_policy.permits(op) and iam.is_active_approver(approval.approver_user_id, inc.service_id)
  assert op.status not in ("SUCCEEDED", "ORPHANED_AMBIGUOUS")

  # 3. Write-Ahead Intent BEFORE external call (Q11.74)
  attempt = db.insert_execution_attempt(operation_id, approval_id, status="DISPATCHED", idempotency_key=op.idempotency_key)

  # 4. Typed Narrow Dispatch with Target CAS Precondition (Q11.67, Q11.73)
  return cicd_client.dispatch_typed_op(
      op_type=op.operation_type,
      target=op.target_resource,
      expected_base_commit_sha=approval.base_commit_sha,
      idempotency_key=op.idempotency_key,
      payload=op.change_payload,
  )
```

* **Zero Model Path (`Q11.65`):** `executor` exposes zero LLM tools, holds environment-isolated release tokens (`production` vs. `staging`), and runs on the dedicated `release-tasks` Temporal queue.

---

## 11.10 Idempotency Ledger

*Answers: Q11.70, Q11.71, Q11.72, Q11.74, Q11.77 · Aligns with Artifact 5 § 8, Artifact 7, Artifact 8 § 8.9.*

Unilateral **exactly-once** over an unreliable network is impossible due to the **Two Generals' ambiguity** (`Q11.77`: a sender cannot distinguish a lost request from a lost ACK). Achieving **effectively-once** requires cooperation between our platform ledger and the target deployment API:

1. **Platform Write-Ahead Ledger (`Q11.74`):** Before calling CI/CD, `executor` commits `execution_attempts(attempt_id, operation_id, status='DISPATCHED')` linked to `action_operations.idempotency_key` (`UNIQUE`). *(Distinct from the Outbox pattern used by `api -> Temporal` and the Inbox `processed_events` table used for notifications.)*
2. **Target CI/CD Action-Key Ledger (`Q11.71`, `Q11.72`):**
   * Schema: `idempotency_ledger(idempotency_key UUID PK, request_sha256 CHAR(64), status ENUM('IN_PROGRESS','SUCCEEDED','FAILED'), response_payload JSONB, expires_at TIMESTAMPTZ)`.
   * **Atomic Claim:** Target inserts `(idempotency_key, request_sha256, 'IN_PROGRESS')` inside its own DB transaction (`ON CONFLICT` blocks concurrent duplicate races).
   * **Payload Guard:** `request_sha256` hashes canonical request parameters (excluding volatile timestamps/retry counts); reusing a key with different arguments returns `409 / 422 Conflict`.
   * **Cooperative Replay:** On retry after a lost ACK, cooperative targets return the stored `response_payload` without re-executing. For **`NON_IDEMPOTENT` targets** lacking an idempotency ledger, `executor` **never** retries merely because local completion is missing—it routes to reconciliation (`§ 11.11`).

---

## 11.11 Reconciliation Strategy

*Answers: Q11.74, Q11.75, Q11.76, Q11.77, Q11.78 · Implements Artifact 8 § 8.5 & § 8.9.*

```mermaid
flowchart TD
    TO["CI/CD Call Times Out or Worker Crashes\n(Ambiguous Outcome — NEVER Assume Failed! Q11.75)"] --> WAI["execution_attempts stays DISPATCHED\nLog execution_outcomes(TIMED_OUT)"]
    WAI --> PROBE["probe_external_deployment\n(3 Read-Only Probes: 2s -> 4s -> 8s, Q11.76)\nQuery by idempotency_key / deployed_ref"]

    PROBE -->|"CONFIRMED_ALREADY_RAN"| VER["Log TERMINAL Outcome\nAdvance to Verifying (15–30m)"]
    PROBE -->|"CONFIRMED_NOT_RUN"| CHK{"idempotency_mode == IDEMPOTENT\nAND Pre-Flight Checks Still Valid?"}
    CHK -->|Yes| RET["Retry Using Same idempotency_key (Q11.71)"]
    CHK -->|No| FREEZE
    PROBE -->|"Still AMBIGUOUS After 3 Probes"| ORPH["Mark execution_attempts & action_operations:\nORPHANED_AMBIGUOUS"]
    ORPH --> FREEZE["FREEZE AUTO-RETRY (At-Most-Once, Q11.78)\nTransition Inconclusive & Page Human On-Call"]
```

* **When Automatic Retries Are Strictly Prohibited (`Q11.78`):**
  1. **`NON_IDEMPOTENT` High-Weight Production Mutations:** CI/CD deploy without target `idempotency_key` support, Alembic production DB migrations, service restarts, or ambiguous rollbacks -> strict **At-Most-Once** (`ORPHANED_AMBIGUOUS` + human page).
  2. **Invalidated Preconditions:** `H_live != H_0`, `repo.head_sha() != base_commit_sha`, `1h` TTL expired, approval `REVOKED`, or incident `Cancelled`.
  3. **Unresolved Probes:** Any action remaining `AMBIGUOUS` after all `3` bounded read-only probes.

---

## 11.12 Verification Predicates

*Answers: Q11.79, Q11.80, Q11.81, Q11.82, Q11.83, Q11.84, Q11.85, Q11.86, Q11.87, Q11.88, Q11.92 · Implements Artifact 4 § 4.13 & Artifact 8 § 8.4.*

Execution success (`200 OK` from CI/CD) confirms only that the pipeline ran—not that users recovered (`Q11.79`). Post-deploy health is graded exclusively by deterministic, **LLM-free `verify_canary_recovery`** (`verification_records`, `Q11.80`) over a sustained **`15–30 minute` observation window** (`Q11.86`) in rolling 1-minute buckets (`Q11.84`) comparing the 10% canary slice against pre-incident historical baseline `[deploy - 30m, deploy]`:

| Predicate / Dimension | Measurement Rule (`Q11.81–Q11.86`) | Failure / Missing-Data Action (`Q11.88`, `Q11.92`) |
| :--- | :--- | :--- |
| **1. Non-Destructive Trigger Repro (`Q11.83`)** | Replay safe synthetic copy of scrubbed trigger request against 10% canary; assert `HTTP 200` + zero error trace. *(Never mutate prod code to re-break it.)* | Fail -> `DEGRADED` -> Auto-Rollback. |
| **2. Live User Accessibility & `5xx` Rate (`Q11.82`, `Q11.84`)** | Synthetic `/healthz` + `/readyz` + journey probe **AND** passive real-user traffic `5xx / total_requests <= baseline + 5%` across rolling 1m buckets (`N >= min_requests`). *(Single `curl` probes rejected.)* | Breach -> `DEGRADED`; `N < min_requests` -> `INCONCLUSIVE_TELEMETRY`. |
| **3. Latency Percentiles (`Q11.85`)** | **`p50`, `p95`, `p99`** all within **`<= +5%`** of pre-incident baseline (`AND` conjunctive gate alongside `5xx`). | Breach (even if `5xx` dropped) -> `DEGRADED` -> Auto-Rollback. |
| **4. Saturation & New Regressions (`Q11.81`, `Q11.87`)** | DB connection pools, queue depths nominal; zero surge in new service-wide uncaught error signatures across all routes. | Breach -> `DEGRADED` -> Auto-Rollback. |
| **5. Telemetry Completeness (`Q11.88`, `Q11.92`)** | All required metric/log streams reachable (`!= NOT_CHECKED / TIMEOUT`) with `>= min_requests` over full `15–30m` window. | Any gap -> **`INCONCLUSIVE_TELEMETRY`** (blocks `100%` promotion & `Closed`, escalates human). |

* **All-Predicates-Pass (`AND`) Closure (`Q11.92`):** `incidents.state` transitions to `Closed` (and releases the concurrency slot) **only** when **100% of predicates** remain `PASSED` across the full `15–30m` window. Post-closure monitoring continues via alert intake (`Closed -> Recurred` within `30m` dedup window, or new `Incident` thereafter, `Q11.87`).

---

## 11.13 Rollback Strategy

*Answers: Q11.87, Q11.89, Q11.90, Q11.91, Q11.92 · Implements Artifact 3, Artifact 4 § 4.12–4.13, Artifact 5 § 3, Artifact 7, Artifact 8 § 8.3–8.4.*

1. **Failure Routing (`Q11.89`):**
   * **Pre-Prod (`SandboxTesting`):** Retry `PatchSkill` up to `3` attempts (`$20 / 500k / 2h` caps), then transition to `Inconclusive`.
   * **Post-Deploy (`Verifying == DEGRADED`):** Immediately trigger **`execute_rollback`** on `release-tasks` -> verify rollback stability -> transition to **`Inconclusive` (`ROLLBACK_AFTER_DEGRADATION`)** and page on-call (zero autonomous prod retry loops).
2. **Independent Authorization Model (`Q11.90`):**
   * The LLM (`worker`) can **never** trigger rollback.
   * **Emergency Canary Auto-Rollback:** Triggered exclusively by deterministic verifier code (`verify_canary_recovery` -> `executor`) executing the **pre-verified `rollback_spec` / `rollback_ref` co-signed by the human `Approver` inside the original forward `Approve` dossier** (`Artifact 4 § 4.11–4.12`, `Artifact 5 § 3 Zone 3B`).
   * **Ad-Hoc / Post-Closure Rollback:** Any reversal initiated outside an active pre-authorized canary degradation requires a **fresh `Approver` authorization**.
3. **First-Class Linked Representation (`Q11.91`):**
   * Persists a dedicated `action_operations(operation_type='ROLLBACK', target_resource=..., change_payload={'rollback_ref': prev_sha_or_tag}, idempotency_key=...)` linked via **`verification_records.rollback_action_id`**, sets `proposed_actions.status = 'ROLLED_BACK'`, records `execution_outcomes.rollback_ref`, and writes an immutable `AUDIT_LEDGER(action_type='rollback')` entry with regression evidence.

---

## 11.14 Provisional Assumptions, Conflicts & Traceability

### Layer 11 Provisional Assumptions Register

| ID | Linked Questions | Provisional Assumption | Named Owner | Validation Test / Condition | Target Milestone |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **A-11.1** | Q11.3, Q11.8 | Structured edit ops compile cleanly via `git diff -U3` and canonical LF/UTF-8 bytes produce identical `H_0` across `api`, `worker`, and `executor`. | Backend Lead | Modify 1 byte of diff, `env_hash`, or `base_commit_sha`; assert `H_live != H_0` aborts deploy (`INVALIDATED`). | Sprint 3 |
| **A-11.2** | Q11.14, Q11.21–Q11.30 | Hardened `--network=none` Docker (plus dedicated VM option `ADR-06`) provides sufficient MVP isolation without DinD or runtime internet. | Security / DevOps Lead | Attempt `curl 169.254.169.254`, `fork()`, >64MB `/tmp` write, and `tests/` mutation inside sandbox; assert all fail/contain cleanly and orphan reaper cleans SIGKILL'd containers. | Sprint 2 |
| **A-11.3** | Q11.32 | Single-tenant internal Python MVP threat profile does not require Firecracker/gVisor until multi-tenant or untrusted native-binary onboarding. | Security Lead | Threat-model gate review before any second tenant or untrusted public repo onboarding. | Post-MVP Gate |
| **A-11.4** | Q11.42, Q11.48 | Deterministic baseline re-runs + CI flake metadata catch flaky tests without waiving real regressions; synthetic fixtures reproduce target HTTP 500s. | Tech Lead | Replay reference HTTP 500 scenario + inject 1 flaky test & 1 unavailable test DB; verify `FLAKY_TEST_DETECTED` and `INCONCLUSIVE` outputs. | Sprint 3 |
| **A-11.5** | Q11.52, Q11.57, Q11.59 | `approvals` Alembic migration can enforce `Approver`-only deploy sign-off (`Artifact 5 § 5`) and store `policy_version` + `sandbox_runs` without breaking Slice 0. | Backend Lead | Test `Administrator` (without `Approver`), revoked approver, and tightened `policy_version` -> assert `403` / `INVALIDATED`. | Sprint 3 |
| **A-11.6** | Q11.71–Q11.76 | Target CI/CD supports either `idempotency_key` deduplication or read-only deployment status querying by `deployed_ref` / key. | Integration Lead | Kill `executor` mid-dispatch after CI/CD accept; verify `probe_external_deployment` resolves `CONFIRMED_ALREADY_RAN` with 0 double-deploys, and unprobable target halts as `ORPHANED_AMBIGUOUS`. | Sprint 4 |
| **A-11.7** | Q11.84–Q11.91 | `min_requests` canary traffic threshold and `15–30m` hold window detect delayed regressions and trigger pre-authorized `rollback_ref` within SLA. | SRE / DevOps Lead | Canary fault-injection test (5% intermittent 500s & +40% p95 latency spike at t+3m); verify `DEGRADED` -> auto-rollback -> `Inconclusive`. | Sprint 4 |

### Cross-Artifact Conflict Resolutions Recorded

* **Slice 0 `FilePatch(new_content)` vs. Layer 11 `unified_diff` (`Q11.1`, `Q11.3`):** Upgraded to structured edit ops compiled into canonical `git diff -U3` + `PatchPackage` (`Artifact 7/9`).
* **`H_live != H_0` Drift & 3 Sandbox Failures (`Q11.5`, `Q11.12`):** Aligned with `Artifact 8`: drift auto-loops to `Investigating` within `$20 / 500k / 2h` caps; 3 failed sandbox runs halt fail-closed to `Inconclusive`.
* **Deferred DB Logging (`Q11.44`):** Rejected end-of-run buffering in favor of incremental Claim-Check PostgreSQL + `ArtifactStorage` writes (`Artifact 7/8/9`) for crash recovery.
* **`Administrator` Deploy Approval (`Q11.52`):** Aligned `Artifact 7/8` strictly to `Artifact 5 § 5`: `Administrator` cannot approve deploys unless also explicitly assigned `Approver` (tracked in `REV-11.1`).
* **Policy/IAM Revocation & Decision Races (`Q11.57`, `Q11.59`, `Q11.60`):** Added fail-closed runtime revalidation inside `executor`, and kept `Artifact 2/5/7/8` Single Human Gate + PostgreSQL OCC (`409` on race, pre-dispatch `Reject`/`Revoke` overriding `Approve`).
* **Canary Degradation & Pre-Authorized Rollback (`Q11.87`, `Q11.89`, `Q11.90`):** Kept `Artifact 3/4/5/8` mandatory deterministic auto-rollback of `DEGRADED` canaries using the human-co-signed `rollback_spec`, escalating to `Inconclusive` (requiring fresh human approval only for ad-hoc reversals).

### Complete Layer 11 Question Traceability (`Q11.1–Q11.92`)

| Questions | Section(s) | Questions | Section(s) |
| :--- | :--- | :--- | :--- |
| **Q11.1** | § 11.1 | **Q11.49** | § 11.6, § 11.7 |
| **Q11.2–Q11.3** | § 11.2 | **Q11.50–Q11.52** | § 11.7 |
| **Q11.4** | § 11.1 | **Q11.53–Q11.56** | § 11.6 |
| **Q11.5** | § 11.2 | **Q11.57** | § 11.7 |
| **Q11.6** | § 11.1, § 11.5 | **Q11.58** | § 11.6 |
| **Q11.7** | § 11.1 | **Q11.59** | § 11.7 |
| **Q11.8–Q11.9** | § 11.2 | **Q11.60–Q11.64** | § 11.6 |
| **Q11.10–Q11.12** | § 11.1, § 11.5 *(Q11.12)* | **Q11.65–Q11.69** | § 11.9 *(+ § 11.7 Q11.66, § 11.8 Q11.67–68)* |
| **Q11.13** | § 11.3 | **Q11.70** | § 11.8, § 11.10 |
| **Q11.14–Q11.20** | § 11.3 *(Q11.14)*, § 11.4 | **Q11.71–Q11.72** | § 11.10 |
| **Q11.21** | § 11.3, § 11.4 | **Q11.73** | § 11.9 |
| **Q11.22–Q11.23** | § 11.3 | **Q11.74** | § 11.10, § 11.11 |
| **Q11.24–Q11.30** | § 11.4 | **Q11.75–Q11.76** | § 11.11 |
| **Q11.31–Q11.34** | § 11.3 | **Q11.77** | § 11.10, § 11.11 |
| **Q11.35–Q11.48** | § 11.5 | **Q11.78** | § 11.9, § 11.11 |
| — | — | **Q11.79–Q11.88** | § 11.12 |
| — | — | **Q11.89–Q11.91** | § 11.13 *(+ § 11.8 Q11.91)* |
| — | — | **Q11.92** | § 11.12, § 11.13 |
