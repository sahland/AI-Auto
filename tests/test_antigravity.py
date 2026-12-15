import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import aiauto
from adapters.antigravity.deployment import install_work
from adapters.antigravity.runtime import (
    inspect_runtime,
    parse_version,
    resolve_binary,
)
from core.platform_support import WINDOWS, decode_windows_handoff
from core.routing.router import TaskAssessment


ROOT = Path(__file__).resolve().parents[1]


def parse_host_command(command):
    if WINDOWS:
        match = re.search(r"--windows-handoff '([^']+)'$", command)
        if match:
            return [sys.executable, str(ROOT / "aiauto_local.py"), *decode_windows_handoff(match[1])]
    return shlex.split(command)


def run_cli(*args, env=None):
    return subprocess.run(
        [sys.executable, "-m", "aiauto", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=env,
    )


class AntigravityRuntimeTests(unittest.TestCase):
    def test_parse_version_formats(self):
        self.assertEqual(parse_version("1.5.18\n"), "1.5.18")
        self.assertEqual(parse_version("agy 1.5.18\n"), "1.5.18")
        self.assertEqual(parse_version("antigravity 2.0.0-beta.1\n"), "2.0.0-beta.1")
        for bad in ("", "codex-cli 0.171.0", "1.5.18 extra", "not-a-version"):
            with self.assertRaises(ValueError):
                parse_version(bad)

    def test_inspect_reports_detected_unqualified(self):
        with (
            patch("adapters.antigravity.runtime.resolve_binary", return_value=Path("/synthetic/agy")),
            patch("adapters.antigravity.runtime.inspect_app_version", return_value=None),
            patch("adapters.antigravity.runtime.subprocess.run") as run,
        ):
            run.return_value.stdout = "1.5.18\n"
            result = inspect_runtime()
        self.assertEqual(result["runtime"], "antigravity")
        self.assertEqual(result["version"], "1.5.18")
        self.assertIsNone(result["tested_version"])
        self.assertEqual(result["compatibility"], "DETECTED_UNQUALIFIED")
        self.assertEqual(result["qualification"], "not_qualified")
        self.assertFalse(result["inference_performed"])

        with (
            patch("adapters.antigravity.runtime.resolve_binary", return_value=Path("/synthetic/agy")),
            patch("adapters.antigravity.runtime.inspect_app_version", return_value="2.39.0"),
            patch("adapters.antigravity.runtime.subprocess.run") as run,
        ):
            run.return_value.stdout = "2.0.0\n"
            result = inspect_runtime()
        self.assertEqual(result["compatibility"], "DETECTED_UNQUALIFIED")
        self.assertEqual(result["desktop_app_version"], "2.39.0")

    def test_resolve_binary_missing_override_raises(self):
        with patch.dict(os.environ, {"AI_AUTO_ANTIGRAVITY_BIN": "/nonexistent/agy"}):
            with self.assertRaises(ValueError):
                resolve_binary()

    def test_route_antigravity_profile(self):
        plan = aiauto.build_plan(
            TaskAssessment("verified", "ordinary", "bounded"),
            runtime="antigravity",
        )
        self.assertEqual(plan["route"]["mode"], "STANDARD")
        self.assertFalse(plan["execution_allowed"])
        self.assertEqual(plan["candidate_profile"]["model"], "operator-selected")
        self.assertEqual(plan["candidate_profile"]["reasoning_effort"], "low")

        det = aiauto.build_plan(
            TaskAssessment("verified", "ordinary", "mechanical", True),
            runtime="antigravity",
        )
        self.assertFalse(det["candidate_profile"]["uses_model"])

    def test_cli_doctor_antigravity_blocked_when_missing(self):
        env = os.environ | {"AI_AUTO_ANTIGRAVITY_BIN": "/nonexistent/agy"}
        proc = run_cli("doctor", "--runtime", "antigravity", env=env)
        self.assertEqual(proc.returncode, 2)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["compatibility"], "BLOCKED")

    def test_inspect_desktop_only_without_cli_reports_honest_capabilities(self):
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("adapters.antigravity.runtime.resolve_binary", side_effect=ValueError("Antigravity executable not found")),
            patch("adapters.antigravity.runtime.inspect_app_version", side_effect=["2.41.1", None]),
            patch("adapters.antigravity.runtime.subprocess.run") as run,
        ):
            os.environ.pop("AI_AUTO_ANTIGRAVITY_BIN", None)
            result = inspect_runtime()
        run.assert_not_called()
        self.assertEqual(result["runtime"], "antigravity")
        self.assertEqual(result["version"], "2.41.1")
        self.assertEqual(result["desktop_app_version"], "2.41.1")
        self.assertTrue(result["desktop_available"])
        self.assertFalse(result["cli_available"])
        self.assertIsNone(result["cli_version"])
        self.assertEqual(result["supported_execution_modes"], ["desktop_interactive"])
        self.assertEqual(result["compatibility"], "DETECTED_UNQUALIFIED")
        self.assertEqual(result["qualification"], "not_qualified")
        self.assertFalse(result["inference_performed"])

    def test_inspect_raises_when_neither_cli_nor_desktop_found(self):
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("adapters.antigravity.runtime.resolve_binary", side_effect=ValueError("Antigravity executable not found")),
            patch("adapters.antigravity.runtime.inspect_app_version", return_value=None),
        ):
            os.environ.pop("AI_AUTO_ANTIGRAVITY_BIN", None)
            with self.assertRaises(ValueError):
                inspect_runtime()


class AntigravitySkillInstallationTests(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.skill = self.root / ".agents/skills/aiauto-work"

    def test_fresh_install_idempotent_and_no_codex_trigger(self):
        self.assertEqual(install_work(self.root)["status"], "INSTALLED")
        skill_text = (self.skill / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Antigravity", skill_text)
        self.assertNotIn("$aiauto-work", skill_text)
        self.assertEqual((self.skill / "controller-root").read_text(encoding="utf-8").strip(), str(ROOT))

        before = (self.skill / "SKILL.md").stat().st_ino
        self.assertEqual(install_work(self.root)["status"], "ALREADY_INSTALLED")
        self.assertEqual((self.skill / "SKILL.md").stat().st_ino, before)

    def test_customized_install_requires_replace_and_preserves_extra_files(self):
        install_work(self.root)
        unrelated = self.skill / "notes.txt"
        unrelated.write_text("keep", encoding="utf-8")
        (self.skill / "SKILL.md").write_text("custom", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "--replace"):
            install_work(self.root)
        self.assertEqual(install_work(self.root, replace=True)["status"], "REPLACED")
        self.assertEqual(unrelated.read_text(encoding="utf-8"), "keep")

    def test_symlink_rejected_and_git_root_required(self):
        outside = self.root / "outside"
        outside.mkdir()
        (self.root / ".agents").symlink_to(outside, target_is_directory=True)
        with self.assertRaises((OSError, ValueError)):
            install_work(self.root, replace=True)
        self.assertEqual(list(outside.iterdir()), [])
        (self.root / ".agents").unlink()

        child = self.root / "child"
        child.mkdir()
        with self.assertRaises(ValueError):
            install_work(child)


class AntigravityLifecycleSmokeTests(unittest.TestCase):
    def test_antigravity_interactive_lifecycle_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            fake_home = base / "home"
            fake_home.mkdir()
            env = os.environ | {"HOME": str(fake_home)}
            project = base / "repo"
            project.mkdir()
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.email", "dev@example.test"], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.name", "Dev"], check=True)

            (project / "GEMINI.md").write_text("Keep helpers deterministic.\n", encoding="utf-8")
            (project / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
            (project / "check.py").write_text(
                "import app\nassert app.VALUE == 2, f'got {app.VALUE}'\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "-C", str(project), "add", "GEMINI.md", "app.py", "check.py"], check=True)
            subprocess.run(["git", "-C", str(project), "commit", "-q", "-m", "init"], check=True)

            # 1. Install Antigravity work skill
            installed = run_cli("install-work", "--runtime", "antigravity", "--project", str(project), env=env)
            self.assertEqual(installed.returncode, 0, installed.stderr)
            self.assertEqual(json.loads(installed.stdout)["status"], "INSTALLED")

            # 2. Preview route with Antigravity runtime
            routed = run_cli(
                "route", "--runtime", "antigravity",
                "--authorization", "verified", "--risk", "ordinary", "--complexity", "bounded",
                env=env,
            )
            self.assertEqual(routed.returncode, 0, routed.stderr)
            self.assertEqual(json.loads(routed.stdout)["candidate_profile"]["model"], "operator-selected")

            # 3. Create & approve verified project memory
            mem_store = base / "memory"
            task_store = base / "tasks"
            cand = run_cli(
                "memory", "--project", str(project), "--store", str(mem_store),
                "candidate", "value-rule",
                "--category", "invariant",
                "--statement", "app.VALUE must equal 2 for check.py to pass.",
                "--scope", ".", "--tag", "value", "--source", "check.py",
                env=env,
            )
            self.assertEqual(cand.returncode, 0, cand.stderr)
            cand_sha = json.loads(cand.stdout)["candidate_sha256"]

            approved = run_cli(
                "memory", "--project", str(project), "--store", str(mem_store),
                "approve", "value-rule", "--approved-by", "operator", "--expect", cand_sha,
                env=env,
            )
            self.assertEqual(approved.returncode, 0, approved.stderr)

            # 4. Write developer-approved contract outside project
            contract_path = base / "contract.json"
            contract_path.write_text(
                json.dumps({
                    "schema_version": 1,
                    "project": str(project),
                    "task_id": "ag-smoke-1",
                    "scope": "Update app.VALUE to 2 and verify check.py",
                    "authorization": "verified",
                    "risk": "ordinary",
                    "complexity": "bounded",
                    "checks": {"unit": [sys.executable, "-B", "check.py"]},
                    "phases": ["INSPECT", "IMPLEMENT", "VERIFY"],
                    "independent_review": False,
                }),
                encoding="utf-8",
            )

            task_base = ["task", "--project", str(project), "--store", str(task_store), "--id", "ag-smoke-1"]

            # 5. Start task and confirm checkout upgrade for custom store
            started = run_cli(*task_base, "start", "--contract", str(contract_path), "--implementer-id", "antigravity", env=env)
            self.assertEqual(started.returncode, 0, started.stderr)

            upgraded = run_cli(
                "task", "--project", str(project), "upgrade",
                "--confirm-inventory", "--include-store", str(task_store),
                env=env,
            )
            self.assertEqual(upgraded.returncode, 0, upgraded.stderr)

            # 6. Retrieve verified memory + Antigravity GEMINI.md instruction
            ctx = run_cli(
                *task_base, "context", "--record",
                "--memory-store", str(mem_store),
                "--scope", ".", "--term", "VALUE", "--budget", "4096",
                "--instruction", "GEMINI.md",
                env=env,
            )
            self.assertEqual(ctx.returncode, 0, ctx.stderr)
            ctx_payload = json.loads(ctx.stdout)
            self.assertEqual(len(ctx_payload["records"]), 1)
            self.assertIn("GEMINI.md", ctx_payload["instruction_order"])

            # 7. Interactive implementation lifecycle
            inspected = run_cli(*task_base, "advance", "--complete", "INSPECT", env=env)
            self.assertEqual(inspected.returncode, 2, inspected.stderr)

            opened = run_cli(*task_base, "advance", "--interactive", "start", env=env)
            self.assertEqual(opened.returncode, 2, opened.stderr)
            self.assertEqual(json.loads(opened.stdout)["next_action"], "inspect_implementation")

            (project / "app.py").write_text("VALUE = 2\n", encoding="utf-8")

            implemented = run_cli(*task_base, "advance", "--complete", "IMPLEMENT", env=env)
            self.assertEqual(implemented.returncode, 2, implemented.stderr)

            # 8. Register host check, verify handoff recovery, execute verbatim, ingest & accept
            registered = run_cli(*task_base, "advance", "--register-check", "unit", env=env)
            self.assertEqual(registered.returncode, 2, registered.stderr)
            reg_cmd = json.loads(registered.stdout)["verification"]["command"]

            recovered = run_cli(*task_base, "status", "--show-handoff", "unit", env=env)
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertEqual(json.loads(recovered.stdout)["verification"]["command"], reg_cmd)

            check_run = subprocess.run(parse_host_command(reg_cmd), cwd=ROOT, capture_output=True, text=True, env=env)
            self.assertEqual(check_run.returncode, 0, check_run.stdout + check_run.stderr)

            accepted = run_cli(*task_base, "advance", env=env)
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
            acc_payload = json.loads(accepted.stdout)
            self.assertEqual(acc_payload["next_action"], "done")
            self.assertEqual(acc_payload["outcome"], "ACCEPTED")

            # 9. Compact economics: honest unknown interactive usage (also folded into final advance)
            self.assertEqual(acc_payload["economics"]["outcome"], "ACCEPTED")
            self.assertEqual(acc_payload["economics"]["interactive_usage"], "unknown")
            econ = run_cli(*task_base, "economics", "--compact", env=env)
            self.assertEqual(econ.returncode, 0, econ.stderr)
            econ_payload = json.loads(econ.stdout)
            self.assertEqual(econ_payload["outcome"], "ACCEPTED")
            self.assertEqual(econ_payload["interactive_usage"], "unknown")
            self.assertEqual(econ_payload["completeness"]["implementation_usage"], "unavailable")
            self.assertEqual(econ_payload["memory_retrievals"], 1)
            self.assertEqual(econ_payload["memory_records_returned"], 1)

    def test_streamlined_workflow_and_friction_fixes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            fake_home = base / "home"
            fake_home.mkdir()
            env = os.environ | {"HOME": str(fake_home)}
            project = base / "repo"
            project.mkdir()
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.email", "dev@example.test"], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.name", "Dev"], check=True)

            (project / "GEMINI.md").write_text("Keep helpers deterministic.\n", encoding="utf-8")
            (project / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
            (project / "check.py").write_text("import app\nassert app.VALUE == 2\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(project), "add", "GEMINI.md", "app.py", "check.py"], check=True)
            subprocess.run(["git", "-C", str(project), "commit", "-q", "-m", "init"], check=True)

            mem_store = base / "memory"
            task_store = base / "tasks"
            cand = run_cli(
                "memory", "--project", str(project), "--store", str(mem_store),
                "candidate", "value-rule", "--category", "invariant",
                "--statement", "app.VALUE must equal 2.",
                "--scope", ".", "--tag", "value", "--source", "check.py",
                env=env,
            )
            self.assertEqual(cand.returncode, 0, cand.stderr)
            cand_sha = json.loads(cand.stdout)["candidate_sha256"]
            self.assertEqual(run_cli(
                "memory", "--project", str(project), "--store", str(mem_store),
                "approve", "value-rule", "--approved-by", "operator", "--expect", cand_sha,
                env=env,
            ).returncode, 0)

            # Friction fix 1: upgrade before task start on custom store gives actionable guidance.
            pre_upgrade = run_cli(
                "task", "--project", str(project), "upgrade",
                "--confirm-inventory", "--include-store", str(task_store),
                env=env,
            )
            self.assertEqual(pre_upgrade.returncode, 2)
            self.assertIn("task start", json.loads(pre_upgrade.stdout)["reason"])

            contract_path = base / "contract.json"
            contract_path.write_text(json.dumps({
                "schema_version": 1,
                "project": str(project),
                "task_id": "ag-stream-1",
                "scope": "Update app.VALUE to 2",
                "authorization": "verified",
                "risk": "ordinary",
                "complexity": "bounded",
                "checks": {"unit": [sys.executable, "-B", "check.py"]},
                "phases": ["INSPECT", "IMPLEMENT", "VERIFY"],
                "independent_review": False,
            }), encoding="utf-8")
            task_base = ["task", "--project", str(project), "--store", str(task_store), "--id", "ag-stream-1"]
            self.assertEqual(run_cli(
                *task_base, "start", "--contract", str(contract_path), "--implementer-id", "antigravity", env=env,
            ).returncode, 0)
            self.assertEqual(run_cli(
                "task", "--project", str(project), "upgrade",
                "--confirm-inventory", "--include-store", str(task_store), env=env,
            ).returncode, 0)

            # Friction fix 2: invalid file scope returns clear directory message and leaves state untouched.
            bad_scope = run_cli(
                *task_base, "advance", "--complete", "INSPECT", "--interactive", "start",
                "--memory-store", str(mem_store), "--scope", "app.py", "--term", "VALUE", "--budget", "4096",
                env=env,
            )
            self.assertEqual(bad_scope.returncode, 2)
            self.assertIn("existing project directory", json.loads(bad_scope.stdout)["reason"])
            status_after_bad = json.loads(run_cli(*task_base, "status", env=env).stdout)
            self.assertEqual(status_after_bad["completed"], [])
            self.assertEqual(status_after_bad.get("interactive_attempts", []), [])

            # Invalid combination rejected before any state mutation.
            bad_combo = run_cli(
                *task_base, "advance", "--complete", "INSPECT", "--register-check", "unit", env=env,
            )
            self.assertEqual(bad_combo.returncode, 2)

            # Combined call 1: INSPECT + memory retrieval + interactive start.
            step1 = run_cli(
                *task_base, "advance", "--complete", "INSPECT", "--interactive", "start",
                "--memory-store", str(mem_store), "--scope", ".", "--term", "VALUE",
                "--instruction", "GEMINI.md", "--budget", "4096",
                env=env,
            )
            self.assertEqual(step1.returncode, 2, step1.stderr)
            s1 = json.loads(step1.stdout)
            self.assertEqual(s1["next_action"], "inspect_implementation")
            self.assertIn("interactive_attempt", s1)
            self.assertEqual(len(s1["context"]["records"]), 1)
            self.assertIn("GEMINI.md", s1["context"]["instruction_order"])

            (project / "app.py").write_text("VALUE = 2\n", encoding="utf-8")

            # Combined call 2: IMPLEMENT + register-check (host handoff).
            step2 = run_cli(
                *task_base, "advance", "--complete", "IMPLEMENT", "--register-check", "unit", env=env,
            )
            self.assertEqual(step2.returncode, 2, step2.stderr)
            s2 = json.loads(step2.stdout)
            self.assertEqual(s2["next_action"], "run_registered_check")
            # Friction fix 3: unused registered check reports missing_receipt, not malformed_receipt.
            self.assertEqual(s2["checks"]["unit"], "missing_receipt")
            reg_cmd = s2["verification"]["command"]

            # Execute verbatim host command, then ingest & finish with folded compact economics.
            self.assertEqual(subprocess.run(parse_host_command(reg_cmd), cwd=ROOT, capture_output=True, text=True, env=env).returncode, 0)
            done = run_cli(*task_base, "advance", env=env)
            self.assertEqual(done.returncode, 0, done.stderr)
            d = json.loads(done.stdout)
            self.assertEqual(d["next_action"], "done")
            self.assertEqual(d["outcome"], "ACCEPTED")
            self.assertEqual(d["economics"]["outcome"], "ACCEPTED")
            self.assertEqual(d["economics"]["interactive_usage"], "unknown")
            self.assertEqual(d["economics"]["memory_retrievals"], 1)

    def test_verify_local_invalid_combinations_rejected_without_mutation(self):
        from adapters.codex import task_execution
        from core.quality.fingerprint import workspace_snapshot

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            fake_home = base / "home"
            fake_home.mkdir()
            coordination = base / "coordination"
            project = base / "repo"
            project.mkdir()
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.email", "dev@example.test"], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.name", "Dev"], check=True)
            (project / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
            (project / "check.py").write_text("import app\nassert app.VALUE == 2\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(project), "add", "app.py", "check.py"], check=True)
            subprocess.run(["git", "-C", str(project), "commit", "-q", "-m", "init"], check=True)

            task_store = base / "tasks"
            contract_path = base / "contract.json"
            contract_path.write_text(json.dumps({
                "schema_version": 1,
                "project": str(project),
                "task_id": "ag-verify-guard-1",
                "scope": "Update app.VALUE to 2",
                "authorization": "verified",
                "risk": "ordinary",
                "complexity": "bounded",
                "checks": {"unit": [sys.executable, "-B", "check.py"]},
                "phases": ["INSPECT", "IMPLEMENT", "VERIFY"],
                "independent_review": False,
            }), encoding="utf-8")
            task_base = ["task", "--project", str(project), "--store", str(task_store), "--id", "ag-verify-guard-1"]

            def call(*args):
                code = (
                    "import sys; from pathlib import Path; import aiauto; "
                    "from adapters.codex import task_execution; "
                    "root = Path(sys.argv.pop(1)); "
                    "task_execution.coordination_root = lambda: root; "
                    "raise SystemExit(aiauto.main())"
                )
                return subprocess.run(
                    [sys.executable, "-B", "-c", code, str(coordination), *args],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    env=os.environ | {"HOME": str(fake_home)},
                )

            self.assertEqual(call(*task_base, "start", "--contract", str(contract_path), "--implementer-id", "antigravity").returncode, 0)
            self.assertEqual(call("task", "--project", str(project), "upgrade", "--confirm-inventory", "--include-store", str(task_store)).returncode, 0)

            before_status = json.loads(call(*task_base, "status").stdout)
            invalid_invocations = [
                ("advance", "--complete", "INSPECT", "--verify-local"),
                ("advance", "--complete", "PLAN", "--verify-local"),
                ("advance", "--complete", "INSPECT", "--interactive", "start", "--verify-local"),
                ("advance", "--interactive", "start", "--verify-local"),
                ("advance", "--interactive", "failed", "--verify-local"),
                ("advance", "--register-check", "unit", "--verify-local"),
                ("advance", "--complete", "IMPLEMENT", "--register-check", "unit", "--verify-local"),
                ("advance", "--allow-inference", "--verify-local"),
                ("advance", "--reconcile", "fake-attempt", "--verify-local"),
                ("advance", "--usage", "fake-attempt", str(base / "rollout.jsonl"), "--verify-local"),
                ("advance", "--review", str(base / "review.json"), "--verify-local"),
            ]
            for extra in invalid_invocations:
                proc = call(*task_base, *extra)
                self.assertEqual(proc.returncode, 2, f"Expected BLOCKED for {extra}: {proc.stdout} {proc.stderr}")
                payload = json.loads(proc.stdout)
                self.assertEqual(payload["outcome"], "BLOCKED", extra)
                self.assertIn("--verify-local", payload["reason"], extra)

            after_status = json.loads(call(*task_base, "status").stdout)
            self.assertEqual(after_status["revision"], before_status["revision"])
            self.assertEqual(after_status["completed"], [])
            self.assertEqual(after_status.get("interactive_attempts", []), [])
            self.assertEqual(after_status["attempts"], [])
            self.assertEqual(after_status["checkpoints"], before_status["checkpoints"])

            with patch.object(task_execution, "coordination_root", return_value=coordination):
                with task_execution.checkout_execution(workspace_snapshot(project)) as (_, pending):
                    self.assertIsNone(pending)

            # Valid combined workflow (--complete INSPECT --interactive start, then --complete IMPLEMENT --verify-local) still works.
            step1 = call(*task_base, "advance", "--complete", "INSPECT", "--interactive", "start")
            self.assertEqual(step1.returncode, 2, step1.stderr)
            self.assertEqual(json.loads(step1.stdout)["next_action"], "inspect_implementation")

            (project / "app.py").write_text("VALUE = 2\n", encoding="utf-8")

            step2 = call(*task_base, "advance", "--complete", "IMPLEMENT", "--verify-local")
            self.assertEqual(step2.returncode, 0, step2.stdout + step2.stderr)
            s2 = json.loads(step2.stdout)
            self.assertEqual(s2["next_action"], "done")
            self.assertEqual(s2["outcome"], "ACCEPTED")
            self.assertEqual(s2["economics"]["outcome"], "ACCEPTED")

    def test_interrupted_combined_transition_recovery(self):
        import hashlib
        from adapters.codex import task_execution
        from core.context import memory
        from core.quality.fingerprint import workspace_snapshot

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            fake_home = base / "home"
            fake_home.mkdir()
            coordination = base / "coordination"
            project = base / "repo"
            project.mkdir()
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.email", "dev@example.test"], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.name", "Dev"], check=True)
            (project / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
            (project / "check.py").write_text("import app\nassert app.VALUE == 2\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(project), "add", "app.py", "check.py"], check=True)
            subprocess.run(["git", "-C", str(project), "commit", "-q", "-m", "init"], check=True)

            task_store = base / "tasks"
            contract_path = base / "contract.json"
            contract_path.write_text(json.dumps({
                "schema_version": 1,
                "project": str(project),
                "task_id": "ag-interrupt-1",
                "scope": "Update app.VALUE to 2",
                "authorization": "verified",
                "risk": "ordinary",
                "complexity": "bounded",
                "checks": {"unit": [sys.executable, "-B", "check.py"]},
                "phases": ["INSPECT", "IMPLEMENT", "VERIFY"],
                "independent_review": False,
            }), encoding="utf-8")
            task_base = ["task", "--project", str(project), "--store", str(task_store), "--id", "ag-interrupt-1"]

            def call(*args):
                code = (
                    "import sys; from pathlib import Path; import aiauto; "
                    "from adapters.codex import task_execution; "
                    "root = Path(sys.argv.pop(1)); "
                    "task_execution.coordination_root = lambda: root; "
                    "raise SystemExit(aiauto.main())"
                )
                return subprocess.run(
                    [sys.executable, "-B", "-c", code, str(coordination), *args],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    env=os.environ | {"HOME": str(fake_home)},
                )

            self.assertEqual(call(*task_base, "start", "--contract", str(contract_path), "--implementer-id", "antigravity").returncode, 0)
            self.assertEqual(call("task", "--project", str(project), "upgrade", "--confirm-inventory", "--include-store", str(task_store)).returncode, 0)

            # Simulate interruption mid-combined `--complete INSPECT --interactive start`:
            # INSPECT is durably recorded and checkout execution.json holds a pending interactive reservation,
            # before the task record logs the interactive attempt.
            self.assertEqual(call(*task_base, "advance", "--complete", "INSPECT").returncode, 2)
            current = workspace_snapshot(project)
            proj_key = {"project": str(current.root), "root_identity": list(current.root_identity)}
            task_key = hashlib.sha256("ag-interrupt-1".encode("utf-8")).hexdigest()
            orphan_id = "orphanattempt1234"
            with patch.object(task_execution, "coordination_root", return_value=coordination):
                with memory.store_directory(task_store, proj_key, create=False) as store:
                    owner = {"task": task_key, "store": task_execution.store_identity(store)}
                    with task_execution.checkout_execution(current) as (shared, _):
                        task_execution.set_pending(shared, {**owner, "id": orphan_id, "kind": "interactive"})

            # Subsequent advance is blocked until explicit reconciliation.
            blocked = call(*task_base, "advance", "--interactive", "start")
            self.assertEqual(blocked.returncode, 2)
            self.assertIn(orphan_id, json.loads(blocked.stdout)["reason"])
            self.assertIn("reconciliation", json.loads(blocked.stdout)["reason"])

            # Explicit reconciliation records INTERRUPTED and clears checkout reservation.
            reconciled = call(*task_base, "advance", "--reconcile", orphan_id)
            self.assertEqual(reconciled.returncode, 2, reconciled.stderr)
            self.assertEqual(json.loads(reconciled.stdout)["next_action"], "authorize_inference_or_implement_manually")

            status = json.loads(call(*task_base, "status").stdout)
            self.assertEqual(status["completed"], ["INSPECT"])
            self.assertEqual(status["interactive_attempts"], [{"id": orphan_id, "status": "INTERRUPTED"}])

            # Fresh attempt + combined close & local verification now succeeds.
            restarted = call(*task_base, "advance", "--interactive", "start")
            self.assertEqual(restarted.returncode, 2, restarted.stderr)
            (project / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
            finished = call(*task_base, "advance", "--complete", "IMPLEMENT", "--verify-local")
            self.assertEqual(finished.returncode, 0, finished.stdout + finished.stderr)
            self.assertEqual(json.loads(finished.stdout)["outcome"], "ACCEPTED")


if __name__ == "__main__":
    unittest.main()
