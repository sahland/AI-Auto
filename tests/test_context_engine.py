import json
import unittest
from pathlib import Path
from unittest.mock import patch

import test_context_efficiency
from core.platform_support import WINDOWS

POSIX_PARSER_REASON = "Optional external TS/C#/Kotlin parser helpers target POSIX/macOS toolchains; explicit --lines and Python/Markdown navigation remain active"


class ContextEngineTests(unittest.TestCase):
    setUp = test_context_efficiency.ContextNavigationTests.setUp

    def inspect(self, *args, code=0):
        proc = test_context_efficiency.run_cli("inspect", "--project", str(self.project), *args)
        self.assertEqual(proc.returncode, code, proc.stderr)
        return json.loads(proc.stdout) if code == 0 else proc.stderr

    def entries(self, outline):
        return [dict(zip(outline["entry_fields"], row, strict=True)) for row in outline["entries"]]

    def test_explicit_multifile_ranges_and_exact_unicode_budget(self):
        (self.project / "a.py").write_text("class Box:\n    def expand(self):\n        return '🎯'\n", encoding="utf-8")
        (self.project / "b.md").write_text("# Contract\nUse the selected source.\n", encoding="utf-8")
        opts = ("--select", "b.md", "Contract", "--outline", "a.py", "--select", "a.py", "Box",
                "--select", "a.py", "Box.expand", "--lines", "a.py", "2:3")
        response = self.inspect(*opts)
        from core.context.memory import encode

        exact = len(encode(response)) + 1
        self.assertEqual(self.inspect(*opts, "--budget", str(exact)), response)
        self.assertIn("Byte budget", self.inspect(*opts, "--budget", str(exact - 1), code=2))
        a, b = response["files"]
        self.assertEqual((a["file"], b["file"]), ("a.py", "b.md"))
        self.assertEqual(len(a["sections"]), 1)
        self.assertEqual(a["sections"][0]["symbols"], ["Box", "Box.expand"])
        for out in (a, b):
            raw = (self.project / out["file"]).read_bytes()
            for item in out["sections"]:
                self.assertEqual(raw[item["start_byte"]:item["end_byte"]], item["text"].encode())

    def test_explicit_line_fallback_does_not_infer_syntax(self):
        source = self.project / "broken.kt"
        source.write_bytes(b"fun missing(\r\n    incomplete\r\n")
        result = self.inspect("--lines", "broken.kt", "2:2")["files"][0]
        self.assertEqual(result["sections"][0]["text"], "    incomplete\r\n")
        self.assertEqual(result["navigation"], "explicit_lines")
        self.assertIn("outside", result["excluded"])

    @unittest.skipIf(WINDOWS, POSIX_PARSER_REASON)
    def test_typescript_overloads_annotations_generic_and_exact_emoji_offsets(self):
        text = (
            "// class Fake {}\n"
            "export interface Entry<T> { value: T; }\n"
            "@sealed\n"
            "export class Ledger<T> {\n"
            "  note = \"🎯 class StillFake {}\"; read(x: string): T; read(x: number): T;\n"
            "  read(\n    x: string | number,\n  ): T { throw Error(String(x)); }\n"
            "  constructor(readonly value: T) {}\n"
            "}\n"
            "export namespace tools { export type Pair<A,B> = [A,B]; }\n"
        )
        file = self.project / "ledger.ts"
        file.write_text(text)
        result = self.inspect("--outline", "ledger.ts")["files"][0]
        if not result:
            self.fail("TypeScript outline was absent")
        entries = self.entries(result)
        names = {entry["name"] for entry in entries}
        self.assertTrue({"Entry", "Entry.value", "Ledger", "Ledger.constructor", "tools.Pair"} <= names)
        self.assertFalse(any("Fake" in name for name in names))
        overloads = [entry for entry in entries if entry["name"] == "Ledger.read"]
        self.assertEqual(len(overloads), 3)
        self.assertIn("Ambiguous", self.inspect("--select", "ledger.ts", "Ledger.read@5", code=2))
        query = [f"Ledger.read@{entry['start_line']}:{entry['start_column']}" for entry in overloads[:2]]
        selected = self.inspect("--select", "ledger.ts", query[1], "--select", "ledger.ts", query[0])["files"][0]
        self.assertEqual([item["text"] for item in selected["sections"]], ["read(x: string): T;", "read(x: number): T;"])
        opening = next(e for e in entries if e["name"] == "Ledger")
        self.assertEqual(file.read_bytes()[opening["start_byte"]:opening["end_byte"]][:7], b"@sealed")
        self.assertTrue(any(e["end_line"] - e["start_line"] >= 2 for e in overloads))

    @unittest.skipIf(WINDOWS, POSIX_PARSER_REASON)
    def test_typescript_tsx_javascript_and_jsx(self):
        examples = {"card.tsx": "export const Card = <T,>({value}: {value:T}) => <div>{String(value)}</div>;\n",
                    "panel.jsx": "export function Panel(props) { return <article>{props.name}</article>; }\n",
                    "flow.js": "export class Flow { constructor() {} run() { return /class Foo/.test('test'); } }\n"}
        query = {"card.tsx": "Card", "panel.jsx": "Panel", "flow.js": "Flow.run"}
        for path, text in examples.items():
            (self.project / path).write_text(text)
        output = self.inspect(*(arg for path, symbol in query.items() for arg in ("--select", path, symbol)))
        for result in output["files"]:
            section = result["sections"][0]
            text = examples[result["file"]].encode()
            self.assertEqual(section["text"].encode(), text[section["start_byte"]:section["end_byte"]])
            self.assertEqual(section["symbols"], [query[result["file"]]])

    @unittest.skipIf(WINDOWS, POSIX_PARSER_REASON)
    def test_roslyn_namespace_attributes_and_nested_declarations(self):
        path = self.project / "Ledger.cs"
        path.write_text(
            "namespace Accounts;\n[System.Obsolete(\"🎯\")]\n"
            "public class Ledger<T> {\n"
            " public Ledger(T item) {}\n"
            " public T Value { get; set; }\n"
            " private int left, right;\n"
            " public void Write(int item) {}\n"
            " public void Write(\n  string item) {}\n"
            " public interface Nested { string Read(); }\n"
            "}\n", encoding="utf-8"
        )
        result = self.inspect("--outline", "Ledger.cs", "--select", "Ledger.cs", "Accounts.Ledger")["files"][0]
        kinds = {item["name"]: item["kind"] for item in self.entries(result)}
        self.assertEqual(kinds["Accounts"], "namespace")
        self.assertEqual(kinds["Accounts.Ledger.Nested.Read"], "method")
        self.assertEqual(kinds["Accounts.Ledger.constructor"], "constructor")
        self.assertEqual(kinds["Accounts.Ledger.Value"], "property")
        self.assertEqual(kinds["Accounts.Ledger.right"], "field")
        self.assertEqual(sum(item["name"] == "Accounts.Ledger.Write" for item in self.entries(result)), 2)
        self.assertTrue(result["sections"][0]["text"].startswith('[System.Obsolete("🎯")]'))

    @unittest.skipIf(WINDOWS, POSIX_PARSER_REASON)
    def test_kotlin_psi_package_nested_types_overloads_and_unicode(self):
        path = self.project / "Ledger.kt"
        path.write_text(
            "package billing\n"
            "class Ledger<T>(val owner: T) {\n"
            " @Deprecated(\"🎯 class Fake\")\n"
            " fun read(key: String): T = owner\n"
            " fun read(\n  key: Int\n ): T = owner\n"
            " constructor(owner: T, ignored: Boolean) : this(owner)\n"
            " interface Cursor { fun next(): Int }\n"
            "}\n"
            "typealias Money = Int\n", encoding="utf-8"
        )
        result = self.inspect("--outline", "Ledger.kt", "--select", "Ledger.kt", "billing.Ledger.read@3")["files"][0]
        entries = self.entries(result)
        self.assertTrue({"billing", "billing.Ledger.owner", "billing.Ledger.Cursor.next", "billing.Money"}
                        <= {entry["name"] for entry in entries})
        self.assertEqual(sum(item["name"] == "billing.Ledger.constructor" for item in entries), 2)
        self.assertTrue(result["sections"][0]["text"].startswith('@Deprecated("🎯 class Fake")'))

    @unittest.skipIf(WINDOWS, POSIX_PARSER_REASON)
    def test_malformed_and_unsupported_constructs_require_explicit_fallback(self):
        for path, broken in (("bad.ts", "export function bad("), ("Bad.cs", "class Bad { void M("),
                             ("Bad.kt", "class Bad { fun m(")):
            with self.subTest(path=path):
                (self.project / path).write_text(broken)
                self.assertIn("Syntax error", self.inspect("--outline", path, code=2))
                self.assertEqual(self.inspect("--lines", path, "1:1")["files"][0]["sections"][0]["text"], broken)
        (self.project / "dynamic.ts").write_text("class Foo { [1+1]() {} }\n")
        result = self.inspect("--outline", "dynamic.ts")["files"][0]
        self.assertEqual(result["unindexed_declarations"], 1)
        self.assertIn("not indexed", self.inspect("--select", "dynamic.ts", "Foo.2", code=2))
        (self.project / "test.kts").write_text("println(1)\n")
        self.assertIn("No syntax outline", self.inspect("--outline", "test.kts", code=2))

    def test_parser_missing_has_no_regex_fallback(self):
        from core.context import navigate, syntax

        (self.project / "normal.ts").write_text("function real() {} // class Missing {}\n")
        with patch.object(syntax, "executable", side_effect=ValueError("not installed")):
            with self.assertRaisesRegex(ValueError, "explicit --lines"):
                with navigate.context_sources(self.proj_key, outlines=["normal.ts"]):
                    self.fail("Unexpected inferred outline")
            with navigate.context_sources(self.proj_key, line_ranges=[("normal.ts", "1:1")]) as selected:
                self.assertEqual(selected["files"][0]["navigation"], "explicit_lines")

    def test_protected_relative_paths_and_link_aliases_are_rejected(self):
        (self.project / "safe.py").write_text("def harmless(): pass\n")
        (self.project / "credentials.py").write_text("secret = 'fixture'\n")
        (self.project / "node_modules").mkdir()
        (self.project / "node_modules" / "sample.js").write_text("function hidden() {}\n")
        (self.project / "nested.py").symlink_to(self.project / "safe.py")
        for path in ("../outside.py", ".git/config", "node_modules/sample.js", "credentials.py", "nested.py"):
            with self.subTest(path=path):
                self.inspect("--lines", path, "1:1", code=2)

    def test_source_change_mid_preparation_and_nonretention(self):
        from core.context import navigate

        source = self.project / "source.py"
        source.write_text("def keep(): return 1\n")
        first = self.inspect("--select", "source.py", "keep")["files"][0]
        again = self.inspect("--select", "source.py", "keep")["files"][0]
        self.assertEqual(first, again)
        with self.assertRaisesRegex(ValueError, "Source changed"):
            with navigate.context_sources(self.proj_key, selections=[("source.py", "keep")]):
                source.write_text("def keep(): return 2\n")
        next_result = self.inspect("--select", "source.py", "keep")["files"][0]
        self.assertNotEqual(first["sha256"], next_result["sha256"])
        self.assertIn("return 2", next_result["sections"][0]["text"])

    @unittest.skipIf(WINDOWS, POSIX_PARSER_REASON)
    def test_optional_parser_ignores_checkout_temporary_directory(self):
        from core.context import syntax

        with patch("tempfile.tempdir", str(self.project)):
            self.assertTrue(syntax.parse("typescript", [
                {"file": "safe.ts", "text": "function select() {}"},
            ], self.project)[0]["entries"])
        self.assertEqual({path.name for path in self.project.iterdir()}, {".git"})

    @unittest.skipIf(WINDOWS, POSIX_PARSER_REASON)
    def test_csharp_conditional_source_requires_explicit_fallback(self):
        (self.project / "Switch.cs").write_text(
            "#if PROD\nclass Ledger { int Limit => 100; }\n#else\nclass Ledger { int Limit => 1; }\n#endif\n"
        )
        self.assertIn("conditional preprocessor branches", self.inspect("--outline", "Switch.cs", code=2))
        text = self.inspect("--lines", "Switch.cs", "1:5")["files"][0]["sections"][0]["text"]
        self.assertIn("Limit => 100", text)
        self.assertIn("Limit => 1", text)

    @unittest.skipIf(WINDOWS, POSIX_PARSER_REASON)
    def test_amplifying_qualification_exceeds_parser_bound(self):
        (self.project / "big.ts").write_text("namespace " + ("Abc" * 250) + " { export interface Thing {} }\n")
        error = self.inspect("--outline", "big.ts", code=2)
        self.assertIn("outline limits", error)
        self.assertEqual(self.inspect("--lines", "big.ts", "1:1")["files"][0]["navigation"], "explicit_lines")


class LifecycleContextTests(unittest.TestCase):
    def setUp(self):
        import test_knowledge_lifecycle

        knowledge = test_knowledge_lifecycle.KnowledgeTests()
        knowledge.setUp()
        self.addCleanup(knowledge.doCleanups)
        self.knowledge = knowledge
        self.project = knowledge.task.project
        for directory in ("api", "worker"):
            (self.project / directory).mkdir()
            (self.project / directory / "AGENTS.md").write_text(f"Apply {directory} authorization.\n")
        (self.project / "api" / "boundary.py").write_text("def boundary():\n    return 'café'\n")
        (self.project / "worker" / "verify.py").write_text("def verify():\n    return True\n")
        (self.project / "AGENTS.md").write_text("Root instructions " + ("rule " * 390) + "\n")
        (self.project / "changed.py").write_text("version = 1\n")

        for record_id, source, tag in (("current", "api/boundary.py", "auth"),
                                       ("stale", "changed.py", "auth"),
                                       ("unrelated", "worker/verify.py", "ui")):
            candidate = knowledge.memory("candidate", record_id, "--category", "invariant", "--scope", ".",
                                         "--statement", "durable " + record_id, "--tag", tag, "--source", source)
            knowledge.approve(candidate)
        (self.project / "changed.py").write_text("version = 2\n")
        knowledge.flow.initialize()
        self.selection = ("--select", "worker/verify.py", "verify", "--select", "api/boundary.py", "boundary")
        self.options = ("--memory-store", knowledge.memory_store, "--tag", "auth", *self.selection)

    def test_composed_context_across_instruction_scopes_and_exact_budget(self):
        from core.context.memory import encode

        task = self.knowledge.task.task
        result = task("context", "--scope", ".", *self.options, "--budget", 8192)
        self.assertEqual(list(result["instructions"]), ["AGENTS.md", "api/AGENTS.md", "worker/AGENTS.md"])
        self.assertEqual([x["id"] for x in result["records"]], ["current"])
        self.assertEqual(result["stale_records"], 1)
        self.assertEqual([x["file"] for x in result["sources"]["files"]], ["api/boundary.py", "worker/verify.py"])
        known = ("--known-instruction", "AGENTS.md=" + result["instruction_digests"]["AGENTS.md"])
        compact = task("context", "--scope", ".", *self.options, *known, "--budget", 8192)
        self.assertEqual(compact["unchanged_instructions"], ["AGENTS.md"])
        exact = len(encode(compact)) + 1
        self.assertLess(exact, len((self.project / "AGENTS.md").read_bytes()))
        self.assertEqual(task("context", "--scope", ".", *self.options, *known, "--budget", exact), compact)
        less = task("context", "--scope", ".", *self.options, *known, "--budget", exact - 1)
        self.assertEqual(less["omitted_records"], 1)
        self.assertEqual(less["sources"], compact["sources"])
        blocked = task("context", "--scope", ".", *self.options, *known, "--budget", 100, code=2)
        self.assertIn("Byte budget", blocked["reason"])
        (self.project / "AGENTS.md").write_text("Changed instruction.\n", encoding="utf-8", newline="\n")
        changed = task("context", "--scope", ".", *self.options, *known, "--budget", 8192)
        self.assertEqual(changed["instructions"]["AGENTS.md"], "Changed instruction.\n")

    def test_existing_driven_start_includes_selected_source_and_known_memory(self):
        result = self.knowledge.flow.drive("--complete", "INSPECT", "--interactive", "start",
                                          *self.options, "--budget", 8192)
        self.assertEqual(result["phase"], "IMPLEMENT")
        self.assertIn("interactive_attempt", result)
        self.assertEqual(result["context"]["records"][0]["id"], "current")
        self.assertEqual(len(result["context"]["sources"]["files"]), 2)
        final = self.knowledge.flow.drive("--complete", "IMPLEMENT", "--verify-local",
                                          *self.knowledge.flow.budgets, code=0)
        self.assertEqual(final["outcome"], "ACCEPTED")

    def test_conflicting_instructions_in_an_additional_source_scope_fail_closed(self):
        (self.project / "worker" / "AGENTS.override.md").write_text("Explicit override.\n")
        options = ("--scope", ".", *self.selection, "--budget", 8192)
        task = self.knowledge.task.task
        denied = task("context", *options, code=2)
        self.assertIn("complete ordered inventory", denied["reason"])
        ordered = ["AGENTS.md", "api/AGENTS.md", "worker/AGENTS.md", "worker/AGENTS.override.md"]
        inventory = tuple(arg for path in ordered for arg in ("--instruction", path))
        context = task("context", *options, *inventory)
        self.assertEqual(context["instruction_order"], ordered)
        self.assertEqual(context["records"], [])
