import json
import tempfile
import unittest

from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

from core.measurement.usage import Usage
from adapters.codex.telemetry import analyze, native_observation


SAMPLE = Usage(
    input_tokens=1000,
    cached_input_tokens=800,
    output_tokens=100,
    reasoning_output_tokens=40,
    total_tokens=1100,
)


def response(
    response_id="r1",
    usage=SAMPLE,
    session="s1",
    thread="th1",
    turn="t1",
):
    return json.dumps({
        "type": "token_usage_record",
        "payload": {
            "response_id": response_id,
            "session_id": session,
            "thread_id": thread,
            "turn_id": turn,
            "usage": asdict(usage),
        },
    })


def snapshot(usage=SAMPLE):
    return json.dumps({
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {
                "total_token_usage": asdict(usage),
            },
        },
    })


class TelemetryTests(unittest.TestCase):

    def test_usage_arithmetic(self):
        self.assertEqual(SAMPLE.uncached_input_tokens, 200)
        self.assertAlmostEqual(SAMPLE.cache_hit_ratio, 0.8)

        doubled = SAMPLE + SAMPLE

        self.assertEqual(doubled.input_tokens, 2000)
        self.assertEqual(doubled.output_tokens, 200)
        self.assertEqual(doubled.total_tokens, 2200)
        self.assertIsNone(Usage().cache_hit_ratio)

    def test_matching_sources(self):
        report = analyze([
            response(),
            snapshot(),
        ])

        self.assertEqual(report.reconciliation, "MATCH")
        self.assertEqual(report.response_usage, SAMPLE)
        self.assertEqual(report.final_cumulative, SAMPLE)

    def test_multiple_responses(self):
        report = analyze([
            response("r1"),
            snapshot(),
            response("r2"),
            snapshot(SAMPLE + SAMPLE),
        ])

        self.assertEqual(report.reconciliation, "MATCH")
        self.assertEqual(report.unique_responses, 2)
        self.assertEqual(
            report.response_usage.total_tokens, 2200
        )

    def test_duplicate_response(self):
        report = analyze([
            response(),
            response(),
            snapshot(),
        ])

        self.assertEqual(report.reconciliation, "MATCH")
        self.assertEqual(report.duplicate_responses, 1)
        self.assertEqual(report.unique_responses, 1)
        self.assertEqual(report.response_usage, SAMPLE)

    def test_conflicting_response(self):
        report = analyze([
            response(),
            response(usage=SAMPLE + SAMPLE),
            snapshot(),
        ])

        self.assertEqual(report.reconciliation, "INCOMPLETE")
        self.assertEqual(report.conflicting_responses, 1)

    def test_repeated_cumulative_snapshot(self):
        report = analyze([
            response(),
            snapshot(),
            snapshot(),
            snapshot(),
        ])

        self.assertEqual(report.reconciliation, "MATCH")
        self.assertEqual(report.repeated_snapshots, 2)
        self.assertEqual(report.final_cumulative, SAMPLE)

    def test_counter_reset(self):
        report = analyze([
            response(),
            snapshot(SAMPLE + SAMPLE),
            snapshot(SAMPLE),
        ])

        self.assertEqual(report.counter_resets, 1)
        self.assertEqual(report.reconciliation, "INCOMPLETE")

    def test_mismatch(self):
        report = analyze([
            response(),
            snapshot(SAMPLE + SAMPLE),
        ])

        self.assertEqual(report.reconciliation, "MISMATCH")

    def test_multiple_threads(self):
        report = analyze([
            response(thread="th1"),
            response(thread="th2"),
            snapshot(SAMPLE + SAMPLE),
        ])

        self.assertEqual(report.threads, 2)
        self.assertEqual(report.unique_responses, 2)
        self.assertEqual(
            report.reconciliation, "NOT_COMPARABLE"
        )

    def test_missing_sources(self):
        for lines in (
            [],
            [response()],
            [snapshot()],
        ):
            with self.subTest(lines=lines):
                report = analyze(lines)

                self.assertEqual(
                    report.reconciliation,
                    "NOT_COMPARABLE",
                )

    def test_invalid_usage(self):
        invalid = (
            {"input_tokens": -1},
            {"input_tokens": True},
            {"cached_input_tokens": 1001},
            {"reasoning_output_tokens": 101},
        )

        for changes in invalid:
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    replace(SAMPLE, **changes)

        data = json.loads(response())
        del data["payload"]["usage"]["total_tokens"]

        report = analyze([
            json.dumps(data),
            snapshot(),
        ])

        self.assertEqual(report.invalid_records, 1)
        self.assertEqual(report.reconciliation, "INCOMPLETE")

    def test_malformed_record(self):
        report = analyze([
            response(),
            "not valid json",
            snapshot(),
        ])

        self.assertEqual(report.malformed_records, 1)
        self.assertEqual(report.reconciliation, "INCOMPLETE")


class NativeObservationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.current = SimpleNamespace(root=base / "checkout", root_identity=(-1, -1))
        self.home = base / ".codex"
        sessions = self.home / "sessions"
        sessions.mkdir(parents=True)
        self.thread = "00000000-0000-4000-8000-000000000001"
        self.events = base / "events.jsonl"
        self.events.write_text(json.dumps({"type": "thread.started", "thread_id": self.thread}) + "\n")
        self.rollout = sessions / f"rollout-2026-01-01T00-00-00-{self.thread}.jsonl"

    def write_rollout(self, *rows, cwd=None):
        metadata = {"type": "session_meta", "payload": {
            "id": self.thread, "cwd": str(cwd or self.current.root),
        }}
        self.rollout.write_text("\n".join((json.dumps(metadata), *rows)) + "\n")

    def test_native_usage_requires_exact_metadata_and_response_identity(self):
        self.write_rollout(snapshot(), cwd="/different/project")
        invalid = native_observation(self.events, self.home, self.current)
        self.assertEqual(invalid, {"status": "incomplete", "discovery": "rollout-invalid"})
        self.write_rollout(response(session=self.thread, thread="foreign"), snapshot())
        self.assertEqual(native_observation(self.events, self.home, self.current), invalid)

    def test_native_missing_usage_and_single_source_remain_distinct(self):
        with self.events.open("a") as stream:
            stream.write(json.dumps({"type": "turn.completed", "usage": asdict(Usage())}) + "\n")
        self.write_rollout()
        missing = native_observation(self.events, self.home, self.current)
        self.assertEqual(missing["status"], "unavailable")
        self.assertNotIn("stream_usage", missing)
        self.assertNotIn("report", missing)
        self.write_rollout(snapshot())
        observed = native_observation(self.events, self.home, self.current)
        self.assertEqual(observed["status"], "incomplete")
        self.assertIsNone(observed["report"]["response_usage"])
        self.assertEqual(observed["report"]["final_cumulative"], asdict(SAMPLE))


if __name__ == "__main__":
    unittest.main()
