import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from ai_sre.domain.models import FilePatch
from ai_sre.sandbox.docker_runner import DockerSandboxRunner

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "reference_app"


class DockerSandboxRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self._tmp.name) / "app"
        shutil.copytree(FIXTURE_DIR, self.workspace)
        (self.workspace / ".env").write_text("SECRET=never_copy\n", encoding="utf-8")
        (self.workspace / "config.yaml").write_text(
            "service: checkout-api\ncurrency: USD\ntax_rate: 0.08\nprice_divisor: 0\nmax_items: 20\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_enforces_isolation_flags_strips_secrets_and_cleans_up(self) -> None:
        seen_cmds: list[list[str]] = []
        observed_env_leak: list[bool] = []
        run_calls = 0

        def fake_exec(cmd, *, timeout=None):  # noqa: ANN001, ANN202
            nonlocal run_calls
            cmd_list = list(cmd)
            seen_cmds.append(cmd_list)
            if cmd_list[:2] == ["docker", "run"]:
                mount_arg = next(arg for arg in cmd_list if ":/workspace:ro" in arg)
                mounted_dir = Path(mount_arg.split(":/workspace:ro")[0])
                observed_env_leak.append((mounted_dir / ".env").exists())
                run_calls += 1
                if run_calls == 1:
                    payload = {"checkout_status": 500, "error_trace": "ZeroDivisionError", "tests_passed": False}
                    return subprocess.CompletedProcess(cmd_list, 1, stdout=json.dumps(payload), stderr="")
                payload = {"checkout_status": 200, "error_trace": "", "tests_passed": True}
                return subprocess.CompletedProcess(cmd_list, 0, stdout=json.dumps(payload), stderr="")
            return subprocess.CompletedProcess(cmd_list, 0, stdout="", stderr="")

        runner = DockerSandboxRunner(exec_fn=fake_exec)
        fix = FilePatch(
            path="config.yaml",
            new_content="service: checkout-api\ncurrency: USD\ntax_rate: 0.08\nprice_divisor: 100\nmax_items: 20\n",
        )
        result = runner.verify_patch(self.workspace, [fix])

        self.assertTrue(result.reproduced_symptom)
        self.assertTrue(result.error_scan_clean)
        self.assertTrue(result.tests_passed)
        self.assertEqual(observed_env_leak, [False, False])

        run_cmds = [c for c in seen_cmds if c[:2] == ["docker", "run"]]
        rm_cmds = [c for c in seen_cmds if c[:3] == ["docker", "rm", "-f"]]
        self.assertEqual(len(run_cmds), 2)
        self.assertEqual(len(rm_cmds), 2)
        for cmd in run_cmds:
            self.assertIn("--network=none", cmd)
            self.assertIn("--read-only", cmd)
            self.assertIn("--cap-drop=ALL", cmd)
            self.assertIn("--security-opt=no-new-privileges", cmd)
        # Original workspace stays untouched
        self.assertIn("price_divisor: 0", (self.workspace / "config.yaml").read_text(encoding="utf-8"))

    def test_blocks_unsafe_patch_targets_and_stops_when_baseline_does_not_reproduce(self) -> None:
        runner = DockerSandboxRunner(
            exec_fn=lambda cmd, **_: subprocess.CompletedProcess(
                list(cmd), 0, stdout=json.dumps({"checkout_status": 200, "error_trace": "", "tests_passed": True}), stderr=""
            )
        )
        for unsafe in (".env", "../escape.py", "tests/test_app.py", "verify_sandbox.py"):
            with self.subTest(path=unsafe):
                with self.assertRaises(PermissionError):
                    runner.verify_patch(self.workspace, [FilePatch(path=unsafe, new_content="x")])

        res = runner.verify_patch(self.workspace, [FilePatch(path="config.yaml", new_content="price_divisor: 100\n")])
        self.assertFalse(res.reproduced_symptom)
        self.assertFalse(res.tests_passed)

    def test_live_docker_network_none_repro_and_fix(self) -> None:
        probe = subprocess.run(["docker", "info"], capture_output=True, text=True, check=False)
        if probe.returncode != 0:
            self.fail(
                "Docker daemon is not running; start Docker Desktop to verify live --network=none container execution: "
                + (probe.stderr.strip() or probe.stdout.strip())
            )

        image = "ai-sre-reference:slice0"
        build = subprocess.run(["docker", "build", "-t", image, str(FIXTURE_DIR)], capture_output=True, text=True, check=False)
        self.assertEqual(build.returncode, 0, msg=build.stderr)

        runner = DockerSandboxRunner(image=image)
        res = runner.verify_patch(
            self.workspace,
            [
                FilePatch(
                    path="config.yaml",
                    new_content="service: checkout-api\ncurrency: USD\ntax_rate: 0.08\nprice_divisor: 100\nmax_items: 20\n",
                )
            ],
        )
        self.assertTrue(res.reproduced_symptom)
        self.assertTrue(res.error_scan_clean)
        self.assertTrue(res.tests_passed)


if __name__ == "__main__":
    unittest.main()
