"""Ephemeral --network=none Docker SandboxRunner with strict resource and cleanup guarantees."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Sequence
from uuid import uuid4

from ai_sre.domain.models import FilePatch, SandboxRun
from ai_sre.safety.reader import is_restricted_secret_path
from ai_sre.sandbox.protocol import apply_patches_safely

ExecFn = Callable[..., subprocess.CompletedProcess[str]]


def _default_exec(
    cmd: Sequence[str], *, timeout: int | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(cmd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _copy_sanitized_workspace(src: Path, dst: Path) -> None:
    """Copy workspace into ephemeral dir while stripping restricted secret/env files."""
    src_root = src.resolve()
    for item in src_root.rglob("*"):
        rel = item.relative_to(src_root).as_posix()
        if "__pycache__" in item.parts or is_restricted_secret_path(rel):
            continue
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif item.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def _parse_verifier_output(stdout: str) -> dict[str, object]:
    for line in reversed(stdout.strip().splitlines()):
        raw = line.strip()
        if raw.startswith("{") and raw.endswith("}"):
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                continue
    return {}


class DockerSandboxRunner:
    """Runs baseline repro + patched verification inside isolated --network=none containers."""

    def __init__(
        self,
        *,
        image: str = "ai-sre-reference:slice0",
        exec_fn: ExecFn = _default_exec,
    ) -> None:
        self.image = image
        self._exec = exec_fn

    def build_run_command(self, workspace_copy: Path, container_name: str) -> list[str]:
        return [
            "docker",
            "run",
            "--rm",
            "--name",
            container_name,
            "--network=none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--memory=256m",
            "--cpus=1.0",
            "--pids-limit=64",
            "--user",
            "10001:10001",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
            "-v",
            f"{workspace_copy.resolve()}:/workspace:ro",
            self.image,
            "python",
            "verify_sandbox.py",
        ]

    def _run_container(
        self, workspace_copy: Path, tag: str, timeout_seconds: int
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, object]]:
        container_name = f"ai-sre-sbx-{tag}-{uuid4().hex[:8]}"
        cmd = self.build_run_command(workspace_copy, container_name)
        try:
            proc = self._exec(cmd, timeout=timeout_seconds)
        finally:
            self._exec(["docker", "rm", "-f", container_name], timeout=10)
        return proc, _parse_verifier_output(proc.stdout)

    def verify_patch(
        self,
        workspace_dir: Path,
        patches: list[FilePatch],
        *,
        timeout_seconds: int = 30,
    ) -> SandboxRun:
        if not patches:
            raise ValueError("At least one FilePatch is required for sandbox verification")

        tmp_dir = Path(tempfile.mkdtemp(prefix="ai_sre_sbx_"))
        try:
            ephemeral_copy = tmp_dir / "workspace"
            _copy_sanitized_workspace(workspace_dir, ephemeral_copy)

            # 1) Validate patch targets up front so unsafe patches never launch containers.
            for patch in patches:
                from ai_sre.sandbox.protocol import validate_patch_target

                validate_patch_target(patch.path)

            # 2) Confirm the baseline symptom (HTTP 500) reproduces before patching.
            base_proc, base_report = self._run_container(ephemeral_copy, "base", timeout_seconds)
            reproduced = base_report.get("checkout_status") == 500
            if not reproduced:
                return SandboxRun(
                    reproduced_symptom=False,
                    error_scan_clean=False,
                    tests_passed=False,
                    exit_code=base_proc.returncode,
                    stdout_excerpt=base_proc.stdout[-500:],
                    stderr_excerpt=base_proc.stderr[-500:],
                )

            # 3) Apply patches only to the ephemeral copy, then verify HTTP 200 + tests.
            apply_patches_safely(ephemeral_copy, patches)
            patched_proc, patched_report = self._run_container(ephemeral_copy, "patch", timeout_seconds)
            error_scan_clean = patched_report.get("checkout_status") == 200 and not patched_report.get("error_trace")
            tests_passed = bool(patched_report.get("tests_passed", False))
            return SandboxRun(
                reproduced_symptom=True,
                error_scan_clean=error_scan_clean,
                tests_passed=tests_passed,
                exit_code=patched_proc.returncode,
                stdout_excerpt=patched_proc.stdout[-500:],
                stderr_excerpt=patched_proc.stderr[-500:],
            )
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
