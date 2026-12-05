"""Allowlisted read-only evidence reader with hard secret blocking and opaque change detection."""

from __future__ import annotations

from pathlib import Path

from ai_sre.domain.models import EvidenceItem, SecretChangeSignal
from ai_sre.safety.sanitizer import scrub_secrets

ALLOWED_SUFFIXES = frozenset({".py", ".yaml", ".yml", ".json", ".txt"})
ALLOWED_FILENAMES = frozenset({"pyproject.toml", "requirements.txt", "requirements-dev.txt"})
BLOCKED_NAME_MARKERS = ("secret", "credential", "password", "passwd", "private_key")
BLOCKED_SUFFIXES = frozenset({".pem", ".key", ".p12", ".pfx", ".jks"})


def is_restricted_secret_path(rel_path: str) -> bool:
    """Return True for .env files, private keys, or secret/credential files."""
    normalized = rel_path.replace("\\", "/")
    parts = [part.lower() for part in Path(normalized).parts]
    name = parts[-1] if parts else ""
    if name == ".env" or name.startswith(".env.") or ".env" in parts:
        return True
    if Path(name).suffix in BLOCKED_SUFFIXES:
        return True
    return any(marker in part for part in parts for marker in BLOCKED_NAME_MARKERS)


def is_allowlisted_path(rel_path: str) -> bool:
    """Only non-secret Python/config/manifest files may be read."""
    if is_restricted_secret_path(rel_path):
        return False
    name = Path(rel_path).name.lower()
    if name in ALLOWED_FILENAMES:
        return True
    if name.startswith("requirements") and name.endswith(".txt"):
        return True
    return Path(name).suffix in ALLOWED_SUFFIXES


class SafeEvidenceReader:
    """Enforces workspace containment, symlink checks, allowlists, and secret blocking."""

    def __init__(self, workspace_root: Path, max_bytes_per_file: int = 32_768) -> None:
        self.workspace_root = workspace_root.resolve()
        self.max_bytes_per_file = max_bytes_per_file

    def read_file(self, rel_path: str, *, source: str = "code_file", ref_id: str | None = None) -> EvidenceItem:
        if Path(rel_path).is_absolute():
            raise PermissionError(f"Absolute path blocked: {rel_path}")
        if is_restricted_secret_path(rel_path):
            raise PermissionError("Restricted secret/env path blocked")
        if not is_allowlisted_path(rel_path):
            raise PermissionError(f"Path not on read allowlist: {rel_path}")

        candidate = (self.workspace_root / rel_path).resolve()
        if not candidate.is_relative_to(self.workspace_root):
            raise PermissionError(f"Path escapes workspace root: {rel_path}")
        if not candidate.is_file():
            raise FileNotFoundError(f"Evidence file not found: {rel_path}")

        raw = candidate.read_bytes()[: self.max_bytes_per_file].decode("utf-8", errors="replace")
        return EvidenceItem(
            source=source,  # type: ignore[arg-type]
            ref_id=ref_id or f"FILE:{rel_path}",
            path_or_stream=rel_path.replace("\\", "/"),
            content=scrub_secrets(raw),
        )

    def summarize_changed_paths(self, changed_paths: list[str]) -> tuple[list[str], SecretChangeSignal]:
        """Partition changed paths into readable allowlisted paths vs. opaque secret-change counts."""
        readable: list[str] = []
        restricted_count = 0
        for rel_path in changed_paths:
            if is_restricted_secret_path(rel_path):
                restricted_count += 1
            elif is_allowlisted_path(rel_path):
                readable.append(rel_path.replace("\\", "/"))
        signal = SecretChangeSignal(
            secret_config_changed=restricted_count > 0,
            changed_count=restricted_count,
        )
        return readable, signal
