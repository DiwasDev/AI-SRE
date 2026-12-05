"""Deterministic append-only audit store seam and local implementation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Protocol

from ai_sre.domain.models import AuditEvent


class AuditStore(Protocol):
    """Port for deterministic provenance events and immutable artifacts."""

    def record(
        self,
        *,
        org_id: str,
        incident_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        actor: str = "platform",
        artifact_refs: list[str] | None = None,
    ) -> AuditEvent: ...

    def save_artifact(
        self, *, incident_id: str, name: str, content: str
    ) -> str: ...

    def list_events(self, incident_id: str | None = None) -> list[AuditEvent]: ...


class LocalAuditStore:
    """Append-only JSONL event log + local artifact files (Slice 0 seam for Postgres + S3)."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.events_path = self.root_dir / "events.jsonl"
        self.artifacts_dir = self.root_dir / "artifacts"
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self._seq = self._count_existing_events()

    def _count_existing_events(self) -> int:
        if not self.events_path.exists():
            return 0
        with self.events_path.open("r", encoding="utf-8") as handle:
            return sum(1 for line in handle if line.strip())

    def save_artifact(self, *, incident_id: str, name: str, content: str) -> str:
        safe_name = Path(name).name
        if not safe_name or safe_name in {".", ".."}:
            raise ValueError(f"Unsafe artifact name: {name!r}")
        target_dir = (self.artifacts_dir / Path(incident_id).name).resolve()
        if not target_dir.is_relative_to(self.artifacts_dir):
            raise ValueError(f"Unsafe incident_id for artifact: {incident_id!r}")
        target_dir.mkdir(parents=True, exist_ok=True)
        artifact_path = target_dir / safe_name
        artifact_path.write_text(content, encoding="utf-8")
        return str(artifact_path.relative_to(self.root_dir)).replace("\\", "/")

    def record(
        self,
        *,
        org_id: str,
        incident_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        actor: str = "platform",
        artifact_refs: list[str] | None = None,
    ) -> AuditEvent:
        self._seq += 1
        event = AuditEvent(
            seq=self._seq,
            org_id=org_id,
            incident_id=incident_id,
            event_type=event_type,
            actor=actor,
            payload=payload or {},
            artifact_refs=artifact_refs or [],
        )
        with self.events_path.open("a", encoding="utf-8") as handle:
            handle.write(event.model_dump_json() + "\n")
        return event

    def list_events(self, incident_id: str | None = None) -> list[AuditEvent]:
        if not self.events_path.exists():
            return []
        events: list[AuditEvent] = []
        with self.events_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                raw = line.strip()
                if not raw:
                    continue
                event = AuditEvent.model_validate_json(raw)
                if incident_id is None or event.incident_id == incident_id:
                    events.append(event)
        return events


def load_artifact_json(store_root: Path, ref: str) -> Any:
    return json.loads((store_root / ref).read_text(encoding="utf-8"))
