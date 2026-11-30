"""BENCH-002: bounded scheduling feature."""

from experiments.bench_001 import main


SOURCE = '''def merge_intervals(intervals):
    merged = []

    for start, end in sorted(intervals):
        if start > end:
            raise ValueError("Invalid interval")

        if start == end:
            continue

        if merged and start <= merged[-1][1]:
            merged[-1] = (
                merged[-1][0],
                max(end, merged[-1][1]),
            )
        else:
            merged.append((start, end))

    return merged


def free_intervals(window, busy, min_duration=1):
    raise NotImplementedError
'''


TASK = """Implement free_intervals in intervals.py.

Find available time intervals inside a scheduling window.

Contract:
- All interval endpoints are integers.
- Intervals use half-open semantics [start, end).
- Return sorted, maximal non-overlapping free intervals.
- Clip busy intervals to the scheduling window.
- Merge overlapping and touching busy intervals.
- Ignore zero-length busy intervals.
- Reject reversed window and busy intervals with ValueError.
- Validate busy intervals even when outside the window.
- min_duration must be a positive integer, excluding bool.
- Reject invalid min_duration with ValueError.
- Return only free intervals at least min_duration long.
- A zero-length window returns an empty list after validation.
- Do not mutate input.
- Preserve existing merge_intervals behavior.
- Use only Python standard library.
- Modify only intervals.py.
- Verify implementation before completion.
- Do not commit changes.
"""


CHECKER = '''
import importlib.util
import random
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "target", Path.cwd() / "intervals.py"
)

module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

free = module.free_intervals
merge = module.merge_intervals

cases = [
    ((0, 10), [], 1, [(0, 10)]),
    ((0, 10), [(0, 10)], 1, []),
    ((0, 10), [(2, 5)], 1, [(0, 2), (5, 10)]),
    ((0, 10), [(-5, 3), (8, 20)], 1, [(3, 8)]),
    ((0, 10), [(2, 4), (4, 8)], 1, [(0, 2), (8, 10)]),
    ((0, 10), [(2, 8), (3, 4)], 1, [(0, 2), (8, 10)]),
    ((0, 10), [(5, 5)], 1, [(0, 10)]),
    ((0, 10), [(2, 7)], 3, [(7, 10)]),
    ((0, 10), [(2, 7)], 4, []),
    ((0, 0), [], 1, []),
    ((-10, 0), [(-8, -2)], 2, [(-10, -8), (-2, 0)]),
    ((0, 10), [(20, 30)], 1, [(0, 10)]),
]

for window, busy, duration, expected in cases:
    original = busy.copy()
    assert free(window, busy, duration) == expected
    assert busy == original

invalid = [
    ((10, 0), [], 1),
    ((0, 10), [(5, 2)], 1),
    ((0, 10), [(30, 20)], 1),
    ((0, 10), [], 0),
    ((0, 10), [], -1),
    ((0, 10), [], True),
    ((0, 10), [], 1.5),
    ((0, 10), [], "1"),
    ((0, 0), [(5, 2)], 1),
]

for args in invalid:
    try:
        free(*args)
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid input accepted")

rng = random.Random(42002)

for _ in range(500):
    lo, hi = sorted((
        rng.randrange(-25, 26),
        rng.randrange(-25, 26),
    ))

    busy = [
        tuple(sorted((
            rng.randrange(-40, 41),
            rng.randrange(-40, 41),
        )))
        for _ in range(rng.randrange(20))
    ]

    minimum = rng.randrange(1, 12)
    original = busy.copy()

    occupied = {
        point
        for start, end in busy
        for point in range(start, end)
    }

    expected = []

    for point in range(lo, hi):
        if point in occupied:
            continue

        if expected and expected[-1][1] == point:
            expected[-1] = (
                expected[-1][0], point + 1
            )
        else:
            expected.append((point, point + 1))

    expected = [
        (start, end)
        for start, end in expected
        if end - start >= minimum
    ]

    assert free((lo, hi), busy, minimum) == expected
    assert busy == original

assert merge([(1, 10), (2, 3)]) == [(1, 10)]
assert merge([(1, 3), (3, 5)]) == [(1, 5)]
assert merge([(1, 1)]) == []
assert merge([]) == []

print("525 independent cases: PASS")
'''


if __name__ == "__main__":
    main(
        benchmark_id="bench-002",
        source=SOURCE,
        task=TASK,
        checker_code=CHECKER,
        order=("treatment", "baseline"),
    )
