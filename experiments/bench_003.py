"""BENCH-003: minimal context ablation."""

from experiments.bench_001 import main
from experiments.bench_002 import SOURCE, TASK, CHECKER


if __name__ == "__main__":
    main(
        benchmark_id="bench-003",
        source=SOURCE,
        task=TASK,
        checker_code=CHECKER,
        order=("treatment", "baseline"),
        treatment_context="minimal",
    )
