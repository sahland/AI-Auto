import json
import unittest
from unittest.mock import patch

import test_workflow_drive


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        fixture = test_workflow_drive.DriveTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.flow = fixture
        self.task = fixture.fixture
        self.memory_store = self.task.base / "knowledge"
        self.payload = self.task.base / "proposal.json"
        self.proposal = {"id": "boundary", "category": "invariant", "scope": ".",
                         "statement": "Ledger authority stays with the backend.",
                         "sources": ["api.txt"], "tags": ["ledger"]}
        self.payload.write_text(json.dumps(self.proposal))

    def memory(self, *args, code=0):
        import argparse
        import io
        from contextlib import redirect_stdout

        from core.context.memory import add_memory_command, memory_command
        parser = argparse.ArgumentParser()
        add_memory_command(parser.add_subparsers())
        opts = parser.parse_args(list(map(str, ["memory", "--project", self.task.project,
                                                  "--store", self.memory_store, *args])))
        buffer = io.BytesIO()
        with redirect_stdout(io.TextIOWrapper(buffer)):
            result = memory_command(opts)
            output = buffer.getvalue()
        self.assertEqual(result, code, output)
        return json.loads(output) if output else None

    def complete(self, *, code=0, propose=True):
        self.flow.initialize()
        self.flow.start_implementation()
        flags = ("--propose-knowledge", self.payload, "--memory-store", self.memory_store) if propose else ()
        return self.flow.drive("--complete", "IMPLEMENT", "--verify-local", *self.flow.budgets, *flags, code=code)

    def test_candidate_from_accepted_task_is_pending_and_exactly_approved(self):
        final = self.complete()
        self.assertEqual(final["outcome"], "ACCEPTED")
        proposed = final["knowledge"]
        self.assertEqual(proposed["status"], "candidate")
        pending = self.memory("pending")["candidates"][0]
        self.assertEqual(pending["proposal"]["task_id"], "task-1")
        self.assertEqual(pending["candidate_sha256"], proposed["candidate_sha256"])
        self.assertEqual(pending["source_validation"], "current")
        self.assertEqual(self.memory("retrieve", "--scope", ".", "--term", "ledger", "--budget", 1024)["records"], [])
        self.memory("approve", "boundary", "--expect", "0" * 64, "--approved-by", "operator", code=2)
        approved = self.memory("approve", "boundary", "--expect", proposed["candidate_sha256"], "--approved-by", "operator")
        self.assertEqual(approved["status"], "approved")
        context = self.memory("retrieve", "--scope", ".", "--tag", "ledger", "--budget", 1024)
        self.assertEqual([item["id"] for item in context["records"]], ["boundary"])

    def test_optional_proposal_failure_does_not_change_acceptance(self):
        self.payload.write_text('{"duplicate": 1,"duplicate": 2}')
        result = self.complete()
        self.assertEqual(result["outcome"], "ACCEPTED")
        self.assertEqual(result["knowledge"]["status"], "proposal_failed")
        self.assertEqual(self.task.task("status")["last_decision"]["outcome"], "ACCEPTED")

    def retry(self):
        return self.flow.drive("--propose-knowledge", self.payload, "--memory-store", self.memory_store,
                               code=0)["knowledge"]

    def approve(self, record):
        return self.memory("approve", record["id"], "--expect", record["candidate_sha256"],
                           "--approved-by", "operator")

    def test_no_proposal_leaves_memory_absent(self):
        final = self.complete(propose=False)
        self.assertEqual(final["outcome"], "ACCEPTED")
        self.assertNotIn("knowledge", final)
        self.assertFalse(self.memory_store.exists())

    def test_retry_and_normalized_duplicate_across_ids_do_not_replace_candidate(self):
        first = self.complete()["knowledge"]
        initial_revision = self.task.task("status")["revision"]
        self.assertEqual(self.retry()["status"], "duplicate")
        self.payload.write_text(json.dumps(self.proposal | {"id": "copy", "tags": ["LEDGER", "ledger"]}))
        duplicate = self.retry()
        self.assertEqual((duplicate["status"], duplicate["id"]), ("duplicate", first["id"]))
        self.assertEqual(self.task.task("status")["revision"], initial_revision)
        self.assertEqual(len(self.memory("pending")["candidates"]), 1)
        self.payload.write_text(json.dumps(self.proposal | {"statement": "Different fact."}))
        self.assertEqual(self.retry()["status"], "proposal_failed")

    def test_conflict_requires_review_and_supersession_stays_inactive_when_successor_stales(self):
        from core.context import memory
        from core.execution import project_identity
        from core.quality.fingerprint import workspace_snapshot

        alternative_source = self.task.project / "boundary.txt"
        alternative_source.write_text("Durable replacement dependency")
        first = self.approve(self.complete()["knowledge"])
        current = workspace_snapshot(self.task.project)
        namespace = self.memory_store / project_identity.digest(project_identity.binding(current))
        previous_bytes = (namespace / "boundary.json").read_bytes()
        successor = self.proposal | {
            "id": "boundary-v2", "statement": "Ledger authority stays exclusively within the backend.",
            "sources": ["boundary.txt"], "supersedes": {"id": "boundary", "candidate_sha256": "0" * 64},
        }
        self.payload.write_text(json.dumps(successor))
        self.assertEqual(self.retry()["status"], "proposal_failed")
        successor["supersedes"]["candidate_sha256"] = first["candidate_sha256"]
        self.payload.write_text(json.dumps(successor))
        proposal = self.retry()
        self.assertEqual(proposal["possible_conflicts"], ["boundary"])
        self.assertEqual(self.memory("pending")["candidates"][0]["proposal"]["supersedes"],
                         successor["supersedes"])
        def retrieve():
            return self.memory("retrieve", "--scope", ".", "--tag", "ledger", "--budget", 1024)

        self.assertEqual([x["id"] for x in retrieve()["records"]], ["boundary"])
        self.approve(proposal)
        self.assertEqual([x["id"] for x in retrieve()["records"]], ["boundary-v2"])
        self.assertEqual((namespace / "boundary.json").read_bytes(), previous_bytes)
        alternative_source.write_text("changed")
        stale = retrieve()
        self.assertEqual(stale["records"], [])
        self.assertEqual(stale["stale_records"], 1)
        alternative_source.write_text("Durable replacement dependency")
        self.assertEqual(retrieve()["records"], [])
        archive = project_identity.inspect(workspace_snapshot(self.task.project), list(current.root_identity),
                                           (), [self.memory_store], selected="boundary")
        old = next(r for r in archive["memory_stores"][0]["records"] if r["id"] == "boundary")
        self.assertEqual(old["recovery"], "superseded_record")
        self.assertNotIn("candidate_argv", old)
        self.assertEqual(memory.encode(stale), memory.encode(retrieve()))

    def test_rejection_and_candidate_staleness_are_sticky(self):
        first = self.complete()["knowledge"]
        rejected = self.memory("reject", first["id"], "--expect", first["candidate_sha256"])
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(self.retry()["existing_status"], "rejected")
        self.memory("approve", first["id"], "--expect", first["candidate_sha256"],
                    "--approved-by", "operator", code=2)
        self.payload.write_text(json.dumps(self.proposal | {"id": "another", "statement": "Different durable rule."}))
        another = self.retry()
        original = self.task.source.read_bytes()
        self.task.source.write_text("Changed")
        viewed = self.memory("pending", "--id", "another")["candidates"][0]
        self.assertEqual(viewed["status"], "stale")
        self.task.source.write_bytes(original)
        self.memory("approve", "another", "--expect", another["candidate_sha256"],
                    "--approved-by", "operator", code=2)

    def test_competing_memory_lock_and_interrupted_publication_leave_task_accepted(self):
        from core.context import memory
        from core.execution.project_identity import binding
        from core.quality.fingerprint import workspace_snapshot

        current = workspace_snapshot(self.task.project)
        with memory.store_directory(self.memory_store, binding(current), create=True):
            result = self.complete()
        self.assertEqual(result["knowledge"]["status"], "proposal_failed")
        self.assertEqual(result["outcome"], "ACCEPTED")
        save = memory.save_record

        def commit_then_interrupt(store, record, before_commit=lambda: None):
            save(store, record, before_commit)
            if "proposal" in record:
                raise OSError("fixture: response interrupted after commit")

        with patch.object(memory, "save_record", side_effect=commit_then_interrupt):
            self.assertEqual(self.retry()["status"], "proposal_failed")
        self.assertEqual(self.retry()["status"], "duplicate")
        self.assertEqual(len(self.memory("pending")["candidates"]), 1)

    def test_related_and_unrelated_queries_and_exact_utf8_budget(self):
        self.payload.write_text(json.dumps(self.proposal | {"statement": "Café Ledger authority stays with the backend."}))
        self.approve(self.complete()["knowledge"])
        context_args = ("retrieve", "--scope", ".", "--term", "café", "--budget")
        exact = self.memory(*context_args, 4096)
        from core.context.memory import encode

        needed = len(encode(exact)) + 1
        self.assertEqual(self.memory(*context_args, needed), exact)
        smaller = self.memory(*context_args, needed - 1)
        self.assertEqual(smaller["records"], [])
        self.assertEqual(smaller["omitted_records"], 1)
        self.assertEqual(self.memory("retrieve", "--scope", ".", "--tag", "frontend", "--budget", 512)["records"], [])

    def test_partial_task_does_not_publish_candidate(self):
        self.flow.initialize()
        self.flow.start_implementation()
        report = self.flow.drive("--complete", "IMPLEMENT", "--propose-knowledge", self.payload,
                                 "--memory-store", self.memory_store)
        self.assertEqual(report["knowledge"]["status"], "deferred_until_acceptance")
        self.assertFalse(self.memory_store.exists())

    def test_standalone_approval_cannot_duplicate_verified_task_knowledge(self):
        from datetime import datetime, timezone
        from core.context import memory
        from core.execution.project_identity import binding
        from core.quality.fingerprint import workspace_snapshot

        first = self.approve(self.complete()["knowledge"])
        duplicate = self.memory("candidate", "legacy-copy", "--category", self.proposal["category"],
                                "--scope", self.proposal["scope"], "--statement", self.proposal["statement"],
                                "--source", "api.txt", "--tag", "ledger")
        self.memory("approve", duplicate["id"], "--expect", duplicate["candidate_sha256"],
                    "--approved-by", "operator", code=2)
        # Simulate an older controller that already approved the standalone exact duplicate.
        project = binding(workspace_snapshot(self.task.project))
        legacy = duplicate | {
            "status": "approved", "approval": {"approved_by": "legacy",
                "approved_at": datetime.now(timezone.utc).isoformat(),
                "candidate_sha256": duplicate["candidate_sha256"]},
        }
        with memory.store_directory(self.memory_store, project, create=False) as handle:
            memory.save_record(handle, legacy)
        result = self.memory("retrieve", "--scope", ".", "--term", "ledger", "--budget", 1024)
        self.assertEqual([record["id"] for record in result["records"]], [first["id"]])
        self.assertEqual(result["duplicate_records"], 1)
        self.assertEqual(self.memory("validate"), {"boundary": "approved", "legacy-copy": "approved"})

    def test_unavailable_pending_scope_does_not_hide_healthy_candidate(self):
        scope = self.task.project / "docs"
        scope.mkdir()
        candidate = self.memory("candidate", "restricted", "--category", "invariant",
                                "--scope", "docs", "--statement", "Different scope.", "--source", "api.txt")
        self.complete()
        scope.rmdir()
        pending = {item["id"]: item for item in self.memory("pending")["candidates"]}
        self.assertEqual(pending["restricted"]["scope_validation"], "unavailable")
        self.assertEqual(pending["restricted"]["source_validation"], "current")
        self.assertEqual(pending["boundary"]["scope_validation"], "current")
        self.memory("approve", "restricted", "--expect", candidate["candidate_sha256"],
                    "--approved-by", "operator", code=2)
