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


if __name__ == "__main__":
    unittest.main()
