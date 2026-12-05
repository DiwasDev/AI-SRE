"""Deterministic alert intake validation, noise filtering, and deduplication."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import ValidationError

from ai_sre.audit.store import AuditStore
from ai_sre.domain.models import Alert, Incident, IncidentStatus

ACTIVE_STATUSES = frozenset({IncidentStatus.OPEN, IncidentStatus.AWAITING_HUMAN, IncidentStatus.REVISE_REQUESTED})
ACTIONABLE_SYMPTOMS = frozenset({"http_500", "http_5xx"})


@dataclass(frozen=True)
class IntakeOutcome:
    action: Literal["opened", "deduplicated", "dropped_invalid", "dropped_noise"]
    incident: Incident | None
    reason: str


class IntakeRouter:
    """Validates inbound alerts, drops noise, and deduplicates against open incidents."""

    def __init__(self, audit: AuditStore, *, min_error_count: int = 1) -> None:
        self._audit = audit
        self._min_error_count = min_error_count
        self._incidents: dict[str, Incident] = {}

    def ingest(self, raw_alert: dict | Alert) -> IntakeOutcome:
        try:
            alert = raw_alert if isinstance(raw_alert, Alert) else Alert.model_validate(raw_alert)
        except ValidationError as exc:
            self._audit.record(
                org_id=str(raw_alert.get("org_id", "unknown")) if isinstance(raw_alert, dict) else "unknown",
                incident_id="INTAKE-INVALID",
                event_type="alert.dropped_invalid",
                payload={"error": str(exc)},
            )
            return IntakeOutcome(action="dropped_invalid", incident=None, reason="Missing or invalid alert fields")

        if alert.symptom.lower() not in ACTIONABLE_SYMPTOMS or alert.error_count < self._min_error_count:
            self._audit.record(
                org_id=alert.org_id,
                incident_id="INTAKE-NOISE",
                event_type="alert.dropped_noise",
                payload={"alert_id": alert.alert_id, "symptom": alert.symptom, "error_count": alert.error_count},
            )
            return IntakeOutcome(action="dropped_noise", incident=None, reason="Below actionable 5xx threshold")

        dedup_key = (alert.org_id, alert.service, alert.symptom.lower(), alert.route)
        for existing in self._incidents.values():
            existing_key = (existing.org_id, existing.service, existing.symptom.lower(), existing.route)
            if existing.status in ACTIVE_STATUSES and existing_key == dedup_key:
                existing.linked_alert_ids.append(alert.alert_id)
                self._audit.record(
                    org_id=existing.org_id,
                    incident_id=existing.incident_id,
                    event_type="alert.deduplicated",
                    payload={"alert_id": alert.alert_id},
                )
                return IntakeOutcome(action="deduplicated", incident=existing, reason="Linked to active incident")

        incident = Incident(
            org_id=alert.org_id,
            service=alert.service,
            environment=alert.environment,
            symptom=alert.symptom.lower(),
            route=alert.route,
            deploy_id=alert.deploy_id,
            linked_alert_ids=[alert.alert_id],
        )
        self._incidents[incident.incident_id] = incident
        self._audit.record(
            org_id=incident.org_id,
            incident_id=incident.incident_id,
            event_type="incident.opened",
            payload={"alert_id": alert.alert_id, "service": incident.service, "route": incident.route},
        )
        return IntakeOutcome(action="opened", incident=incident, reason="New actionable incident opened")
