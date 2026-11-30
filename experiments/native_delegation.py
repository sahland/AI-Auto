"""EXP-024: native multi-agent delegation probe."""

import argparse
import collections
import hashlib
import json
import os
import secrets
import signal
import subprocess
import sys
import tempfile
import time
import tomllib

from pathlib import Path

from adapters.codex.runtime import resolve_binary
from adapters.codex.execution import isolated_environment


ROOT = Path(__file__).resolve().parents[1]
STATE = Path.home() / ".local/state/ai-auto"
HOME = STATE / "benchmark-home"
CODEX_HOME = HOME / ".codex"


def snapshot(root):
    return {
        str(p.relative_to(root)):
            hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def rollouts():
    return set(
        (CODEX_HOME / "sessions").rglob("rollout-*.jsonl")
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-inference", action="store_true")
    args = parser.parse_args()

    if not args.allow_inference:
        raise SystemExit("Explicit inference consent required")

    config = CODEX_HOME / "config.toml"

    expected_config = (
        'cli_auth_credentials_store = "file"\n'
        'forced_login_method = "chatgpt"\n'
    )

    if config.is_symlink() or config.read_text() != expected_config:
        raise SystemExit("BLOCKED: unexpected configuration")

    binary = resolve_binary()

    role_source = (
        ROOT / "adapters/codex/agents/aiauto-explorer.toml"
    )

    role = tomllib.loads(role_source.read_text())
    role_name = role["name"]

    run = Path(tempfile.mkdtemp(
        prefix="native-delegation-", dir=STATE
    ))

    project = run / "workspace"
    scratch = run / "tmp"
    agents = project / ".codex/agents"

    agents.mkdir(parents=True)
    scratch.mkdir()

    (agents / role_source.name).write_bytes(
        role_source.read_bytes()
    )

    receipt = secrets.token_hex(16)

    (project / "contract.txt").write_text(
        "service: ledger\n"
        "operation: read_history\n"
        "invariant: owner_isolation\n"
        f"receipt: {receipt}\n"
    )

    subprocess.run(
        ["git", "init", "-q", str(project)],
        check=True,
        timeout=30,
    )

    before = snapshot(project)
    previous = rollouts()

    active_config = "\n".join([
        expected_config,
        'default_permissions = "delegation-probe"',
        'web_search = "disabled"',
        "",
        "[features]",
        "multi_agent_v2 = true",
        "",
        "[agents]",
        "enabled = true",
        "max_threads = 1",
        "",
        "[permissions.delegation-probe.filesystem]",
        '":minimal" = "read"',
        f'{json.dumps(str(project))} = "read"',
        f'{json.dumps(str(scratch))} = "write"',
        f'{json.dumps(str(CODEX_HOME))} = "deny"',
        "",
        "[permissions.delegation-probe.network]",
        "enabled = false",
        "",
        f"[projects.{json.dumps(str(project))}]",
        'trust_level = "trusted"',
        "",
    ])

    tomllib.loads(active_config)

    env = isolated_environment(HOME)
    env["TMPDIR"] = str(scratch)
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"

    prompt = f"""Native delegation experiment.

You are the primary agent.
Explicitly authorized: spawn exactly one child agent.

Use the native spawn_agent tool with:
- task_name: contract_reader
- agent_type: {role_name}
- fork_turns: none
- model: gpt-6.1-terra
- reasoning_effort: low

Assign only this child task:
Read contract.txt.
Return its service, operation, invariant, receipt
and source reference in a compact result.
Do not modify files or spawn other agents.

Wait for the child's completed result.
Do not read contract.txt yourself.
Return the child's receipt verbatim in your final answer.

Do not simulate delegation.
Do not substitute another model or role.
Do not retry failed spawns.
If the requested operation is unsupported, report BLOCKED.
"""

    events = run / "events.jsonl"
    diagnostics = run / "stderr.log"
    final = run / "final-message.txt"

    command = [
        str(binary),
        "--no-daemon",
        "--ask-for-approval", "never",
        "exec",
        "--strict-config",
        "--cd", str(project),
        "--model", "gpt-6.2-sol",
        "-c", 'model_reasoning_effort="low"',
        "--json",
        "--color", "never",
        "--output-last-message", str(final),
        "-",
    ]

    print("=== EXP-024 NATIVE DELEGATION ===", flush=True)
    print("Artifacts:", run, flush=True)
    print("Requested parent: Sol Low", flush=True)
    print("Requested child: Terra Low", flush=True)
    print("Role:", role_name, flush=True)

    started = time.monotonic()

    try:
        config.write_text(active_config)

        with events.open("xb") as stdout:
            with diagnostics.open("xb") as stderr:
                process = subprocess.Popen(
                    command,
                    cwd=project,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=stdout,
                    stderr=stderr,
                    start_new_session=True,
                )

                try:
                    process.communicate(
                        prompt.encode(), timeout=180
                    )
                except BaseException:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

                    process.wait()
                    raise

    finally:
        config.write_text(expected_config)
        print("Benchmark configuration restored")

    elapsed = round(time.monotonic() - started, 3)

    event_types = collections.Counter()
    item_types = collections.Counter()

    for line in events.read_text().splitlines():
        event = json.loads(line)

        event_types[event.get("type", "unknown")] += 1

        if isinstance(event.get("item"), dict):
            item_types[
                event["item"].get("type", "unknown")
            ] += 1

    new_rollouts = sorted(rollouts() - previous)

    final_text = (
        final.read_text(errors="replace")
        if final.exists() else ""
    )

    print("\n=== EXECUTION RESULT ===")
    print("Exit code:", process.returncode)
    print("Seconds:", elapsed)
    print("Event types:", dict(event_types))
    print("Item types:", dict(item_types))
    print("Receipt matches:", receipt in final_text)
    print("Workspace unchanged:", before == snapshot(project))
    print("New rollout files:", len(new_rollouts))

    for index, path in enumerate(new_rollouts, 1):
        print(f"\n=== ROLLOUT {index} ===")

        payload_types = collections.Counter()
        models = set()
        spawns = []

        for line in path.read_text().splitlines():
            entry = json.loads(line)
            payload = entry.get("payload")

            if not isinstance(payload, dict):
                continue

            payload_types[
                payload.get("type", "unknown")
            ] += 1

            if entry.get("type") == "turn_context":
                model = payload.get("model")

                if isinstance(model, str):
                    models.add(model)

            name = payload.get("name", "")

            if (
                isinstance(name, str)
                and name.endswith("spawn_agent")
            ):
                arguments = payload.get("arguments", {})

                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except json.JSONDecodeError:
                        arguments = {}

                if isinstance(arguments, dict):
                    spawns.append({
                        key: arguments.get(key)
                        for key in (
                            "task_name",
                            "agent_type",
                            "fork_turns",
                            "model",
                            "reasoning_effort",
                        )
                    })

        print("Recorded models:", sorted(models))
        print("Spawn arguments:", json.dumps(spawns))
        print("Payload types:", dict(payload_types))

        subprocess.run(
            [
                sys.executable, "-m", "aiauto",
                "measure", "--file", str(path),
            ],
            cwd=ROOT,
            timeout=60,
        )

    print("\n=== FINAL RESPONSE ===")
    print(final_text[:2000])

    if process.returncode:
        print("\n=== STDERR ===")
        print(diagnostics.read_text(errors="replace")[-2000:])

    print("\n=== LIMITATIONS ===")
    print("No automatic retries.")
    print("No aggregate usage claim before reconciliation.")
    print("Requested settings require runtime evidence.")
    print("Child permission inheritance not independently tested.")
    print("Artifacts:", run)


if __name__ == "__main__":
    main()
