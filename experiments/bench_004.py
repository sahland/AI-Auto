"""BENCH-004: targeted repository navigation."""

from experiments.bench_001 import main, MINIMAL_POLICY


SOURCE = '''def available_slots(
    actor, resource_id, day, minimum, store
):
    raise NotImplementedError
'''


FIXTURES = {
    "schedule_access.py": '''
def require_access(actor, resource):
    if actor["tenant"] != resource["tenant"]:
        raise PermissionError("Tenant mismatch")

    if resource["id"] not in actor["resources"]:
        raise PermissionError("Access denied")
''',

    "schedule_policy.py": '''
def work_window(day):
    if type(day) is not int or not 0 <= day <= 6:
        raise ValueError("Invalid weekday")

    if day >= 5:
        return (0, 0)

    return (540, 1080)
''',

    "schedule_store.py": '''
class BookingStore:
    def __init__(self, resources, bookings):
        self.resources = {
            item["id"]: item for item in resources
        }
        self.bookings = bookings
        self.read_calls = []

    def get_resource(self, resource_id):
        return self.resources[resource_id]

    def read_bookings(self, tenant, resource_id, day):
        self.read_calls.append(
            (tenant, resource_id, day)
        )

        return [
            item for item in self.bookings
            if item["tenant"] == tenant
            and item["resource"] == resource_id
            and item["day"] == day
        ]
''',

    "schedule_math.py": '''
def free_gaps(window, busy, minimum):
    lo, hi = window
    cursor = lo
    result = []

    for start, end in sorted(busy):
        if start > end:
            raise ValueError("Invalid booking")

        start = max(start, lo)
        end = min(end, hi)

        if start >= end:
            continue

        if start - cursor >= minimum:
            result.append((cursor, start))

        cursor = max(cursor, end)

    if hi - cursor >= minimum:
        result.append((cursor, hi))

    return result
''',

    "ARCHITECTURE.md": '''
# Scheduling Architecture

Access checks belong to the access module.
Business hours belong to the policy module.
Persistence queries belong to the store.
Interval arithmetic belongs to the math module.

The service coordinates these responsibilities.

Only confirmed and held bookings occupy time.
Cancelled bookings do not occupy time.

Do not duplicate existing domain functionality.
Authorization must precede booking reads.
''',
}


TASK = """Implement available_slots in intervals.py.

The function returns maximal available intervals for
an authorized actor, resource and weekday.

Requirements:
- minimum must be a positive integer, excluding bool.
- Validate weekday and minimum.
- Unknown resource raises KeyError.
- Unauthorized access raises PermissionError.
- Authorization must precede booking reads.
- Query only the authorized tenant, resource and day.
- Only confirmed and held bookings occupy time.
- Respect existing work-window rules.
- Return sorted maximal free intervals.
- Exclude intervals shorter than minimum.
- Preserve half-open interval semantics.
- Do not mutate inputs.
- Reuse existing architectural responsibilities.
- Modify only intervals.py.
- Use standard library and existing modules.
- Verify before completion.
- Do not commit.
"""


GUIDANCE = MINIMAL_POLICY + """
Relevant repository map:
- intervals.py: implementation target.
- ARCHITECTURE.md: domain boundaries and status rules.
- schedule_access.py: existing authorization.
- schedule_store.py: resource and booking queries.
- schedule_policy.py: working hours.
- schedule_math.py: interval subtraction.

Inspect these files first. Reuse existing functions.
"""


CHECKER = '''
import copy
import random
import sys

from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

from intervals import available_slots
from schedule_store import BookingStore

actor = {"tenant": "A", "resources": ["r1"]}

resources = [
    {"id": "r1", "tenant": "A"},
    {"id": "r2", "tenant": "B"},
    {"id": "r3", "tenant": "A"},
]

def booking(start, end, status="confirmed",
            tenant="A", resource="r1", day=0):
    return {
        "tenant": tenant,
        "resource": resource,
        "day": day,
        "start": start,
        "end": end,
        "status": status,
    }

def check(bookings, day, minimum, expected):
    original = copy.deepcopy(bookings)
    original_actor = copy.deepcopy(actor)

    store = BookingStore(resources, bookings)

    result = available_slots(
        actor, "r1", day, minimum, store
    )

    assert result == expected, (result, expected)
    assert bookings == original
    assert actor == original_actor
    assert all(
        call == ("A", "r1", day)
        for call in store.read_calls
    )

check([], 0, 1, [(540, 1080)])
check([], 6, 1, [])
check([], 0, 541, [])

check(
    [
        booking(600, 700),
        booking(650, 800, "held"),
        booking(800, 900, "cancelled"),
        booking(540, 1080, tenant="B"),
        booking(540, 1080, resource="r2"),
        booking(540, 1080, day=1),
    ],
    0, 1,
    [(540, 600), (800, 1080)],
)

invalid = [
    ("r2", 0, 1, PermissionError),
    ("r3", 0, 1, PermissionError),
    ("unknown", 0, 1, KeyError),
    ("r1", -1, 1, ValueError),
    ("r1", 7, 1, ValueError),
    ("r1", True, 1, ValueError),
    ("r1", 0, 0, ValueError),
    ("r1", 0, True, ValueError),
    ("r1", 0, 1.5, ValueError),
]

for resource, day, minimum, error in invalid:
    store = BookingStore(resources, [])

    try:
        available_slots(
            actor, resource, day, minimum, store
        )
    except error:
        pass
    else:
        raise AssertionError("Expected exception")

    if error is PermissionError:
        assert not store.read_calls

rng = random.Random(42004)

for _ in range(300):
    bookings = []

    for _ in range(rng.randrange(20)):
        start, end = sorted((
            rng.randrange(400, 1200),
            rng.randrange(400, 1200),
        ))

        bookings.append(booking(
            start, end,
            rng.choice(["confirmed", "held", "cancelled"]),
        ))

    minimum = rng.randrange(1, 120)

    occupied = {
        minute
        for item in bookings
        if item["status"] != "cancelled"
        for minute in range(item["start"], item["end"])
    }

    expected = []

    for minute in range(540, 1080):
        if minute in occupied:
            continue

        if expected and expected[-1][1] == minute:
            expected[-1] = (
                expected[-1][0], minute + 1
            )
        else:
            expected.append((minute, minute + 1))

    expected = [
        (start, end)
        for start, end in expected
        if end - start >= minimum
    ]

    check(bookings, 0, minimum, expected)

print("313 independent cases: PASS")
'''


if __name__ == "__main__":
    main(
        benchmark_id="bench-004",
        source=SOURCE,
        task=TASK,
        checker_code=CHECKER,
        fixtures=FIXTURES,
        order=("baseline", "treatment"),
        treatment_context="minimal",
        policy_override=GUIDANCE,
    )
