import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from adapters.antigravity.telemetry import analyze, analyze_file


ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-B", "-m", "aiauto", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def jsonl(records):
    return [json.dumps(item) + "\n" for item in records]


class AntigravityTelemetryTests(unittest.TestCase):
    def test_verified_counter_semantics_and_model_attribution(self):
        lines = jsonl([
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE"},
            {
                "step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                "model": "gemini-4-neon-medium",
                "input_tokens": 2000, "cache_read_tokens": 18000, "output_tokens": 500,
            },
            {"step_index": 2, "source": "MODEL", "type": "GENERIC", "status": "DONE"},
            {
                "step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                "model": "gemini-4-neon-medium",
                "input_tokens": 3000, "cache_read_tokens": 20000, "output_tokens": 700,
            },
            {
                "step_index": 4, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                "model": "gemini-flash",
                "input_tokens": 1000, "cache_read_tokens": 0, "output_tokens": 200,
            },
        ])
        report = analyze(lines)
        self.assertEqual(report.status, "MEASURED")
        self.assertEqual(report.counter_semantics, "inferred")
        self.assertEqual(report.total_records, 5)
        self.assertEqual(report.planner_records, 3)
        self.assertEqual(report.unique_steps, 3)
        self.assertEqual(report.duplicate_steps, 0)
        self.assertEqual(report.conflicting_steps, 0)
        self.assertEqual(report.incomplete_steps, 0)
        self.assertEqual(report.models, ["gemini-4-neon-medium", "gemini-flash"])

        self.assertEqual(report.usage["uncached_input_tokens"], 6000)
        self.assertEqual(report.usage["cached_input_tokens"], 38000)
        self.assertEqual(report.usage["total_input_tokens"], 44000)
        self.assertEqual(report.usage["output_tokens"], 1400)
        self.assertEqual(report.usage["total_tokens"], 45400)
        self.assertAlmostEqual(report.usage["cache_hit_ratio"], 38000 / 44000)
        self.assertIsNone(report.usage["cache_write_input_tokens"])
        self.assertIsNone(report.usage["reasoning_output_tokens"])

        self.assertEqual(report.by_model["gemini-4-neon-medium"]["steps"], 2)
        self.assertEqual(report.by_model["gemini-4-neon-medium"]["usage"]["total_input_tokens"], 43000)
        self.assertEqual(report.by_model["gemini-flash"]["steps"], 1)
        self.assertEqual(report.by_model["gemini-flash"]["usage"]["cache_hit_ratio"], 0.0)

    def test_duplicate_and_conflicting_steps(self):
        step1 = {
            "step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
            "model": "gemini-4-neon-medium",
            "input_tokens": 100, "cache_read_tokens": 900, "output_tokens": 50,
        }
        dup_report = analyze(jsonl([step1, step1]))
        self.assertEqual(dup_report.status, "MEASURED")
        self.assertEqual(dup_report.unique_steps, 1)
        self.assertEqual(dup_report.duplicate_steps, 1)
        self.assertEqual(dup_report.usage["total_input_tokens"], 1000)

        conflict = {**step1, "output_tokens": 99}
        conf_report = analyze(jsonl([step1, conflict]))
        self.assertEqual(conf_report.status, "INCOMPLETE")
        self.assertEqual(conf_report.unique_steps, 1)
        self.assertEqual(conf_report.conflicting_steps, 1)
        self.assertEqual(conf_report.usage["output_tokens"], 50)

        # A RUNNING step superseded by DONE for the same step_index is not incomplete.
        running = {**step1, "status": "RUNNING"}
        superseded = analyze(jsonl([running, step1]))
        self.assertEqual(superseded.status, "MEASURED")
        self.assertEqual(superseded.counter_semantics, "inferred")
        self.assertEqual(superseded.incomplete_steps, 0)
        self.assertEqual(superseded.conflicting_steps, 0)
        self.assertEqual(superseded.unique_steps, 1)

        # RUNNING -> DONE -> identical DONE deduplicates cleanly.
        superseded_dup = analyze(jsonl([running, step1, step1]))
        self.assertEqual(superseded_dup.status, "MEASURED")
        self.assertEqual(superseded_dup.duplicate_steps, 1)
        self.assertEqual(superseded_dup.incomplete_steps, 0)
        self.assertEqual(superseded_dup.conflicting_steps, 0)

        # Contradictory non-DONE observations after DONE mark the report INCOMPLETE.
        done_then_running = analyze(jsonl([step1, running]))
        self.assertEqual(done_then_running.status, "INCOMPLETE")
        self.assertEqual(done_then_running.counter_semantics, "inferred")
        self.assertEqual(done_then_running.conflicting_steps, 1)
        self.assertEqual(done_then_running.unique_steps, 1)

        error = {**step1, "status": "ERROR"}
        done_then_error = analyze(jsonl([step1, error]))
        self.assertEqual(done_then_error.status, "INCOMPLETE")
        self.assertEqual(done_then_error.conflicting_steps, 1)
        self.assertEqual(done_then_error.unique_steps, 1)

        # A non-RUNNING non-DONE status before DONE is not silently cleared by DONE.
        error_then_done = analyze(jsonl([error, step1]))
        self.assertEqual(error_then_done.status, "INCOMPLETE")
        self.assertEqual(error_then_done.incomplete_steps, 1)
        self.assertEqual(error_then_done.unique_steps, 1)

    def test_incomplete_missing_malformed_and_invalid_records(self):
        lines = [
            "{not valid json\n",
            json.dumps({
                "step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "RUNNING",
                "model": "gemini-4-neon-medium", "input_tokens": 100, "output_tokens": 10,
            }) + "\n",
            json.dumps({
                "step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                "model": "gemini-4-neon-medium", "input_tokens": 500, "output_tokens": 80,
            }) + "\n",
            json.dumps({
                "step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                "model": "gemini-4-neon-medium", "input_tokens": -5, "cache_read_tokens": 10, "output_tokens": 20,
            }) + "\n",
            json.dumps({
                "step_index": True, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                "model": "gemini-4-neon-medium", "input_tokens": 10, "cache_read_tokens": 10, "output_tokens": 10,
            }) + "\n",
        ]
        report = analyze(lines)
        self.assertEqual(report.status, "INCOMPLETE")
        self.assertEqual(report.malformed_records, 1)
        self.assertEqual(report.invalid_records, 2)
        self.assertEqual(report.incomplete_steps, 2)
        self.assertEqual(report.unique_steps, 1)
        # Missing cache_read_tokens on step 2 keeps cached/total_input/total_tokens unknown (None)
        self.assertEqual(report.usage["uncached_input_tokens"], 500)
        self.assertEqual(report.usage["output_tokens"], 80)
        self.assertIsNone(report.usage["cached_input_tokens"])
        self.assertIsNone(report.usage["total_input_tokens"])
        self.assertIsNone(report.usage["total_tokens"])
        self.assertIsNone(report.usage["cache_hit_ratio"])

    def test_empty_or_non_model_transcript_returns_no_data(self):
        report = analyze(jsonl([
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE"},
        ]))
        self.assertEqual(report.status, "NO_DATA")
        self.assertEqual(report.unique_steps, 0)
        self.assertTrue(all(value is None for value in report.usage.values()))

    def test_cli_measure_antigravity_requires_explicit_file_and_rejects_symlink(self):
        missing = run_cli("measure", "--runtime", "antigravity")
        self.assertEqual(missing.returncode, 2)
        self.assertEqual(json.loads(missing.stdout)["status"], "BLOCKED")

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            real = base / "transcript.jsonl"
            real.write_text(
                json.dumps({
                    "step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                    "model": "gemini-4-neon-medium",
                    "input_tokens": 400, "cache_read_tokens": 1600, "output_tokens": 100,
                }) + "\n",
                encoding="utf-8",
            )
            link = base / "link.jsonl"
            link.symlink_to(real)

            blocked = run_cli("measure", "--runtime", "antigravity", "--file", str(link))
            self.assertEqual(blocked.returncode, 2)
            self.assertEqual(json.loads(blocked.stdout)["status"], "BLOCKED")

            ok = run_cli("measure", "--runtime", "antigravity", "--file", str(real))
            self.assertEqual(ok.returncode, 0, ok.stderr)
            payload = json.loads(ok.stdout)
            self.assertEqual(payload["runtime"], "antigravity")
            self.assertEqual(payload["status"], "MEASURED")
            self.assertEqual(payload["usage"]["total_input_tokens"], 2000)
            self.assertEqual(payload["usage"]["total_tokens"], 2100)
            self.assertEqual(analyze_file(real).usage["cached_input_tokens"], 1600)

            # Scoped preview via --steps separates scoped slice from whole conversation.
            scoped_ok = run_cli("measure", "--runtime", "antigravity", "--file", str(real), "--steps", "1:1")
            self.assertEqual(scoped_ok.returncode, 0, scoped_ok.stderr)
            sp = json.loads(scoped_ok.stdout)
            self.assertEqual(sp["counter_semantics"], "inferred")
            self.assertEqual(sp["attribution"], "operator_scoped")
            self.assertEqual(sp["step_range"], [1, 1])
            self.assertEqual(sp["scoped"]["usage"]["total_input_tokens"], 2000)
            self.assertEqual(sp["conversation"]["unique_steps"], 1)

            # Invalid --steps or --steps with codex rejected.
            self.assertEqual(run_cli("measure", "--runtime", "antigravity", "--file", str(real), "--steps", "5:2").returncode, 2)
            self.assertEqual(run_cli("measure", "--runtime", "codex", "--file", str(real), "--steps", "1:1").returncode, 2)


class AntigravityTaskAttributionTests(unittest.TestCase):
    def _setup_repo_and_task(self, base, env, project, task_store, task_id, *, upgrade=False):
        contract = base / f"{task_id}.json"
        contract.write_text(json.dumps({
            "schema_version": 1,
            "project": str(project),
            "task_id": task_id,
            "scope": f"Scoped task {task_id}",
            "authorization": "verified",
            "risk": "ordinary",
            "complexity": "bounded",
            "checks": {"unit": [sys.executable, "-B", "-c", "pass"]},
            "phases": ["INSPECT", "IMPLEMENT", "VERIFY"],
            "independent_review": False,
        }), encoding="utf-8")
        tb = ["task", "--project", str(project), "--store", str(task_store), "--id", task_id]
        proc = subprocess.run([sys.executable, "-B", "-m", "aiauto", *tb, "start", "--contract", str(contract), "--implementer-id", "antigravity"], cwd=ROOT, capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        if upgrade:
            up = subprocess.run([sys.executable, "-B", "-m", "aiauto", "task", "--project", str(project), "upgrade", "--confirm-inventory", "--include-store", str(task_store)], cwd=ROOT, capture_output=True, text=True, env=env)
            self.assertEqual(up.returncode, 0, up.stderr)
        opened = subprocess.run([sys.executable, "-B", "-m", "aiauto", *tb, "advance", "--complete", "INSPECT", "--interactive", "start"], cwd=ROOT, capture_output=True, text=True, env=env)
        self.assertEqual(opened.returncode, 2, opened.stderr)
        attempt_id = json.loads(opened.stdout)["interactive_attempt"]
        done = subprocess.run([sys.executable, "-B", "-m", "aiauto", *tb, "advance", "--complete", "IMPLEMENT", "--verify-local"], cwd=ROOT, capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return tb, attempt_id

    def test_scoped_attribution_prevents_double_counting_and_separates_conversation(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            fake_home = base / "home"
            fake_home.mkdir()
            env = os.environ | {"HOME": str(fake_home)}
            project = base / "repo"
            project.mkdir()
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.email", "d@e.t"], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.name", "D"], check=True)
            (project / "README.md").write_text("# Demo\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(project), "add", "README.md"], check=True)
            subprocess.run(["git", "-C", str(project), "commit", "-q", "-m", "init"], check=True)

            transcript = base / "transcript.jsonl"
            transcript.write_text("".join(jsonl([
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": "multi-task session"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                 "model": "gemini-4-neon-medium", "input_tokens": 1000, "cache_read_tokens": 9000, "output_tokens": 200},
                {"step_index": 5, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                 "model": "gemini-4-neon-medium", "input_tokens": 500, "cache_read_tokens": 10200, "output_tokens": 150},
                {"step_index": 12, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                 "model": "claude-opus-5-5-medium", "input_tokens": 2000, "cache_read_tokens": 11000, "output_tokens": 300},
                {"step_index": 18, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                 "model": "claude-opus-5-5-medium", "input_tokens": 800, "output_tokens": 100},
            ])), encoding="utf-8")

            task_store = base / "tasks"
            tb1, att1 = self._setup_repo_and_task(base, env, project, task_store, "ag-t1", upgrade=True)
            tb2, att2 = self._setup_repo_and_task(base, env, project, task_store, "ag-t2", upgrade=False)

            def run_env(*args):
                return subprocess.run([sys.executable, "-B", "-m", "aiauto", *args], cwd=ROOT, capture_output=True, text=True, env=env)

            # Omitting --steps is rejected (never attribute whole conversation without boundaries).
            no_steps = run_env(*tb1, "advance", "--usage", att1, str(transcript))
            self.assertEqual(no_steps.returncode, 2)
            self.assertIn("--steps", json.loads(no_steps.stdout)["reason"])

            # Empty step range is rejected.
            empty_range = run_env(*tb1, "advance", "--usage", att1, str(transcript), "--steps", "6:11")
            self.assertEqual(empty_range.returncode, 2)
            self.assertIn("No Antigravity model steps", json.loads(empty_range.stdout)["reason"])

            # Attribute steps 1:5 to task 1 (clean MEASURED slice).
            ok1 = run_env(*tb1, "advance", "--usage", att1, str(transcript), "--steps", "1:5")
            self.assertEqual(ok1.returncode, 0, ok1.stderr)

            # Re-importing exact same (task, attempt, range) is idempotent.
            idem = run_env(*tb1, "advance", "--usage", att1, str(transcript), "--steps", "1:5")
            self.assertEqual(idem.returncode, 0, idem.stderr)

            # Overlapping range on task 2 is rejected (no double counting).
            overlap = run_env(*tb2, "advance", "--usage", att2, str(transcript), "--steps", "5:12")
            self.assertEqual(overlap.returncode, 2)
            self.assertIn("overlaps", json.loads(overlap.stdout)["reason"])

            # Disjoint range 12:18 on task 2 succeeds; step 18 misses cache_read_tokens so status is incomplete.
            ok2 = run_env(*tb2, "advance", "--usage", att2, str(transcript), "--steps", "12:18")
            self.assertEqual(ok2.returncode, 0, ok2.stderr)

            # Inspect full and compact economics for task 1.
            econ1 = json.loads(run_env(*tb1, "economics").stdout)
            imp1 = econ1["implementation_attempts"][0]
            self.assertEqual(imp1["usage_status"], "scoped_inferred")
            self.assertEqual(imp1["counter_semantics"], "inferred")
            self.assertEqual(imp1["attribution"], "operator_scoped")
            self.assertEqual(imp1["step_range"], [1, 5])
            self.assertEqual(imp1["tokens"]["input_tokens"], 20700)
            self.assertEqual(imp1["tokens"]["cached_input_tokens"], 19200)
            self.assertEqual(imp1["uncached_input_tokens"], 1500)
            self.assertEqual(imp1["tokens"]["output_tokens"], 350)
            self.assertIsNone(imp1["tokens"]["cache_write_input_tokens"])
            self.assertIsNone(imp1["tokens"]["reasoning_output_tokens"])
            # Whole-conversation usage is kept strictly separate from scoped task tokens.
            self.assertEqual(imp1["conversation_usage"]["unique_steps"], 4)
            self.assertEqual(econ1["completeness"]["implementation_usage"], "incomplete")

            compact1 = json.loads(run_env(*tb1, "economics", "--compact").stdout)
            self.assertEqual(compact1["interactive_usage"], "unknown")
            self.assertEqual(len(compact1["scoped_interactive_usage"]), 1)
            self.assertEqual(compact1["scoped_interactive_usage"][0]["tokens"]["input_tokens"], 20700)

            # Task 2 preserves incomplete status and unknown cached/total_input counters.
            econ2 = json.loads(run_env(*tb2, "economics").stdout)
            imp2 = econ2["implementation_attempts"][0]
            self.assertEqual(imp2["usage_status"], "incomplete")
            self.assertIsNone(imp2["tokens"]["cached_input_tokens"])
            self.assertIsNone(imp2["tokens"]["input_tokens"])
            self.assertEqual(imp2["uncached_input_tokens"], 2800)
            self.assertEqual(imp2["tokens"]["output_tokens"], 400)

            # Growing transcript past end_step stays idempotent without rewriting revision.
            rev_before = json.loads(run_env(*tb1, "status").stdout)["revision"]
            transcript.write_text(
                transcript.read_text(encoding="utf-8") + json.dumps({
                    "step_index": 25, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                    "model": "gemini-4-neon-medium", "input_tokens": 300, "cache_read_tokens": 12000, "output_tokens": 50,
                }) + "\n",
                encoding="utf-8",
            )
            grown = run_env(*tb1, "advance", "--usage", att1, str(transcript), "--steps", "1:5")
            self.assertEqual(grown.returncode, 0, grown.stderr)
            self.assertEqual(json.loads(run_env(*tb1, "status").stdout)["revision"], rev_before)

            # Conflicting counters in an already-attributed step range are rejected.
            tampered = base / "tampered.jsonl"
            tampered.write_text(
                transcript.read_text(encoding="utf-8").replace('"output_tokens": 200', '"output_tokens": 999'),
                encoding="utf-8",
            )
            conflict = run_env(*tb1, "advance", "--usage", att1, str(tampered), "--steps", "1:5")
            self.assertEqual(conflict.returncode, 2)
            self.assertIn("conflict", json.loads(conflict.stdout)["reason"].lower())

            # Same attempt cannot be re-attributed to a different transcript.
            other_tx = base / "other.jsonl"
            other_tx.write_text("".join(jsonl([
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": "different conversation"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                 "model": "gemini-4-neon-medium", "input_tokens": 100, "cache_read_tokens": 200, "output_tokens": 30},
            ])), encoding="utf-8")
            rebind = run_env(*tb1, "advance", "--usage", att1, str(other_tx), "--steps", "1:1")
            self.assertEqual(rebind.returncode, 2)
            self.assertIn("different transcript", json.loads(rebind.stdout)["reason"])

            # Copy stability without step_index 0: copied transcript still blocks overlap.
            tb3, att3 = self._setup_repo_and_task(base, env, project, task_store, "ag-t3", upgrade=False)
            tb4, att4 = self._setup_repo_and_task(base, env, project, task_store, "ag-t4", upgrade=False)
            no_zero_a = base / "nozero-a.jsonl"
            no_zero_b = base / "nozero-b.jsonl"
            content = "{bad\n" + "".join(jsonl([
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                 "model": "gemini-4-neon-medium", "input_tokens": 50, "cache_read_tokens": 500, "output_tokens": 20},
            ]))
            no_zero_a.write_text(content, encoding="utf-8")
            no_zero_b.write_text(content, encoding="utf-8")
            self.assertEqual(run_env(*tb3, "advance", "--usage", att3, str(no_zero_a), "--steps", "3:3").returncode, 0)
            copy_overlap = run_env(*tb4, "advance", "--usage", att4, str(no_zero_b), "--steps", "3:3")
            self.assertEqual(copy_overlap.returncode, 2)
            self.assertIn("overlaps", json.loads(copy_overlap.stdout)["reason"])

            # Corrupt claim record is rejected cleanly with exit 2 (not uncaught AttributeError/TypeError).
            import hashlib
            from adapters.codex.task_execution import coordination_root
            from core.context.memory import encode
            from core.quality.fingerprint import checkout_identity
            econ3 = json.loads(run_env(*tb3, "economics").stdout)
            claim_ref = econ3["implementation_attempts"][0]["binding_ref"]
            ns = hashlib.sha256(encode({"root_identity": list(checkout_identity(project))})).hexdigest()
            target_claim = coordination_root() / ns / f"ag-telemetry-{claim_ref}.json"
            self.assertTrue(target_claim.is_file())
            self.addCleanup(target_claim.unlink, missing_ok=True)
            claim_data = json.loads(target_claim.read_text(encoding="utf-8"))
            target_claim.write_text(json.dumps({"id": claim_data["id"], "claims": ["corrupt"]}), encoding="utf-8")
            corrupt_res = run_env(*tb4, "advance", "--usage", att4, str(no_zero_b), "--steps", "3:3")
            self.assertEqual(corrupt_res.returncode, 2)
            self.assertIn("Invalid Antigravity telemetry claim", json.loads(corrupt_res.stdout)["reason"])


if __name__ == "__main__":
    unittest.main()
