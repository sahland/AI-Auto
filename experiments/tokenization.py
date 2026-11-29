"""AI-Auto: comparative tokenization experiments."""

import json
import os
from pathlib import Path
from importlib.metadata import version

ROOT = Path(__file__).resolve().parents[1]

os.environ["TIKTOKEN_CACHE_DIR"] = str(
    ROOT / "cache" / "tiktoken"
)

import tiktoken


RULES = [
    "Modify only files within the approved scope.",
    "Read applicable module instructions before editing.",
    "Preserve public API compatibility.",
    "Run relevant tests before completion.",
    "Report checks that could not be executed.",
    "Never claim verification without evidence.",
]

RULES_RU = [
    "Изменяй только файлы в согласованных границах.",
    "Перед изменениями прочитай применимые инструкции модуля.",
    "Сохраняй совместимость публичного API.",
    "Запускай релевантные тесты перед завершением.",
    "Сообщай о проверках, которые не удалось выполнить.",
    "Никогда не заявляй о проверке без доказательств.",
]

plain = "\n".join(RULES)

markdown = (
    "## Constraints\n"
    + "\n".join(f"- {rule}" for rule in RULES)
)

verbose = """
During implementation, ensure that modifications
are made exclusively to files that fall within the
approved scope of the current task.

Before making changes, read the instructions that
apply to the relevant module.

Ensure that the compatibility of the public API
is preserved throughout the implementation.

Before declaring the work complete, execute the
tests that are relevant to the changes.

Explicitly report any verification checks that
could not be executed.

Do not claim that verification was performed
unless there is evidence supporting that claim.
""".strip()

report = {
    "status": "FAIL",
    "file": "src/auth/TokenService.cs",
    "symbol": "RefreshAsync",
    "issue": "Missing token rotation validation",
    "next": "Inspect session repository",
}

report_text = "\n".join(
    f"{key}: {value}" for key, value in report.items()
)

full_log = "\n".join(
    [f"PASS test_{i:04d}" for i in range(1, 999)]
    + [
        "FAIL test_token_rotation",
        "FAIL test_session_expiry",
    ]
)

filtered_log = """Total: 1000
Passed: 998
Failed: 2
Failures:
- test_token_rotation
- test_session_expiry
Full log retained separately."""

experiments = {
    "EXP-002: Instruction formats": {
        "Plain text": plain,
        "Markdown": markdown,
        "JSON pretty": json.dumps(
            {"constraints": RULES},
            indent=2,
        ),
        "JSON compact": json.dumps(
            {"constraints": RULES},
            separators=(",", ":"),
        ),
        "YAML": (
            "constraints:\n"
            + "\n".join(f"  - {r}" for r in RULES)
        ),
    },
    "EXP-003: Instruction language": {
        "English": plain,
        "Russian": "\n".join(RULES_RU),
    },
    "EXP-004: Instruction verbosity": {
        "Direct": plain,
        "Verbose": verbose,
    },
    "EXP-005: Instruction duplication": {
        "Single copy": plain,
        "Two copies": plain + "\n\n" + plain,
        "Three copies": "\n\n".join([plain] * 3),
    },
    "EXP-006: Agent reports": {
        "Key-value text": report_text,
        "JSON pretty": json.dumps(report, indent=2),
        "JSON compact": json.dumps(
            report,
            separators=(",", ":"),
        ),
    },
    "EXP-007: Tool output filtering": {
        "Raw log": full_log,
        "Filtered log": filtered_log,
    },
}

encodings = {
    name: tiktoken.get_encoding(name)
    for name in ("o200k_base", "cl100k_base")
}

print("=== AI-AUTO TOKENIZATION LAB ===")
print("tiktoken:", version("tiktoken"))
print("Measurement: estimated text tokens")
print("Actual model token usage: not measured")

for title, variants in experiments.items():
    print(f"\n=== {title} ===")

    print(
        f"{'Variant':<20}"
        f"{'Bytes':>9}"
        f"{'Chars':>9}"
        f"{'o200k':>9}"
        f"{'cl100k':>9}"
    )

    for name, content in variants.items():
        counts = [
            len(enc.encode_ordinary(content))
            for enc in encodings.values()
        ]

        print(
            f"{name:<20}"
            f"{len(content.encode('utf-8')):>9}"
            f"{len(content):>9}"
            f"{counts[0]:>9}"
            f"{counts[1]:>9}"
        )

print("\n=== LIMITATIONS ===")
print("Synthetic fixtures only.")
print("No model inference performed by this script.")
print("No instruction compliance measurement.")
print("No provider billing measurement.")
print("No proof of exact GPT-6 tokenization.")
