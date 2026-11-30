"""Independent Flutter verification in a disposable environment."""

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time

from pathlib import Path

from adapters.codex.runtime import resolve_binary


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--implementation", type=Path, required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--test", required=True)
    parser.add_argument("--protect", type=Path, action="append", default=[])
    parser.add_argument("--expect", choices=["pass", "regression"], required=True)
    parser.add_argument("--failure-text", action="append", default=[])

    args = parser.parse_args()

    fixture = args.fixture.resolve(strict=True)
    implementation = args.implementation.resolve(strict=True)

    target = Path(args.target)
    test = Path(args.test)

    for path in (target, test):
        if path.is_absolute() or ".." in path.parts:
            raise SystemExit("BLOCKED: invalid relative path")

    state = Path.home() / ".local/state/ai-auto"

    flutter_path = shutil.which("flutter")

    if not flutter_path:
        raise SystemExit("BLOCKED: Flutter unavailable")

    sdk = Path(flutter_path).resolve().parent.parent

    cache = Path(os.environ.get(
        "PUB_CACHE", str(Path.home() / ".pub-cache")
    )).expanduser().resolve(strict=True)

    developer = Path(subprocess.check_output(
        ["/usr/bin/xcode-select", "-p"], text=True
    ).strip()).resolve(strict=True)

    git = Path(subprocess.check_output(
        ["/usr/bin/xcrun", "--find", "git"], text=True
    ).strip()).resolve(strict=True)

    binary = resolve_binary()

    logs = Path(tempfile.mkdtemp(
        prefix="verification-logs-", dir=state
    ))

    expected_test = sha(fixture / test)
    expected_lock = sha(fixture / "pubspec.lock")
    expected_target = sha(implementation)

    started = time.monotonic()

    with tempfile.TemporaryDirectory(
        prefix="verification-", dir=state
    ) as tmp:

        base = Path(tmp).resolve()
        workspace = base / "workspace"
        sdk_copy = base / "flutter"
        cache_copy = base / "pub-cache"
        home = base / "home"
        scratch = base / "tmp"

        (home / ".codex").mkdir(parents=True)
        scratch.mkdir()

        print("=== TOOLCHAIN PREPARATION ===", flush=True)

        for source, destination in (
            (sdk, sdk_copy), (cache, cache_copy)
        ):
            subprocess.run(
                ["/bin/cp", "-cR", str(source), str(destination)],
                check=True,
                timeout=600,
            )

            print(destination.name, "copy: PASS", flush=True)

        shutil.copytree(
            fixture,
            workspace,
            symlinks=True,
            ignore=shutil.ignore_patterns(
                ".dart_tool",
                "build",
                ".flutter-plugins",
                ".flutter-plugins-dependencies",
                "ephemeral",
                ".git",
            ),
        )

        if any(path.is_symlink() for path in workspace.rglob("*")):
            raise SystemExit("BLOCKED: workspace symlink")

        shutil.copyfile(
            implementation, workspace / target
        )

        credentials = home / ".codex/auth.json"
        credentials.write_text('{"synthetic": true}')

        permissions = {
            str(workspace): "write",
            str(sdk_copy): "write",
            str(cache_copy): "write",
            str(home): "write",
            str(scratch): "write",
            str(developer): "read",
            str(git): "read",
            str(sdk): "deny",
            str(cache): "deny",
            str(fixture): "deny",
            str(implementation): "deny",
            str(credentials): "deny",
            str(state / "benchmark-home"): "deny",
            str(Path.home() / ".codex"): "deny",
        }

        for path in args.protect:
            permissions[str(path.resolve(strict=True))] = "deny"

        config = [
            'default_permissions = "verifier"',
            "",
            "[features]",
            "network_proxy = true",
            "",
            "[permissions.verifier.filesystem]",
            '":minimal" = "read"',
        ]

        for path, access in permissions.items():
            config.append(
                f'{json.dumps(path)} = "{access}"'
            )

        config.extend([
            "",
            "[permissions.verifier.network]",
            "enabled = true",
            "allow_local_binding = true",
            "allow_upstream_proxy = false",
            "enable_socks5 = false",
            "",
            "[permissions.verifier.network.domains]",
            '"localhost" = "allow"',
            '"127.0.0.1" = "allow"',
            '"::1" = "allow"',
            "",
        ])

        (home / ".codex/config.toml").write_text(
            "\n".join(config)
        )

        env = {
            "HOME": str(home),
            "CODEX_HOME": str(home / ".codex"),
            "TMPDIR": str(scratch),
            "PUB_CACHE": str(cache_copy),
            "DEVELOPER_DIR": str(developer),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_DATA_HOME": str(home / ".local/share"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "PATH": ":".join([
                str(sdk_copy / "bin"),
                str(git.parent),
                "/usr/bin", "/bin", "/usr/sbin", "/sbin",
            ]),
            "CI": "true",
            "FLUTTER_SUPPRESS_ANALYTICS": "true",
            "DART_SUPPRESS_ANALYTICS": "true",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        }

        def run(label, cwd, *argv, timeout=180):
            print(f"\n=== {label} ===", flush=True)

            log = logs / (
                label.lower().replace(" ", "-") + ".log"
            )

            start = time.monotonic()

            process = subprocess.Popen(
                [
                    str(binary),
                    "--no-daemon",
                    "--ask-for-approval", "never",
                    "sandbox",
                    "--permission-profile", "verifier",
                    "--",
                    *argv,
                ],
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                text=True,
                errors="replace",
                bufsize=1,
            )

            reader_errors = []

            def consume():
                try:
                    with log.open("x") as stream:
                        for line in process.stdout:
                            stream.write(line)
                            stream.flush()
                except Exception as error:
                    reader_errors.append(error)

            reader = threading.Thread(
                target=consume,
                daemon=True,
            )

            reader.start()

            def terminate():
                try:
                    os.killpg(
                        process.pid,
                        signal.SIGKILL,
                    )
                except ProcessLookupError:
                    pass

                process.wait()

            try:
                while True:
                    remaining = timeout - (
                        time.monotonic() - start
                    )

                    if remaining <= 0:
                        terminate()
                        code = 124
                        print("TIMEOUT", flush=True)
                        break

                    try:
                        code = process.wait(
                            timeout=min(10, remaining)
                        )
                        break

                    except subprocess.TimeoutExpired:
                        if reader_errors:
                            raise RuntimeError(
                                "Log collection failed"
                            )

                        print(
                            "Running:",
                            round(time.monotonic() - start),
                            "seconds",
                            flush=True,
                        )

            except BaseException:
                terminate()
                reader.join(timeout=5)
                raise

            reader.join(timeout=5)

            if reader.is_alive():
                terminate()
                reader.join(timeout=5)
                raise SystemExit(
                    "BLOCKED: output stream did not close"
                )

            if reader_errors:
                raise RuntimeError(
                    "Log collection failed"
                ) from reader_errors[0]

            process.stdout.close()

            output = log.read_text(errors="replace")

            for line in output.splitlines()[-12:]:
                print(line)

            print("Exit code:", code)
            print(
                "Seconds:",
                round(time.monotonic() - start, 3),
            )
            print("Log:", log)

            return code, output

        def require(label, cwd, *argv):
            code, output = run(label, cwd, *argv)

            if code != 0:
                raise SystemExit(f"BLOCKED: {label}")

            return output

        probe = r'''
set -eu

test "${CODEX_NETWORK_PROXY_ACTIVE:-}" = "1"
printf 'Network proxy active: PASS\n'

for path in "$@"; do
    if message=$(/bin/cat "$path" 2>&1 >/dev/null); then
        exit 10
    fi

    case "$message" in
        *"Operation not permitted"*|*"Permission denied"*)
            ;;
        *)
            exit 11
            ;;
    esac
done

printf 'Protected files: DENIED\n'
'''

        require(
            "SECURITY PREFLIGHT",
            workspace,
            "/bin/sh", "-c", probe, "probe",
            str(credentials),
            str(fixture / target),
            str(implementation),
            str(sdk / "bin/flutter"),
        )

        flutter = str(sdk_copy / "bin/flutter")
        dart = str(sdk_copy / "bin/cache/dart-sdk/bin/dart")

        require(
            "FLUTTER INTERNAL DEPENDENCIES",
            workspace,
            dart, "pub", "--suppress-analytics",
            "--directory",
            str(sdk_copy / "packages/flutter_tools"),
            "get", "--offline", "--enforce-lockfile",
            "--example",
        )

        require(
            "OFFLINE DEPENDENCIES",
            workspace,
            flutter, "pub", "get",
            "--offline", "--enforce-lockfile",
        )

        if sha(workspace / "pubspec.lock") != expected_lock:
            raise SystemExit("BLOCKED: dependency lock changed")

        code, output = run(
            "INDEPENDENT REGRESSION",
            workspace,
            flutter, "test", "--no-pub",
            "--reporter", "expanded", str(test),
        )

        hashes_preserved = (
            sha(workspace / test) == expected_test
            and sha(workspace / target) == expected_target
            and sha(workspace / "pubspec.lock") == expected_lock
        )

        if args.expect == "pass":
            accepted = (
                code == 0
                and "All tests passed!" in output
            )
        else:
            accepted = (
                code == 1
                and bool(args.failure_text)
                and all(
                    text in output
                    for text in args.failure_text
                )
            )

        result = {
            "expected": args.expect,
            "exit_code": code,
            "expected_result_observed": accepted,
            "file_hashes_preserved": hashes_preserved,
            "elapsed_seconds": round(
                time.monotonic() - started, 3
            ),
            "model_inference": False,
        }

        (logs / "summary.json").write_text(
            json.dumps(result, indent=2) + "\n"
        )

        print("\n=== VERIFICATION RESULT ===")
        print(json.dumps(result, indent=2))
        print("Logs:", logs)

        if not accepted or not hashes_preserved:
            raise SystemExit("BLOCKED: verification")

    print("Disposable environment cleanup: PASS")


if __name__ == "__main__":
    main()
