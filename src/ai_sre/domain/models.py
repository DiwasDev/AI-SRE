"""Canonical domain models for AI SRE Slice 0."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ConfidenceRank(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class IncidentStatus(str, Enum):
    OPEN = "OPEN"
    ABSTAINED = "ABSTAINED"
    AWAITING_HUMAN = "AWAITING_HUMAN"
    APPROVED = "APPROVED"
    REVISE_REQUESTED = "REVISE_REQUESTED"
    REJECTED = "REJECTED"
    RESOLVED = "RESOLVED"
    ROLLED_BACK = "ROLLED_BACK"


class HumanDecisionType(str, Enum):
    APPROVE = "Approve"
    REVISE = "Revise"
    REJECT = "Reject"


class Alert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alert_id: str = Field(default_factory=lambda: f"ALT-{uuid4().hex[:8]}")
    org_id: str = Field(default="default-org", min_length=1)
    service: str = Field(min_length=1)
    environment: str = Field(min_length=1)
    symptom: str = Field(min_length=1)
    route: str = Field(min_length=1)
    timestamp: datetime
    deploy_id: str | None = None
    error_count: int = Field(default=1, ge=0)
    raw_message: str = ""


class Incident(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: str = Field(default_factory=lambda: f"INC-{uuid4().hex[:8]}")
    org_id: str
    service: str
    environment: str
    symptom: str
    route: str
    deploy_id: str | None = None
    status: IncidentStatus = IncidentStatus.OPEN
    linked_alert_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class SecretChangeSignal(BaseModel):
    """Opaque metadata indicating restricted secret/env changes without exposing keys or values."""

    model_config = ConfigDict(extra="forbid")

    secret_config_changed: bool = False
    changed_count: int = Field(default=0, ge=0)


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["error_log", "config_diff", "code_file", "deploy_diff"]
    ref_id: str = Field(min_length=1)
    path_or_stream: str = Field(min_length=1)
    observed_at: datetime | None = None
    content: str


class EvidenceBundle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: str
    org_id: str
    items: list[EvidenceItem] = Field(default_factory=list)
    secret_signal: SecretChangeSignal = Field(default_factory=SecretChangeSignal)
    blocked_paths: list[str] = Field(default_factory=list)
    missing_sources: list[str] = Field(default_factory=list)


class FilePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1)
    new_content: str


class DiagnosisProposal(BaseModel):
    """Schema-validated LLM output; no shell commands or arbitrary tool calls allowed."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["propose_fix", "abstain"]
    candidate_cause: str = Field(min_length=5)
    proposed_confidence: ConfidenceRank
    evidence_for: list[str] = Field(default_factory=list)
    evidence_against: list[str] = Field(default_factory=list)
    patches: list[FilePatch] = Field(default_factory=list)
    abstain_reason: str | None = None
    ruled_out: list[str] = Field(default_factory=list)
    human_starting_point: str | None = None


class SandboxRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(default_factory=lambda: f"SBX-{uuid4().hex[:8]}")
    reproduced_symptom: bool
    error_scan_clean: bool
    tests_passed: bool
    exit_code: int
    stdout_excerpt: str = ""
    stderr_excerpt: str = ""


class AbstentionReport(BaseModel):
    """Structured handover emitted instead of an unverified fix."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str
    org_id: str
    confidence: ConfidenceRank = ConfidenceRank.LOW
    what_was_checked: list[str]
    why_it_abstained: str
    ruled_out: list[str] = Field(default_factory=list)
    human_starting_point: str


class HumanDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: HumanDecisionType
    actor: str = Field(min_length=1)
    reason: str = ""
    decided_at: datetime = Field(default_factory=utc_now)


class ApprovalReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: str
    org_id: str
    confidence: ConfidenceRank
    diagnosis_summary: str
    evidence_for: list[str]
    evidence_against: list[str]
    patches: list[FilePatch]
    sandbox_run: SandboxRun
    human_decision: HumanDecision | None = None


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seq: int = Field(ge=1)
    timestamp: datetime = Field(default_factory=utc_now)
    org_id: str
    incident_id: str
    event_type: str = Field(min_length=1)
    actor: str = Field(default="platform")
    payload: dict[str, Any] = Field(default_factory=dict)
    artifact_refs: list[str] = Field(default_factory=list)
