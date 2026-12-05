"""Sandbox protocol and safe patch application guardrails."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from ai_sre.domain.models import FilePatch, SandboxRun
from ai_sre.safety.reader import is_allowlisted_path, is_restricted_secret_path

PROTECTED_VERIFIER_FILES = frozenset({"verify_sandbox.py", "dockerfile"})


class SandboxRunner(Protocol):
    """Port for isolated candidate-patch verification."""

    def verify_patch(
        self,
        workspace_dir: Path,
        patches: list[FilePatch],
        *,
        timeout_seconds: int = 30,
    ) -> SandboxRun: ...


def validate_patch_target(rel_path: str) -> None:
    """Enforce allowlist and forbid modifying secrets, paths outside root, or test suites."""
    if Path(rel_path).is_absolute():
        raise PermissionError(f"Absolute patch path blocked: {rel_path}")
    parts = [part.lower() for part in Path(rel_path.replace("\\", "/")).parts]
    if ".." in parts:
        raise PermissionError(f"Parent-directory traversal blocked: {rel_path}")
    if is_restricted_secret_path(rel_path):
        raise PermissionError(f"Patching secret/env path blocked: {rel_path}")
    if not is_allowlisted_path(rel_path):
        raise PermissionError(f"Patch target not on allowlist: {rel_path}")

    filename = parts[-1] if parts else ""
    if "tests" in parts or "test" in parts or filename.startswith("test_") or filename in PROTECTED_VERIFIER_FILES:
        raise PermissionError(f"Patching test or verifier files blocked: {rel_path}")


def apply_patches_safely(root: Path, patches: list[FilePatch]) -> None:
    """Apply validated patches inside an isolated workspace copy."""
    resolved_root = root.resolve()
    if not patches:
        raise ValueError("At least one FilePatch is required for sandbox verification")
    for patch in patches:
        validate_patch_target(patch.path)
        target = (resolved_root / patch.path).resolve()
        if not target.is_relative_to(resolved_root):
            raise PermissionError(f"Patch path escapes sandbox root: {patch.path}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(patch.new_content, encoding="utf-8")
