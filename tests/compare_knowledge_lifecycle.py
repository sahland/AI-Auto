"""Measure four equivalent disposable knowledge workflows against either controller."""

import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch


def measure(root, integrated):
    from adapters.codex import task_execution
    from aiauto_check import SetOnce
    from core.context import memory
    from core.execution import task

    project = root / "project"
    billing = project / "services" / "billing"
    billing.mkdir(parents=True)
    (project / "frontend").mkdir()
    source = billing / "architecture.txt"
    source.write_text("Ledger authorization belongs to the backend.\n")
    for args in (("init", "-q"), ("add", "."), ("-c", "user.name=Fixture", "-c",
                 "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
                 "commit", "-qm", "Fixture")):
        subprocess.run(["git", "-C", str(project), *args], check=True)

    tasks, knowledge = root / "tasks", root / "memory"
    proposal = {"id": "ledger-ownership", "category": "invariant", "scope": "services/billing",
                "tags": ["ledger"], "statement": "Ledger authorization belongs to the backend.",
                "sources": ["services/billing/architecture.txt"]}
    proposal_path = root / "proposal.json"
    proposal_path.write_bytes(memory.encode(proposal))
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers()
    task.add_task_command(commands, SetOnce)
    memory.add_memory_command(commands)
    calls, sizes, publication_ms = [], [], []

    def invoke(*args, expected=0):
        parsed = parser.parse_args([str(arg) for arg in args])
        command = memory.memory_command if args[0] == "memory" else task.task_command
        buffer = io.BytesIO()
        started = time.monotonic_ns()
        with redirect_stdout(io.TextIOWrapper(buffer)):
            status = command(parsed)
            raw = buffer.getvalue()
        elapsed = (time.monotonic_ns() - started) / 1e6
        if status != expected:
            raise AssertionError((status, expected, raw))
        calls.append((args[0], args[args.index("--id") + 2] if args[0] == "task" and "--id" in args else "",
                      elapsed))
        sizes.append(len(raw))
        return json.loads(raw)

    def invoke_task(name, action, *options, expected=0):
        return invoke("task", "--project", project, "--store", tasks, "--id", name, action,
                      *(("--drive",) if action == "advance" and integrated else ()), *options, expected=expected)

    def invoke_memory(action, *options, expected=0):
        return invoke("memory", "--project", project, "--store", knowledge, action, *options, expected=expected)

    def create_candidate(record_id, path):
        if integrated:
            path.write_bytes(memory.encode(proposal | {"id": record_id}))
            result = invoke_task("A", "advance", "--propose-knowledge", path, "--memory-store", knowledge)
            return result["knowledge"]
        record = invoke_memory("candidate", record_id, "--category", proposal["category"],
                               "--scope", proposal["scope"], "--statement", proposal["statement"],
                               "--tag", proposal["tags"][0], "--source", proposal["sources"][0])
        publication_ms.append(calls[-1][2])
        return record

    with ExitStack() as stack:
        stack.enter_context(patch.object(task_execution, "coordination_root", return_value=root / "coordination"))
        stack.enter_context(patch.object(task, "default_store", return_value=tasks))
        stack.enter_context(patch.dict(os.environ, {"CODEX_SESSION_ID": "", "CODEX_THREAD_ID": ""}))
        if integrated:
            publish = memory.propose_task_knowledge

            def timed(*args, **kwargs):
                started = time.monotonic_ns()
                try:
                    return publish(*args, **kwargs)
                finally:
                    publication_ms.append((time.monotonic_ns() - started) / 1e6)

            stack.enter_context(patch.object(memory, "propose_task_knowledge", side_effect=timed))
        invoke("task", "--project", project, "upgrade", "--confirm-inventory")
        calls.clear()
        sizes.clear()
        coverage = {}
        outcomes = {}
        for name in "ABCD":
            if name == "D":
                source.write_text("The approved dependency now differs.\n")
            contract = root / (name + "-contract.json")
            contract.write_bytes(memory.encode({
                "schema_version": 1, "project": str(project), "task_id": name, "scope": "Fixture",
                "authorization": "verified", "risk": "ordinary", "complexity": "bounded",
                "checks": {"tests": ["/usr/bin/true"]}, "phases": ["INSPECT", "IMPLEMENT", "VERIFY"],
                "independent_review": False,
            }))
            invoke_task(name, "start", "--contract", contract, "--implementer-id", "fixture")
            query = () if name == "A" else (
                "--memory-store", knowledge, "--scope", "frontend" if name == "C" else proposal["scope"],
                "--term", "ledger", "--budget", "1024",
            )
            begun = invoke_task(name, "advance", "--complete", "INSPECT", "--interactive", "start",
                                *query, expected=2)
            if query:
                context = begun["context"]
                coverage[name] = {"returned": [item["id"] for item in context["records"]],
                                  "stale_reported": context.get("stale_records"), "omitted": context["omitted_records"],
                                  "serialized_bytes": len(memory.encode(context)) + 1}
            options = ("--check-budget", "tests", "120") if integrated else ()
            if integrated and name == "A":
                options += ("--propose-knowledge", proposal_path, "--memory-store", knowledge)
            result = invoke_task(name, "advance", "--complete", "IMPLEMENT", "--verify-local", *options)
            outcomes[name] = result["outcome"]
            if name == "A":
                candidate = result["knowledge"] if integrated else create_candidate(proposal["id"], proposal_path)
                assert candidate["status"] == "candidate"
                invoke_memory("approve", candidate["id"], "--expect", candidate["candidate_sha256"],
                              "--approved-by", "operator")
                duplicate = create_candidate("equivalent-copy", proposal_path)
                calls.pop()
                sizes.pop()
        lifecycle_calls = len(calls)
        lifecycle_bytes = sum(sizes)
        lifecycle_ms = sum(event[2] for event in calls)
        inventory = invoke_memory("validate", expected=1)
        assert coverage["B"]["returned"] == [proposal["id"]]
        assert coverage["C"]["returned"] == coverage["D"]["returned"] == []
        assert inventory[proposal["id"]] == "stale"
        assert set(outcomes.values()) == {"ACCEPTED"}
        return {"lifecycle_controller_calls": lifecycle_calls, "lifecycle_response_bytes": lifecycle_bytes,
                "lifecycle_controller_ms": lifecycle_ms, "candidate_publication_ms": publication_ms[0],
                "additional_knowledge_operator_actions": 1, "duplicate_probe_controller_calls": 1,
                "duplicate_probe_status": duplicate["status"], "duplicate_records_created": len(inventory) - 1,
                "coverage": coverage, "outcomes": outcomes, "memory_inventory": inventory}


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--controller", type=Path, required=True)
    cli.add_argument("--integrated", action="store_true")
    args = cli.parse_args()
    sys.path.insert(0, str(args.controller.resolve(strict=True)))
    with tempfile.TemporaryDirectory() as path:
        print(json.dumps(measure(Path(path).resolve(), args.integrated), indent=2))
