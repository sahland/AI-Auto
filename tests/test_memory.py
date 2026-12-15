import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.context import memory
from core.context.memory import add_memory_command, memory_command
from core.platform_support import WINDOWS


class MemoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.project = self.make_project("project")
        self.store = self.root / "memory"

    def make_project(self, name):
        project = self.root / name
        project.mkdir()
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        (project / "src").mkdir()
        (project / "src/API.md").write_text("Stable API\n", encoding="utf-8", newline="\n")
        return project

    def command(self, action, *args, project=None, store=None, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "aiauto", "memory", "--project",
             str(project or self.project), "--store", str(store or self.store),
             action, *args],
            capture_output=True,
        )
        self.assertEqual(result.returncode, code, result.stderr.decode())
        if code == 2:
            self.assertEqual(result.stdout, b"")
            return result
        return json.loads(result.stdout), result.stdout

    def candidate(self, record_id="api", *args):
        record, _ = self.command(
            "candidate", record_id, "--category", "invariant",
            "--statement", "Stable API — café.", "--scope", "src", "--tag", "api",
            "--source", "src/API.md", *args,
        )
        return record["candidate_sha256"]

    def approve(self, record_id, digest, *args, code=0):
        return self.command("approve", record_id, "--approved-by", "developer",
                            "--expect", digest, *args, code=code)

    def retrieve(self, *args, budget=4096, code=0):
        return self.command("retrieve", "--scope", "src", "--term", "API",
                            "--budget", str(budget), *args, code=code)

    def test_explicit_approval_binds_candidate_content(self):
        digest = self.candidate()
        self.assertEqual(self.retrieve()[0]["records"], [])
        self.approve("api", "0" * 64, code=2)
        self.assertEqual(self.retrieve()[0]["records"], [])
        self.command("candidate", "api", "--category", "failure", "--statement", "replace",
                     "--scope", ".", "--source", "src/API.md", code=2)
        self.approve("api", digest, "--evidence-ref", "accepted-task-42")
        result = self.retrieve()[0]["records"][0]
        self.assertEqual(result["id"], "api")
        self.assertEqual(result["sources"], ["src/API.md"])
        stored = json.loads(next(self.store.rglob("api.json")).read_bytes())
        self.assertEqual(stored["approval"]["approved_by"], "developer")
        self.assertEqual(stored["evidence_ref"], "accepted-task-42")
        self.assertEqual(stored["sources"][0]["sha256"],
                         hashlib.sha256(b"Stable API\n").hexdigest())
        self.approve("api", digest, code=2)

    def test_unrelated_changes_preserve_current_record_and_changes_stick(self):
        self.approve("api", self.candidate())
        (self.project / "other").write_text("unrelated")
        self.assertEqual(self.command("validate")[0], {"api": "approved"})
        (self.project / "src/API.md").write_text("Changed")
        self.assertEqual(self.retrieve()[0]["records"], [])
        (self.project / "src/API.md").write_text("Stable API\n")
        self.assertEqual(self.command("validate", code=1)[0], {"api": "stale"})

    def test_removed_source_and_stale_candidate(self):
        self.approve("api", self.candidate())
        digest = self.candidate("second")
        (self.project / "src/API.md").unlink()
        self.approve("second", digest, code=2)
        self.assertEqual(self.command("validate", code=1)[0],
                         {"api": "stale", "second": "stale"})

    def test_project_isolation_and_strict_record_loading(self):
        self.candidate()
        other = self.make_project("other")
        self.assertEqual(self.command("validate", project=other)[0], {})
        path = next(self.store.rglob("api.json"))
        record = json.loads(path.read_bytes())
        path.write_text(json.dumps({**record, "project": str(other)}))
        self.command("validate", code=2)
        path.write_text(json.dumps({**record, "schema_version": True}))
        self.command("validate", code=2)
        path.write_text('{"id":"api","id":"api"}')
        self.command("validate", code=2)

    @unittest.skipIf(WINDOWS, "Uses POSIX os.mkfifo; Windows reparse/hard-link/ADS rejection is verified in qualify-windows.ps1")
    def test_unsafe_sources_and_nested_store(self):
        outside = self.root / "outside"
        outside.write_text("outside")
        (self.project / "src/link").symlink_to(outside)
        (self.project / "src/dirlink").symlink_to(self.root, target_is_directory=True)
        os.link(outside, self.project / "src/hard")
        os.mkfifo(self.project / "src/pipe")
        for path in (str(outside), "../outside", "src/../src/API.md", ".git/config",
                     "src/link", "src/dirlink/outside", "src/hard", "src/pipe"):
            with self.subTest(path=path):
                self.command("candidate", "unsafe", "--category", "failure",
                             "--statement", "unsafe", "--scope", ".", "--source", path, code=2)
        self.command("validate", store=self.project / "external", code=2)
        self.approve("api", self.candidate())
        (self.project / "src/API.md").unlink()
        (self.project / "src/API.md").symlink_to(outside)
        self.assertEqual(self.command("validate", code=1)[0], {"api": "stale"})

    def test_matching_scope_order_and_complete_byte_budget(self):
        self.approve("z", self.candidate("z"))
        self.approve("a", self.candidate("a", "--statement", "API responses keep a verified contract."))
        (self.project / "AGENTS.md").write_text("Global mandatory — café\n", encoding="utf-8", newline="\n")
        (self.project / "src/AGENTS.md").write_text("Module mandatory\n", encoding="utf-8", newline="\n")
        full, raw = self.retrieve("--tag", "API")
        self.assertEqual(raw, self.retrieve("--tag", "API")[1])
        self.assertEqual([record["id"] for record in full["records"]], ["a", "z"])
        self.assertEqual(full["instructions"], {
            "AGENTS.md": "Global mandatory — café\n",
            "src/AGENTS.md": "Module mandatory\n",
        })
        self.assertEqual(self.retrieve(budget=len(raw))[1], raw)
        smaller, output = self.retrieve(budget=len(raw) - 1)
        self.assertLessEqual(len(output), len(raw) - 1)
        self.assertEqual(smaller["records"], full["records"][:1])
        self.assertEqual(smaller["omitted_records"], 1)
        self.assertEqual(smaller["instructions"], full["instructions"])
        self.retrieve(budget=10, code=2)
        self.assertEqual(self.retrieve("--tag", "absent")[0]["records"], [])
        self.assertEqual(self.retrieve("--term", "apis")[0]["records"], [])
        self.assertEqual(self.command("retrieve", "--scope", ".", "--term", "api",
                                      "--budget", "4096")[0]["records"], [])

    def test_extra_instruction_must_exist_and_fit(self):
        (self.project / "POLICY.md").write_text("Required project policy")
        (self.project / "src/AGENTS.override.md").write_text("Required scoped policy")
        result, _ = self.retrieve("--instruction", "POLICY.md")
        self.assertEqual(result["instructions"], {
            "POLICY.md": "Required project policy",
            "src/AGENTS.override.md": "Required scoped policy",
        })
        self.retrieve("--instruction", "missing.md", code=2)
        (self.project / "POLICY.md").write_text("é" * 4096)
        self.retrieve("--instruction", "POLICY.md", code=2)

    def test_default_store_is_external(self):
        home = self.root / "home"
        home.mkdir()
        parser = argparse.ArgumentParser()
        add_memory_command(parser.add_subparsers())
        args = parser.parse_args([
            "memory", "--project", str(self.project), "candidate", "api",
            "--category", "invariant", "--statement", "Stable API.",
            "--scope", ".", "--source", "src/API.md",
        ])
        output = io.BytesIO()
        with patch.object(Path, "home", return_value=home), patch("sys.stdout") as stdout:
            stdout.buffer = output
            self.assertEqual(memory_command(args), 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "candidate")
        self.assertEqual(len(list((home / ".local/state/aiauto/memory").rglob("api.json"))), 1)

    def test_concurrent_candidates_cannot_replace_same_id(self):
        command = [
            sys.executable, "-m", "aiauto", "memory", "--project", str(self.project),
            "--store", str(self.store), "candidate", "api", "--category", "invariant",
            "--scope", ".", "--source", "src/API.md", "--statement",
        ]
        with subprocess.Popen([*command, "First API."], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as first:
            with subprocess.Popen([*command, "Second API."], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) as second:
                outputs = [first.communicate()[0], second.communicate()[0]]
        self.assertEqual(sorted([first.returncode, second.returncode]), [0, 2])
        approved, _ = self.approve("api", json.loads(next(filter(None, outputs)))["candidate_sha256"])
        self.assertIn(approved["statement"], {"First API.", "Second API."})

    def in_process(self, action, *args):
        parser = argparse.ArgumentParser()
        add_memory_command(parser.add_subparsers())
        parsed = parser.parse_args([
            "memory", "--project", str(self.project), "--store", str(self.store),
            action, *args,
        ])
        output = io.BytesIO()
        with patch("sys.stdout") as stdout, patch("sys.stderr"):
            stdout.buffer = output
            code = memory_command(parsed)
        return code, output.getvalue()

    def two_source_interleaving(self, action):
        first = self.project / "src/API.md"
        (self.project / "src/second.md").write_text("Second source")
        expected = self.candidate("api", "--source", "src/second.md")
        if action == "retrieve":
            self.approve("api", expected)
            args = ("--scope", "src", "--term", "API", "--budget", "4096")
        else:
            args = ("api", "--approved-by", "developer", "--expect", expected)
        original = memory.digest_source

        def digest(project, path):
            result = original(project, path)
            if path == "src/second.md":
                first.write_text("Changed after the first source was read")
            return result

        with patch.object(memory, "digest_source", side_effect=digest):
            self.assertEqual(self.in_process(action, *args), (2, b""))
        if action == "approve":
            record = json.loads(next(self.store.rglob("api.json")).read_bytes())
            self.assertEqual(record["status"], "candidate")

    def test_approval_rechecks_two_source_interleaving(self):
        self.two_source_interleaving("approve")

    def test_retrieval_rechecks_two_source_interleaving(self):
        self.two_source_interleaving("retrieve")

    def test_instruction_disappearing_after_initial_lookup_is_rejected(self):
        path = self.project / "src/AGENTS.md"
        path.write_text("Mandatory")
        original = memory.Artifact.open

        def open_artifact(location, **kwargs):
            if location.path == path:
                path.unlink()
            return original(location, **kwargs)

        with patch.object(memory.Artifact, "open", open_artifact):
            self.assertEqual(self.in_process(
                "retrieve", "--scope", "src", "--term", "API", "--budget", "4096",
            ), (2, b""))

    def test_conflicting_instructions_require_order_and_full_budget(self):
        names = ("src/AGENTS.override.md", "src/AGENTS.md")
        for name in names:
            (self.project / name).write_text(name * 4)
        self.retrieve(code=2)
        self.retrieve("--instruction", names[0], code=2)
        inventory = tuple(arg for name in names for arg in ("--instruction", name))
        result, raw = self.retrieve(*inventory)
        self.assertEqual(result["instruction_order"], list(names))
        self.assertEqual(self.retrieve(*inventory, budget=len(raw))[1], raw)
        self.retrieve(*inventory, budget=len(raw) - 1, code=2)

    def rotate_store(self):
        namespace = next(self.store.iterdir())
        retired = self.root / "retired"
        namespace.rename(retired)
        namespace.mkdir(mode=0o700)
        return retired

    @unittest.skipIf(WINDOWS, "POSIX open-directory rename; Windows directory guards deny delete/rename sharing while open")
    def test_store_rotation_before_commit_leaves_retired_directory_untouched(self):
        expected = self.candidate()
        original = os.fsync
        retired = None
        entries = None

        def rotate(fd):
            nonlocal retired, entries
            original(fd)
            retired = self.rotate_store()
            entries = {path.name: path.read_bytes() for path in retired.iterdir()}

        with patch.object(memory.os, "fsync", side_effect=rotate):
            self.assertEqual(self.in_process(
                "approve", "api", "--approved-by", "developer", "--expect", expected,
            ), (2, b""))
        self.assertEqual({path.name: path.read_bytes() for path in retired.iterdir()}, entries)
        self.assertEqual(list(next(self.store.iterdir()).iterdir()), [])

    @unittest.skipIf(WINDOWS, "POSIX open-directory rename; Windows directory guards deny delete/rename sharing while open")
    def test_store_rotation_after_commit_keeps_success(self):
        expected = self.candidate()
        original = os.replace
        retired = None

        def rotate(*args, **kwargs):
            nonlocal retired
            original(*args, **kwargs)
            retired = self.rotate_store()

        with patch.object(memory.os, "replace", side_effect=rotate):
            code, output = self.in_process(
                "approve", "api", "--approved-by", "developer", "--expect", expected,
            )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)["status"], "approved")
        self.assertEqual(json.loads((retired / "api.json").read_bytes())["status"], "approved")

    def test_scope_alias_is_rejected_or_distinct_by_filesystem(self):
        self.approve("api", self.candidate())
        alias = self.project / "SRC"
        args = ("--scope", "SRC", "--term", "API", "--budget", "4096")
        if alias.exists():
            self.command("retrieve", *args, code=2)
            self.command("candidate", "alias", "--category", "invariant",
                         "--statement", "Alias", "--scope", "SRC",
                         "--source", "src/API.md", code=2)
        else:
            alias.mkdir()
            (alias / "AGENTS.md").write_text("Distinct scope")
            data, _ = self.command("retrieve", *args)
            self.assertEqual(data["records"], [])
            self.assertEqual(data["instructions"], {"SRC/AGENTS.md": "Distinct scope"})
        self.assertEqual(self.retrieve()[0]["records"][0]["id"], "api")
