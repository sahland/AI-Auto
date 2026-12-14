"""Replay equivalent required source on a disposable checkout, with no inference."""

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager, redirect_stdout
from pathlib import Path
from unittest.mock import patch


def fixture(project):
    fixtures = {
        "ledger.ts": ("Ledger", "export class Ledger<T> {\n  constructor(public entry: T) {}\n  read(): T { return this.entry; }\n}",
                      "", "export function compare{i}(input: number, threshold: number): boolean {{\n  return input >= threshold;\n}}\n"),
        "rules.tsx": ("RuleCard", "export function RuleCard<T>(props: {label: string; value: T}) {\n  return <article aria-label={props.label}>{String(props.value)}</article>;\n}",
                      "", "export function OtherRule{i}(props: {{label: string}}) {{\n  return <aside aria-label={props.label}>Review</aside>;\n}}\n"),
        "Ledger.kt": ("billing.Ledger", "class Ledger<T>(private val entry: T) {\n    fun read(): T = entry\n}",
                      "package billing\n\n", "fun compare{i}(input: Int, threshold: Int): Boolean {{\n    return input >= threshold\n}}\n"),
        "Ledger.cs": ("Billing.Ledger", "public class Ledger<T> {\n    private readonly T entry;\n    public Ledger(T item) { entry = item; }\n    public T Read() => entry;\n}",
                      "namespace Billing;\n\n", "public class Policy{i} {{\n    public bool Compare(int input, int threshold) => input >= threshold;\n}}\n"),
        "router.js": ("routeLedger", "export function routeLedger(entry) {\n  return { scope: 'billing', entry };\n}",
                      "", "export function routeOther{i}(entry) {{\n  return {{ scope: 'separate', entry }};\n}}\n"),
        "panel.jsx": ("LedgerPanel", "export function LedgerPanel(props) {\n  return <section aria-label={props.label}>{props.entry}</section>;\n}",
                      "", "export function OtherPanel{i}(props) {{\n  return <aside aria-label={props.label}>Activity</aside>;\n}}\n"),
        "billing/ledger.py": ("authorize", "def authorize(owner, actor):\n    return owner == actor\n",
                      "", "def compare{i}(input, threshold):\n    return input >= threshold\n"),
        "contract.md": ("Verification", "## Verification\n\nAn owner must authorize the ledger operation.\n\n",
                      "# Ledger operation\n\n", "## Appendix {i}\n\nAn adjacent operation has a separate owner.\n"),
    }
    for path, (_, declaration, prelude, extra) in fixtures.items():
        source = project / path
        source.parent.mkdir(parents=True, exist_ok=True)
        suffix = "\n".join(extra.replace("{i}", str(i)).replace("{{", "{").replace("}}", "}") for i in range(12))
        source.write_text(prelude + declaration + ("\n\n" if not declaration.endswith("\n") else "") + suffix)
    return {path: (name, declaration) for path, (name, declaration, _, _) in fixtures.items()}


def run(controller, enhanced):
    sys.path.insert(0, str(controller.resolve(strict=True)))
    from aiauto_check import SetOnce
    from core.context import memory, navigate
    from core.execution import task
    from core.quality.artifacts import identity

    with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
        root = Path(temporary).resolve()
        project = root / "project"
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        names = fixture(project)
        (project / "AGENTS.md").write_text("Inspect the exact billing contract before changing code.\n")
        (project / "billing" / "AGENTS.md").write_text("Billing changes require owner authorization.\n")
        for argv in (("add", "."), ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                                    "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture")):
            subprocess.run(["git", "-C", str(project), *argv], check=True)

        from adapters.codex import task_execution
        stack.enter_context(patch.object(task_execution, "coordination_root", return_value=root / "coordination"))
        parser = argparse.ArgumentParser()
        commands = parser.add_subparsers(dest="command")
        navigate.add_inspect_command(commands)
        memory.add_memory_command(commands)
        task.add_task_command(commands, SetOnce)
        memory_dir = root / "knowledge"
        store = root / "tasks"
        contract = root / "contract.json"
        contract.write_bytes(memory.encode({
            "schema_version": 1, "project": str(project), "task_id": "benchmark", "scope": "billing",
            "authorization": "verified", "risk": "ordinary", "complexity": "bounded",
            "checks": {"tests": ["/usr/bin/true"]}, "phases": ["INSPECT", "IMPLEMENT", "VERIFY"],
            "independent_review": False,
        }))
        read = navigate.open_source
        source_reads = []
        dependency_reads = []
        invocations = []
        bodies = []

        def observed(read_source, observations):
            @contextmanager
            def wrapped(*args, **kwargs):
                with read_source(*args, **kwargs) as stream:
                    if stream is not None:
                        observations.append((args[1], os.fstat(stream.fileno()).st_size))
                    yield stream
            return wrapped

        stack.enter_context(patch.object(navigate, "open_source", observed(read, source_reads)))
        stack.enter_context(patch.object(memory, "open_source", observed(memory.open_source, dependency_reads)))

        def cli(*args):
            handler = {"inspect": navigate.inspect_command, "memory": memory.memory_command,
                       "task": task.task_command}[args[0]]
            buffer = io.BytesIO()
            invocations.append("controller")
            with redirect_stdout(io.TextIOWrapper(buffer)):
                code = handler(parser.parse_args([args[0], "--project", str(project), *map(str, args[1:])]))
                body = buffer.getvalue()
            if code:
                raise RuntimeError(f"Fixture controller invocation failed: {args[:3]}")
            bodies.append(body)
            return json.loads(body)

        memory_prefix = ["memory", "--store", memory_dir]
        candidate = cli(*memory_prefix, "candidate", "owner", "--category", "invariant",
                        "--statement", "owner authorization must precede ledger operations",
                        "--scope", "billing", "--source", "billing/ledger.py", "--tag", "auth")
        cli(*memory_prefix, "approve", "owner", "--expect", candidate["candidate_sha256"], "--approved-by", "operator")
        task_prefix = ["task", "--store", store, "--id", "benchmark"]
        cli(*task_prefix, "start", "--contract", contract, "--implementer-id", "fixture")

        def full(paths):
            files = []
            invocations.append("native_read_batch")
            for path in paths:
                text = (project / path).read_bytes()
                source_reads.append((path, len(text)))
                files.append({"file": path, "sha256": hashlib.sha256(text).hexdigest(),
                              "sections": [{"text": text.decode()}]})
            bodies.append(memory.encode({"files": files}) + b"\n")
            return files

        def multi(flag, paths):
            args = []
            for path in paths:
                args.extend((flag, path))
                if flag == "--select":
                    args.append(names[path][0])
            return cli("inspect", *args, "--budget", 25000)["files"]

        def required(files, paths, *, exact=True):
            actual = {file["file"]: "".join(section["text"] for section in file["sections"]) for file in files}
            for path in paths:
                fragment = names[path][1]
                if exact:
                    assert actual[path] == fragment, (path, actual[path], fragment)
                else:
                    assert fragment in actual[path]
            return sum(len(text.encode()) for text in actual.values())

        def replay(label, operations):
            invocations.clear()
            bodies.clear()
            source_reads.clear()
            dependency_reads.clear()
            started = time.monotonic_ns()
            selected, duplicate = operations()
            elapsed = (time.monotonic_ns() - started) / 1e6
            return {"case": label, "navigation_operations": len(invocations),
                    "controller_invocations": invocations.count("controller"),
                    "source_reads": len(source_reads), "source_bytes_read": sum(size for _, size in source_reads),
                    "source_bytes_returned": selected, "serialized_bytes": sum(map(len, bodies)),
                    "duplicate_source_bytes_returned": duplicate, "dependency_reads": len(dependency_reads),
                    "elapsed_ms": round(elapsed, 2), "required_context_verified": True}

        external = list(names)[:6]
        legacy = list(names)[6:]

        def known():
            if enhanced:
                return sum(required(multi("--select", [path]), [path]) for path in external), 0
            return sum(required(full([path]), [path], exact=False) for path in external), 0

        def outlined(paths):
            for outline in multi("--outline", paths):
                assert outline["entry_fields"][0] == "name"
                assert names[outline["file"]][0] in {row[0] for row in outline["entries"]}
            return required(multi("--select", paths), paths), 0

        def discover():
            return outlined(external) if enhanced else (required(full(external), external, exact=False), 0)

        def legacy_discover():
            if enhanced:
                return outlined(legacy)
            total = 0
            for path in legacy:
                name, _ = names[path]
                outline = cli("inspect", "--file", path)
                assert name in {entry["name"] for entry in outline["entries"]}
                total += required([cli("inspect", "--file", path, "--symbol", name)], [path])
            return total, 0

        def related():
            paths = external[:4]
            return required(multi("--select", paths) if enhanced else full(paths),
                            paths, exact=enhanced), 0

        def assembled():
            path = "billing/ledger.py"
            opts = ["--select", path, names[path][0]] if enhanced else []
            context = cli(*task_prefix, "context", "--scope", "billing", "--memory-store", memory_dir,
                          "--tag", "auth", "--budget", 4096, *opts)
            assert set(context["instructions"]) == {"AGENTS.md", "billing/AGENTS.md"}
            assert [record["id"] for record in context["records"]] == ["owner"]
            files = (context["sources"]["files"] if enhanced else
                     [cli("inspect", "--file", path, "--symbol", names[path][0])])
            return required(files, [path]), 0

        def overlaps():
            path = "billing/ledger.py"
            original = names[path][1]
            if enhanced:
                files = cli("inspect", "--select", path, "authorize", "--lines", path, "1:2")["files"]
                return required(files, [path]), 0
            # Released inspect already suppresses duplicate queries in the same file.
            files = [cli("inspect", "--file", path, "--symbol", "authorize", "--symbol", "authorize")]
            return required(files, [path]), len(original.encode()) - files[0]["returned_bytes"]

        return [replay(label, operation) for label, operation in (
            ("known_jvm_dotnet_web", known), ("discover_jvm_dotnet_web", discover),
            ("discover_python_markdown", legacy_discover), ("related_files", related),
            ("instructions_knowledge_and_source", assembled), ("overlapping_requests", overlaps),
        )]


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--controller", type=Path, required=True)
    cli.add_argument("--enhanced", action="store_true")
    args = cli.parse_args()
    print(json.dumps(run(args.controller, args.enhanced), indent=2))
