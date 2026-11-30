import json
import unittest

from dataclasses import asdict, replace

from core.measurement.usage import Usage
from adapters.codex.telemetry import analyze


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


if __name__ == "__main__":
    unittest.main()
