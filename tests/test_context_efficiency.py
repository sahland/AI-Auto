import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from core.context import navigate
from core.quality.fingerprint import checkout_identity


ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-B", "-m", "aiauto", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


class ContextNavigationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "repo"
        self.project.mkdir()
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        self.proj_key = {
            "project": str(self.project),
            "root_identity": list(checkout_identity(self.project)),
        }

    def test_python_outline_and_deduplicated_symbol_extract(self):
        sample = (
            "HEADER = 1\n\n"
            "def alpha():\n"
            "    return 1\n\n"
            "class Box:\n"
            "    @staticmethod\n"
            "    def method():\n"
            "        return 2\n\n"
            "async def omega():\n"
            "    return 3\n"
        )
        (self.project / "mod.py").write_text(sample, encoding="utf-8")

        out = navigate.outline(self.project and self.proj_key, "mod.py")
        names = [e["name"] for e in out["entries"]]
        self.assertEqual(names, ["alpha", "Box", "Box.method", "omega"])
        self.assertEqual(out["entries"][2]["start_line"], 7)  # includes @staticmethod

        # Requesting both Box and Box.method merges overlapping spans without duplicating bytes.
        extracted = navigate.extract(self.proj_key, "mod.py", ["Box", "Box.method", "omega"])
        self.assertEqual(len(extracted["sections"]), 2)
        self.assertEqual(extracted["sections"][0]["symbols"], ["Box", "Box.method"])
        self.assertIn("def method():", extracted["sections"][0]["text"])
        self.assertIn("async def omega():", extracted["sections"][1]["text"])
        self.assertLess(extracted["returned_bytes"], out["total_bytes"])

        # Fails closed if byte budget cannot fit requested authoritative code.
        with self.assertRaisesRegex(ValueError, "Byte budget"):
            navigate.extract(self.proj_key, "mod.py", ["Box"], budget=20)

    def test_markdown_outline_ignores_fenced_headings_and_extracts_section(self):
        doc = (
            "# Title\n\n"
            "Intro.\n\n"
            "## Alpha\n"
            "```sh\n"
            "# not a heading\n"
            "echo ok\n"
            "```\n"
            "Alpha body.\n\n"
            "## Beta\n"
            "Beta body.\n"
        )
        (self.project / "GUIDE.md").write_text(doc, encoding="utf-8")
        out = navigate.outline(self.proj_key, "GUIDE.md")
        self.assertEqual([e["name"] for e in out["entries"]], ["Title", "Alpha", "Beta"])

        extracted = navigate.extract(self.proj_key, "GUIDE.md", ["alpha"])
        self.assertEqual(len(extracted["sections"]), 1)
        self.assertIn("Alpha body.", extracted["sections"][0]["text"])
        self.assertNotIn("Beta body.", extracted["sections"][0]["text"])

    def test_cli_inspect_security_and_unknown_symbol(self):
        outside = self.root / "secret.py"
        outside.write_text("SECRET = 1\n", encoding="utf-8")
        (self.project / "link.py").symlink_to(outside)
        (self.project / "ok.py").write_text("def keep():\n    return 1\n", encoding="utf-8", newline="\n")

        for bad in ("link.py", "../secret.py", ".git/config"):
            proc = run_cli("inspect", "--project", str(self.project), "--file", bad)
            self.assertEqual(proc.returncode, 2, bad)

        missing_sym = run_cli("inspect", "--project", str(self.project), "--file", "ok.py", "--symbol", "nope")
        self.assertEqual(missing_sym.returncode, 2)

        ok = run_cli("inspect", "--project", str(self.project), "--file", "ok.py", "--symbol", "keep")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        payload = json.loads(ok.stdout)
        self.assertEqual(payload["sections"][0]["text"], "def keep():\n    return 1\n")


class MemoryContextEfficiencyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "repo"
        self.project.mkdir()
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        (self.project / "src").mkdir()
        (self.project / "src/a.py").write_text("A = 1\n", encoding="utf-8")
        self.store = self.root / "memory"

    def mem(self, *args, code=0):
        proc = run_cli("memory", "--project", str(self.project), "--store", str(self.store), *args)
        self.assertEqual(proc.returncode, code, proc.stderr)
        return json.loads(proc.stdout) if code == 0 else proc

    def add_approved(self, rec_id, category, scope, statement):
        cand = self.mem(
            "candidate", rec_id, "--category", category,
            "--statement", statement, "--scope", scope, "--tag", "auth", "--source", "src/a.py",
        )
        self.mem("approve", rec_id, "--approved-by", "dev", "--expect", cand["candidate_sha256"])

    def test_priority_ordering_keeps_narrow_invariants_under_tight_budget(self):
        # Broad low-priority record with alphabetically earlier ID ("aaa") vs narrow invariant ("zzz").
        self.add_approved("aaa-broad-impl", "implementation", ".", "auth detail " + ("x" * 200))
        self.add_approved("mmm-narrow-arch", "architecture", "src", "auth module boundary")
        self.add_approved("zzz-narrow-inv", "invariant", "src", "auth token invariant")

        full = self.mem("retrieve", "--scope", "src", "--tag", "auth", "--budget", "4096")
        self.assertEqual(
            [r["id"] for r in full["records"]],
            ["zzz-narrow-inv", "mmm-narrow-arch", "aaa-broad-impl"],
        )

        # Under a tight budget that fits only 1 record, the narrow invariant wins.
        tight_budget = len(json.dumps({
            "instruction_digests": {}, "instruction_order": [], "instructions": {},
            "omitted_records": 2, "records": [full["records"][0]],
        }, separators=(",", ":"), sort_keys=True)) + 1
        tight = self.mem("retrieve", "--scope", "src", "--tag", "auth", "--budget", str(tight_budget))
        self.assertEqual([r["id"] for r in tight["records"]], ["zzz-narrow-inv"])
        self.assertEqual(tight["omitted_records"], 2)

    def test_broader_invariant_outranks_narrow_implementation_under_tight_budget(self):
        self.add_approved("narrow-impl", "implementation", "src", "auth helper detail")
        self.add_approved("root-inv", "invariant", ".", "auth security invariant")

        full = self.mem("retrieve", "--scope", "src", "--tag", "auth", "--budget", "4096")
        self.assertEqual([r["id"] for r in full["records"]], ["root-inv", "narrow-impl"])

        tight_budget = len(json.dumps({
            "instruction_digests": {}, "instruction_order": [], "instructions": {},
            "omitted_records": 1, "records": [full["records"][0]],
        }, separators=(",", ":"), sort_keys=True)) + 1
        tight = self.mem("retrieve", "--scope", "src", "--tag", "auth", "--budget", str(tight_budget))
        self.assertEqual([r["id"] for r in tight["records"]], ["root-inv"])
        self.assertEqual(tight["omitted_records"], 1)

    def test_known_instruction_deduplicates_unchanged_and_reemits_on_change(self):
        agents = self.project / "AGENTS.md"
        gemini = self.project / "GEMINI.md"
        agents.write_text("Mandatory security rule: " + ("S" * 400) + "\n", encoding="utf-8")
        gemini.write_text("Antigravity rule: " + ("G" * 300) + "\n", encoding="utf-8")
        self.add_approved("inv-1", "invariant", "src", "auth check")

        # First retrieval: full mandatory instructions delivered with digests.
        first_proc = run_cli(
            "memory", "--project", str(self.project), "--store", str(self.store),
            "retrieve", "--scope", "src", "--tag", "auth", "--instruction", "GEMINI.md", "--budget", "4096",
        )
        self.assertEqual(first_proc.returncode, 0, first_proc.stderr)
        first = json.loads(first_proc.stdout)
        self.assertEqual(first["instruction_order"], ["AGENTS.md", "GEMINI.md"])
        self.assertEqual(set(first["instructions"]), {"AGENTS.md", "GEMINI.md"})
        self.assertEqual(
            first["instruction_digests"]["AGENTS.md"],
            hashlib.sha256(agents.read_bytes()).hexdigest(),
        )

        # Second retrieval with known digests: unchanged bodies omitted, order & digests preserved.
        second_proc = run_cli(
            "memory", "--project", str(self.project), "--store", str(self.store),
            "retrieve", "--scope", "src", "--tag", "auth", "--instruction", "GEMINI.md",
            "--known-instruction", f"AGENTS.md={first['instruction_digests']['AGENTS.md']}",
            "--known-instruction", f"GEMINI.md={first['instruction_digests']['GEMINI.md']}",
            "--budget", "4096",
        )
        self.assertEqual(second_proc.returncode, 0, second_proc.stderr)
        second = json.loads(second_proc.stdout)
        self.assertEqual(second["instructions"], {})
        self.assertEqual(second["unchanged_instructions"], ["AGENTS.md", "GEMINI.md"])
        self.assertEqual(second["instruction_order"], ["AGENTS.md", "GEMINI.md"])
        self.assertEqual(second["instruction_digests"], first["instruction_digests"])
        self.assertLess(len(second_proc.stdout), len(first_proc.stdout) - 600)

        # Modifying AGENTS.md by 1 byte forces full re-emission of AGENTS.md while keeping GEMINI.md deduped.
        agents.write_text("Mandatory security rule: " + ("S" * 400) + "!\n", encoding="utf-8", newline="\n")
        third_proc = run_cli(
            "memory", "--project", str(self.project), "--store", str(self.store),
            "retrieve", "--scope", "src", "--tag", "auth", "--instruction", "GEMINI.md",
            "--known-instruction", f"AGENTS.md={first['instruction_digests']['AGENTS.md']}",
            "--known-instruction", f"GEMINI.md={first['instruction_digests']['GEMINI.md']}",
            "--budget", "4096",
        )
        self.assertEqual(third_proc.returncode, 0, third_proc.stderr)
        third = json.loads(third_proc.stdout)
        self.assertEqual(set(third["instructions"]), {"AGENTS.md"})
        self.assertTrue(third["instructions"]["AGENTS.md"].endswith("!\n"))
        self.assertEqual(third["unchanged_instructions"], ["GEMINI.md"])

        # Malformed --known-instruction is rejected.
        self.mem("retrieve", "--scope", "src", "--tag", "auth", "--known-instruction", "bad", "--budget", "4096", code=2)
        self.mem("retrieve", "--scope", "src", "--tag", "auth", "--known-instruction", "AGENTS.md=nothex", "--budget", "4096", code=2)

    def test_validate_details_identifies_changed_sources_without_reapproving(self):
        self.add_approved("inv-1", "invariant", "src", "auth check")
        fresh = self.mem("validate", "--details")
        self.assertEqual(fresh["inv-1"]["status"], "approved")
        self.assertEqual(fresh["inv-1"]["changed_sources"], [])

        (self.project / "src/a.py").write_text("x = 2\n", encoding="utf-8")
        stale_proc = run_cli(
            "memory", "--project", str(self.project), "--store", str(self.store),
            "validate", "--details",
        )
        self.assertEqual(stale_proc.returncode, 1)
        stale = json.loads(stale_proc.stdout)
        self.assertEqual(stale["inv-1"]["status"], "stale")
        self.assertEqual(stale["inv-1"]["changed_sources"], ["src/a.py"])
        # Default validate output stays compact {id: status}.
        plain = run_cli("memory", "--project", str(self.project), "--store", str(self.store), "validate")
        self.assertEqual(plain.returncode, 1)
        self.assertEqual(json.loads(plain.stdout), {"inv-1": "stale"})


class ReplayMeasurementTests(unittest.TestCase):
    def test_replay_multi_read_targets_reduces_reads_and_bytes_with_full_coverage(self):
        proj_key = {"project": str(ROOT), "root_identity": list(checkout_identity(ROOT))}
        # Targets that required multiple chunked/overlapping reads in the baseline review session.
        replay_cases = [
            ("adapters/codex/task_execution.py", 3, ["checkout_execution", "upgrade_checkout", "run_locked", "host_verification"]),
            ("core/execution/task.py", 3, ["assess", "update", "task_context", "task_command", "add_task_command"]),
            ("core/quality/receipt.py", 2, ["read_receipt", "validate_receipt"]),
            ("core/context/memory.py", 2, ["store_directory", "validated_scope", "bounded_context"]),
            ("core/measurement/economics.py", 2, ["verification", "report", "compact"]),
        ]
        baseline_reads = sum(reads for _, reads, _ in replay_cases)
        targeted_reads = len(replay_cases)
        full_bytes = 0
        targeted_bytes = 0

        for rel_path, _, symbols in replay_cases:
            extracted = navigate.extract(proj_key, rel_path, symbols)
            full_bytes += extracted["total_bytes"]
            targeted_bytes += extracted["returned_bytes"]
            covered = {sym for sec in extracted["sections"] for sym in sec["symbols"]}
            self.assertEqual(covered, set(symbols), rel_path)

        self.assertEqual(baseline_reads, 12)
        self.assertEqual(targeted_reads, 5)
        self.assertLess(targeted_bytes, full_bytes)

    def test_ambiguous_symbols_nested_fences_and_trailing_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp).resolve()
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            (project / "props.py").write_text(
                "class Box:\n"
                "    @property\n"
                "    def val(self):\n"
                "        return 1\n"
                "\n"
                "    @val.setter\n"
                "    def val(self, v):\n"
                "        self._v = v\n",
                encoding="utf-8",
            )
            (project / "guide.md").write_text(
                "# Guide\n"
                "## C#\n"
                "````markdown\n"
                "```sh\n"
                "# not a heading\n"
                "```\n"
                "````\n"
                "still in C# section\n"
                "## Usage ##\n"
                "first usage\n"
                "### Usage\n"
                "nested usage\n",
                encoding="utf-8",
            )
            proj_key = {"project": str(project), "root_identity": list(checkout_identity(project))}

            # Duplicate Python property/setter raises Ambiguous; @line disambiguates.
            with self.assertRaisesRegex(ValueError, "Ambiguous"):
                navigate.extract(proj_key, "props.py", ["Box.val"])
            getter = navigate.extract(proj_key, "props.py", ["Box.val@2"])
            self.assertIn("@property", getter["sections"][0]["text"])
            self.assertNotIn("@val.setter", getter["sections"][0]["text"])
            setter = navigate.extract(proj_key, "props.py", ["Box.val@6"])
            self.assertIn("@val.setter", setter["sections"][0]["text"])

            # Markdown: C# keeps #, 4-backtick nested fence doesn't close early, duplicate Usage raises Ambiguous.
            md_outline = navigate.outline(proj_key, "guide.md")
            names = [e["name"] for e in md_outline["entries"]]
            self.assertEqual(names, ["Guide", "C#", "Usage", "Usage"])
            csharp = navigate.extract(proj_key, "guide.md", ["C#"])
            self.assertIn("still in C# section", csharp["sections"][0]["text"])
            with self.assertRaisesRegex(ValueError, "Ambiguous"):
                navigate.extract(proj_key, "guide.md", ["Usage"])
            first_usage = navigate.extract(proj_key, "guide.md", ["Usage@9"])
            self.assertIn("first usage", first_usage["sections"][0]["text"])


if __name__ == "__main__":
    unittest.main()
