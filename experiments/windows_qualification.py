"""Run the mandatory native Windows qualification in disposable fixtures."""

import argparse
import base64
import hashlib
import shutil
from collections import Counter
import io
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from adapters.antigravity.deployment import install_work as install_antigravity_work
from adapters.antigravity.runtime import inspect_runtime as inspect_antigravity_runtime
from adapters.codex.deployment import install_work as install_codex_work, publish_new
from core.platform_support import host_command, replace_file
from core.context.memory import encode
from adapters.codex.runtime import inspect_runtime as inspect_codex_runtime
from core.context.memory import store_directory
from core.quality.artifacts import artifact, directory
from core.quality.collector import Cancellation, CheckCancelled, collect
from core.quality.fingerprint import checkout_identity, project_root, workspace_fingerprint
from experiments.task_lifecycle_smoke import cli, smoke

POWERSHELL = None
RUNTIME = "codex"
REQUIRED_GROUPS = ("artifact_paths", "installation", "locking", "process_tree", "cancellation",
                "interactive_acceptance", "legacy_bound_receipts")


def active_install_work(project, *, replace=False):
    if RUNTIME == "antigravity":
        return install_antigravity_work(project, replace=replace)
    return install_codex_work(project, replace=replace)


def group_identity(test):
    return test.id().rsplit(".", 1)[-1].removeprefix("test_")


class QualificationResult(unittest.TextTestResult):
    def __init__(self, *args):
        super().__init__(*args)
        self.started_groups = Counter()
        self.passing_groups = Counter()

    def startTest(self, test):
        super().startTest(test)
        self.started_groups[group_identity(test)] += 1

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passing_groups[group_identity(test)] += 1

    @property
    def qualification_passed(self):
        expected = Counter(REQUIRED_GROUPS)
        return (self.wasSuccessful() and not self.skipped and self.testsRun == len(expected)
                and self.started_groups == expected and self.passing_groups == expected)


def qualify_groups(suite, stream, *, failfast=False):
    expected = Counter(REQUIRED_GROUPS)
    if Counter(group_identity(test) for test in suite) != expected:
        raise ValueError("Qualification manifest must contain exactly the seven mandatory groups")
    return unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=QualificationResult,
                                   failfast=failfast).run(suite)


class WindowsQualification(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="aiauto-w1-", dir=os.environ["LOCALAPPDATA"])
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        profile = self.base / "profile"
        profile.mkdir()
        isolated = patch.dict(os.environ, {"USERPROFILE": str(profile), "HOME": str(profile), "GIT_CONFIG_NOSYSTEM": "1",
                                           "GIT_CONFIG_GLOBAL": os.devnull, "PYTHONUTF8": "1"})
        isolated.start()
        self.addCleanup(isolated.stop)
        self.project = self.base / "project"
        self.project.mkdir()
        self.source = self.project / "api.txt"
        self.source.write_bytes(b"stable API\n")
        for argv in (("init", "-q"), ("add", "api.txt"),
                     ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                      "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture")):
            subprocess.run(["git", "-C", str(self.project), *argv], check=True, timeout=20)
        self.project = project_root(self.project)
        self.prefix = ("task", "--project", self.project)

    def register_disposable_coordination(self):
        from adapters.codex.task_execution import coordination_root

        key = {"root_identity": list(checkout_identity(self.project))}
        namespace = coordination_root() / hashlib.sha256(encode(key)).hexdigest()
        self.assertFalse(namespace.exists(), "Disposable checkout coordination already exists")
        self.addCleanup(lambda: shutil.rmtree(namespace) if namespace.exists() else None)


    def test_artifact_paths(self):
        workspace = checkout_identity(self.project)
        self.assertEqual(project_root(self.project.with_name(self.project.name.upper())), self.project)
        for path in (self.project / "outside.log", self.base / "file:stream", self.base / "CON"):
            with self.assertRaises((ValueError, OSError)):
                with artifact(path, workspace):
                    pass
        file = self.base / "file"
        file.write_bytes(b"data")
        alias = self.base / "alias"
        os.link(file, alias)
        with artifact(alias) as target, self.assertRaises((ValueError, OSError)):
            with target.open():
                pass
        junction = self.base / "junction"
        subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command",
                        f"New-Item -ItemType Junction -Path '{ps(junction)}' -Target '{ps(self.project)}'"],
                       check=True, capture_output=True, timeout=20)
        with self.assertRaises((ValueError, OSError)):
            with artifact(junction / "file"):
                pass

    def test_installation(self):
        self.assertEqual(active_install_work(self.project)["status"], "INSTALLED")
        self.assertEqual(active_install_work(self.project)["status"], "ALREADY_INSTALLED")
        skill = self.project / ".agents" / "skills" / "aiauto-work"
        (skill / "controller-root").unlink()
        self.assertEqual(active_install_work(self.project)["status"], "INSTALLED")
        (skill / "SKILL.md").write_text("custom")
        with self.assertRaises(ValueError):
            active_install_work(self.project)
        self.assertEqual(active_install_work(self.project, replace=True)["status"], "REPLACED")
        (skill / "temporary").write_text("candidate")
        with directory(skill, None) as handle, self.assertRaises(FileExistsError):
            publish_new(handle, "temporary", "skill.md")
        self.assertEqual((skill / "temporary").read_text(), "candidate")
        for destination in ("x", "O’Neil-😀"):
            candidate = skill / "temporary"
            with directory(skill, None) as handle:
                publish_new(handle, candidate.name, destination)
                candidate.write_text("replacement")
                with self.assertRaises(FileExistsError):
                    publish_new(handle, candidate.name, destination)
                self.assertEqual((skill / destination).read_text(), "candidate")
                replace_file(handle, candidate.name, destination)
            self.assertEqual((skill / destination).read_text(), "replacement")
            candidate.write_text("candidate")


    def test_locking(self):
        root = str(self.project)
        binding = {"project": root, "root_identity": list(checkout_identity(self.project))}
        store = self.base / "separate"
        child = (
            "from pathlib import Path; import json,sys;"
            "from core.context.memory import store_directory;"
            "guard=store_directory(Path(sys.argv[1]),json.loads(sys.argv[2]),"
            "create=False,nonblocking=True); guard.__enter__()"
        )
        argv = [sys.executable, "-B", "-c", child, str(store), json.dumps(binding)]
        with store_directory(store, binding, create=True):
            result = subprocess.run(argv, capture_output=True, timeout=15)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"already locked", result.stderr)
        subprocess.run(argv, check=True, timeout=15)

    def test_process_tree(self):
        marker = self.base / "escaped"
        child = "import sys,time;from pathlib import Path;time.sleep(2);Path(sys.argv[1]).touch()"
        leader = "import subprocess,sys,time;subprocess.Popen(sys.argv[1:]);time.sleep(30)"
        argv = (sys.executable, "-c", leader, sys.executable, "-c", child, str(marker))
        result = collect(self.project, "timeout", argv, self.base / "timeout.log", timeout=1)
        self.assertIsNone(result.evidence)
        self.assertIn("timed out", result.reason)
        time.sleep(2)
        self.assertFalse(marker.exists())
        leader = "import subprocess,sys;subprocess.Popen(sys.argv[1:])"
        argv = (sys.executable, "-c", leader, sys.executable, "-c", child, str(marker))
        result = collect(self.project, "descendant", argv, self.base / "descendant.log")
        self.assertIsNone(result.evidence)
        self.assertIn("descendants", result.reason)
        time.sleep(2)
        self.assertFalse(marker.exists())

    def test_cancellation(self):
        from threading import Timer

        cancellation = Cancellation()
        argv = (sys.executable, "-c", "import time;time.sleep(30)")
        receipt = self.base / "cancelled.json"
        timer = Timer(0.5, cancellation.request, (2,))
        timer.start()
        try:
            with self.assertRaises(CheckCancelled):
                collect(self.project, "cancel", argv, self.base / "cancel.log",
                        receipt_path=receipt, cancellation=cancellation)
        finally:
            timer.cancel()
            timer.join()
        self.assertFalse(receipt.exists())

    def test_interactive_acceptance(self):
        args = ["space value", "\"'", "é", "line\nbreak", "$()&;|`", "slash\\"]
        program = ("import sys; assert sys.argv[1:] == " + ascii(args) +
                   "; print('intentional stdout'); print('intentional stderr',file=sys.stderr)")
        argv = [sys.executable, "-c", program, *args]
        contract = self.base / "approved ' Ω contract.json"
        contract.write_text(json.dumps({
            "schema_version": 1, "project": str(self.project), "task_id": "daily",
            "scope": "Disposable test fixture", "authorization": "verified",
            "risk": "ordinary", "complexity": "bounded", "checks": {"argv": argv},
            "phases": ["INSPECT", "IMPLEMENT", "VERIFY"], "independent_review": False,
        }))
        self.register_disposable_coordination()
        first_store = self.base / "first-task-store"
        second_store = self.base / "second-task-store"
        competing_contract = self.base / "competing.json"
        competing_contract.write_text(json.dumps(json.loads(contract.read_text()) | {"task_id": "competing"}))
        first = (*self.prefix, "--store", first_store, "--id", "daily")
        second = (*self.prefix, "--store", second_store, "--id", "competing")

        def task(*args, code=0):
            return json.loads(cli("aiauto", *first, *args, code=code).stdout)

        task("start", "--contract", contract, "--implementer-id", "fixture")
        cli("aiauto", *second, "start", "--contract", competing_contract, "--implementer-id", "fixture")
        inventory = ("upgrade", "--confirm-inventory", "--include-store", first_store,
                     "--include-store", second_store)
        cli("aiauto", *self.prefix, *inventory)
        task("advance", "--complete", "INSPECT", code=2)
        cli("aiauto", *second, "advance", "--complete", "INSPECT", code=2)
        memory = ("memory", "--project", self.project)
        candidate = json.loads(cli("aiauto", *memory, "candidate", "api", "--scope", ".",
                                   "--source", "api.txt", "--category", "invariant",
                                   "--statement", "Stable API").stdout)
        cli("aiauto", *memory, "approve", "api", "--approved-by", "fixture",
            "--expect", candidate["candidate_sha256"])
        context = task("context", "--record", "--scope", ".", "--term", "API", "--budget", 1024)
        self.assertEqual(len(context["records"]), 1)
        task("advance", "--interactive", "start", code=2)
        self.check_cross_process_owner(task, second)
        blocked = cli("aiauto", *self.prefix, *inventory, code=2)
        self.assertIn("requires explicit reconciliation", json.loads(blocked.stdout)["reason"])
        attempt = task("status")["interactive_attempts"][-1]["id"]
        task("advance", "--reconcile", attempt, code=2)
        self.assertIn("INTERRUPTED", [a["status"] for a in task("status")["interactive_attempts"]])
        cli("aiauto", *self.prefix, *inventory)
        eligible = json.loads(cli("aiauto", *second, "advance", "--interactive", "start", code=2).stdout)
        self.assertIn("interactive_attempt", eligible)
        cli("aiauto", *second, "advance", "--reconcile", eligible["interactive_attempt"], code=2)
        task("advance", "--interactive", "start", code=2)
        task("advance", "--complete", "IMPLEMENT", code=2)
        check = task("advance", "--register-check", "argv", code=2)["verification"]
        self.check_powershell_handoff(check)
        log = Path(check["log"]).read_bytes()
        self.assertIn(b"intentional stdout", log)
        self.assertIn(b"intentional stderr", log)
        self.assertEqual(task("advance")["next_action"], "done")
        old = workspace_fingerprint(self.project)
        self.source.write_bytes(b"changed\n")
        self.assertNotEqual(workspace_fingerprint(self.project), old)
        self.assertEqual(task("status")["checks"]["argv"], "stale_state")
        self.assertEqual(json.loads(cli("aiauto", *memory, "validate", code=1).stdout), {"api": "stale"})

    def check_cross_process_owner(self, task, second):
        marker = self.base / "unexpected-native-launch"
        native_home = self.base / "native"
        (native_home / ".codex").mkdir(parents=True)
        other_profile = self.base / "different-profile"
        other_profile.mkdir()
        tripwire = (
            "from pathlib import Path; import sys; import aiauto;"
            "from adapters.codex import execution;"
            "marker = Path(sys.argv.pop(1));"
            "execution.execute = lambda *a, **k: (marker.touch(), sys.exit(99));"
            "sys.exit(aiauto.main())"
        )
        for profile in (os.environ["USERPROFILE"], str(other_profile)):
            with patch.dict(os.environ, {"USERPROFILE": profile, "HOME": profile}):
                denied = json.loads(cli("aiauto", *second, "advance", "--interactive", "start",
                                        code=2).stdout)
                self.assertIn("another task store", denied["reason"])
                result = subprocess.run([sys.executable, "-B", "-c", tripwire, str(marker),
                                         *map(str, second), "advance", "--allow-inference",
                                         "--native-home", str(native_home)],
                                        capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("another task store", json.loads(result.stdout)["reason"])
                self.assertFalse(marker.exists())
                state = json.loads(cli("aiauto", *second, "status").stdout)
                self.assertFalse(state.get("interactive_attempts"))
                self.assertNotIn("execution", state)
                self.assertEqual(task("status")["interactive_attempts"][-1]["status"], "STARTED")

    def check_powershell_handoff(self, check):
        def run(command):
            return subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command",
                                   command + "; exit $LASTEXITCODE"],
                                  capture_output=True, cwd=self.base, timeout=60)

        handoff = check["command"]
        prefix, payload, _ = handoff.rsplit("'", 2)
        invalid = [payload + "!", *(base64.b64encode(raw).decode("ascii")
                                   for raw in (b"\xff", b"{", b'{"args":[]}', b"[false]"))]
        for bad in invalid:
            malformed = run(prefix + "'" + bad + "'")
            self.assertEqual(malformed.returncode, 2, malformed.stderr)
            self.assertIn(b"Invalid Windows verification handoff", malformed.stderr)
            self.assertFalse(Path(check["receipt"]).exists())
            self.assertFalse(Path(check["log"]).exists())
        # Preserve Python home when testing a disposable interpreter path.
        quoted = self.base / "O’Neil ' ‘quote’ “double” python.exe"
        shutil.copyfile(sys.executable, quoted)
        bridge = self.base / "bridge ' ‘quoted’ “double”.py"
        source = Path(__file__).resolve().parents[1] / "aiauto_local.py"
        bridge.write_text("import runpy; runpy.run_path(" + ascii(str(source)) + ", run_name='__main__')",
                          encoding="utf-8")
        from core.platform_support import decode_windows_handoff

        command = host_command([str(quoted), str(bridge), *decode_windows_handoff(payload)], windows=True)
        with patch.dict(os.environ, {"PYTHONHOME": sys.base_prefix,
                                     "PYTHONPATH": str(source.parent),
                                     "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]}):
            result = run(command)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_legacy_bound_receipts(self):
        fixture = self.base / "legacy"
        fixture.mkdir()
        smoke(fixture)


def ps(path):
    return str(path).replace("'", "''")


def main():
    global POWERSHELL, RUNTIME
    parser = argparse.ArgumentParser()
    parser.add_argument("--powershell-executable", required=True, type=Path)
    parser.add_argument("--runtime", choices=("codex", "antigravity"), default="codex")
    args = parser.parse_args()
    RUNTIME = args.runtime
    report = {"schema_version": 1, "runtime": RUNTIME, "status": "FAILED",
              "platform_qualification": "FAILED", "inference_performed": False}
    try:
        if sys.platform != "win32" or platform.machine().lower() not in {"amd64", "x86_64"}:
            raise RuntimeError("Native Windows x64 is required")
        if sys.version_info < (3, 11) or sys.maxsize < 2**32:
            raise RuntimeError("64-bit Python 3.11+ is required")
        POWERSHELL = str(args.powershell_executable.resolve(strict=True))
        subprocess.run(["git", "--version"], check=True, capture_output=True, timeout=15)
        if RUNTIME == "antigravity":
            report["antigravity"] = inspect_antigravity_runtime()
        else:
            report["codex"] = inspect_codex_runtime()
        with directory(Path.cwd(), None), directory(Path(os.environ["LOCALAPPDATA"]), None):
            pass
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(WindowsQualification)
        buffer = io.StringIO()
        result = qualify_groups(suite, buffer)
        sys.stderr.write(buffer.getvalue())
        report.update(tests=result.testsRun, expected_tests=len(REQUIRED_GROUPS),
                      failures=len(result.failures), errors=len(result.errors), skipped=len(result.skipped))
        if result.qualification_passed:
            report["status"] = "PASSED"
            report["platform_qualification"] = "PASSED"
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        report["prerequisite_error"] = type(error).__name__
    print(json.dumps(report))
    return 0 if report["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
