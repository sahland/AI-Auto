"""Optional, installed syntax parsers. Helpers receive source text over stdin."""

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from core.context.memory import encode


HELPERS = Path(__file__).with_name("parsers").resolve()
JS = frozenset({".ts", ".tsx", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs"})
IDEA = Path("/Applications/IntelliJ IDEA.app/Contents")
VSCODE_TYPESCRIPT = Path(
    "/Applications/Visual Studio Code.app/Contents/Resources/app/extensions/node_modules/typescript/lib/typescript.js"
)
MAX_ENTRIES = 4000
MAX_PARSER_OUTPUT = 16 * 1024 * 1024

LANGUAGES = {suffix: "typescript" for suffix in JS} | {".cs": "csharp", ".kt": "kotlin"}


def outside(path, root):
    return path.is_absolute() and not path.resolve().is_relative_to(root)


def trusted_path(path, root):
    if not outside(path, root):
        raise ValueError("a parser dependency resolves inside the project")
    return path.resolve(strict=True)


def executable(name, root):
    found = shutil.which(name)
    if found is not None:
        path = Path(found).resolve()
        if outside(path, root):
            return path
    raise ValueError(f"{name} is unavailable outside the project")


def execute(argv, text, cwd, env, *, timeout=25):
    try:
        result = subprocess.run(argv, input=text, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                cwd=cwd, env=env, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise ValueError("the installed syntax parser exceeded its time limit") from None
    if result.returncode:
        # Diagnostics from external parsers can contain private source text.
        raise ValueError("the installed syntax parser could not run or exceeded its outline limits")
    if len(result.stdout) > MAX_PARSER_OUTPUT:
        raise ValueError("the installed syntax parser exceeded its output limit")
    return result.stdout


def typescript(files, root, temporary, env):
    node = executable("node", root)
    tsc = shutil.which("tsc")
    compiler = Path(tsc).resolve().parents[1] / "lib" / "typescript.js" if tsc else None
    candidates = [candidate for candidate in (compiler, VSCODE_TYPESCRIPT)
                  if candidate is not None and outside(candidate, root) and candidate.is_file()]
    if not candidates:
        raise ValueError("no installed TypeScript compiler library was found")
    return json.loads(execute([node, HELPERS / "typescript.cjs", trusted_path(candidates[0], root)],
                              encode(files), temporary, env))


def csharp(files, root, temporary, env):
    dotnet = executable("dotnet", root)
    env.update(DOTNET_CLI_HOME=str(temporary), DOTNET_CLI_TELEMETRY_OPTOUT="1",
               DOTNET_SKIP_FIRST_TIME_EXPERIENCE="1", DOTNET_NOLOGO="1")
    versions = []
    for line in execute([dotnet, "--list-sdks"], b"", temporary, env).decode().splitlines():
        match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+) \[(.*)\]", line)
        if match and int(match[1]) >= 8 and outside(Path(match[4]), root):
            versions.append((tuple(map(int, match.groups()[:3])), Path(match[4])))
    for version, location in sorted(versions, reverse=True):
        sdk = location / ".".join(map(str, version))
        roslyn = sdk / "Roslyn" / "bincore"
        framework = f"{version[0]}.{version[1]}"
        pack = location.parent / "packs" / "Microsoft.NETCore.App.Ref"
        references = sorted(pack.glob(f"{framework}.*/ref/net{framework}/System.Runtime.dll"))
        if references and (roslyn / "csc.dll").is_file() and all(
            (roslyn / f"{name}.dll").is_file() for name in ("Microsoft.CodeAnalysis", "Microsoft.CodeAnalysis.CSharp")
        ):
            break
    else:
        raise ValueError("no complete installed .NET SDK 8+ with Roslyn and reference assemblies was found")

    output = temporary / "ContextSyntax.dll"
    roslyn = trusted_path(roslyn, root)
    refs = [f"-r:{trusted_path(path, root)}" for path in sorted(references[-1].parent.glob("*.dll"))]
    for name in ("Microsoft.CodeAnalysis", "Microsoft.CodeAnalysis.CSharp"):
        library = trusted_path(roslyn / f"{name}.dll", root)
        (temporary / library.name).symlink_to(library)
        refs.append(f"-r:{library}")
    execute([dotnet, trusted_path(roslyn / "csc.dll", root), "-nologo", "-noconfig", "-nostdlib+",
             f"-out:{output}", *refs, HELPERS / "csharp.cs"], b"", temporary, env)
    (temporary / "ContextSyntax.runtimeconfig.json").write_bytes(encode({"runtimeOptions": {
        "tfm": f"net{framework}", "framework": {"name": "Microsoft.NETCore.App", "version": f"{framework}.0"},
    }}))
    return json.loads(execute([dotnet, output], encode(files), temporary, env))


def kotlin(files, root, temporary, env):
    java = IDEA / "jbr" / "Contents" / "Home" / "bin" / "java"
    platform = IDEA / "lib"
    java_plugin = IDEA / "plugins" / "java" / "lib"
    kotlin_plugin = IDEA / "plugins" / "Kotlin" / "lib"
    if not outside(java, root) or not java.is_file() or not (kotlin_plugin / "kotlinc.kotlin-compiler-common.jar").is_file():
        raise ValueError("no compatible installed IntelliJ Kotlin parser was found")
    classpath = []
    for path in (platform, java_plugin, java_plugin / "modules", kotlin_plugin, kotlin_plugin / "modules"):
        if path.is_dir():
            classpath.extend(str(trusted_path(jar, root)) for jar in sorted(trusted_path(path, root).glob("*.jar")))
    payload = b"".join(base64.b64encode(item["text"].encode()) + b"\n" for item in files)
    out = execute([
        trusted_path(java, root), "-Djava.awt.headless=true", f"-Didea.home.path={IDEA}",
        f"-Didea.config.path={temporary / 'config'}", f"-Didea.system.path={temporary / 'system'}",
        f"-Didea.log.path={temporary / 'log'}", f"-Djava.io.tmpdir={temporary}",
        "-cp", os.pathsep.join(classpath),
        HELPERS / "KotlinSyntax.java",
    ], payload, temporary, env)
    parsed = []
    entries = []
    for row in out.decode().splitlines():
        kind, *data = row.split("\t")
        if kind == "entry":
            name, category, start, end = data
            entries.append([base64.b64decode(name, validate=True).decode(), category, int(start), int(end)])
        elif kind == "file":
            parsed.append({"entries": entries, "unindexed": int(data[0])})
            entries = []
        elif kind == "error":
            parsed.append({"error_line": int(data[0])})
        else:
            raise ValueError("Kotlin parser output could not be validated")
    if entries:
        raise ValueError("Kotlin parser output is incomplete")
    return parsed


def parse(language, files, root):
    # Isolate parser startup from project configuration and language-specific startup hooks.
    env = {"PATH": os.defpath, "LANG": "en_US.UTF-8"}
    try:
        # Ambient TMPDIR could be a directory in the project being inspected.
        base = next((path.resolve() for path in (Path("/tmp"), Path("/var/tmp"))
                     if path.is_dir() and outside(path, root)), None)
        if base is None:
            raise ValueError("no system temporary directory is available outside the project")
        with tempfile.TemporaryDirectory(prefix="aiauto-syntax-", dir=base) as work:
            temporary = Path(work).resolve()
            env.update(HOME=str(temporary), TMPDIR=str(temporary))
            provider = {"typescript": typescript, "csharp": csharp, "kotlin": kotlin}[language]
            results = provider(files, root, temporary, env)
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError) as error:
        raise ValueError(f"{language} syntax navigation unavailable ({error}). Use explicit --lines or native navigation.") from None
    if not isinstance(results, list) or len(results) != len(files):
        raise ValueError(f"{language} parser output is incomplete. Use explicit --lines or native navigation.")
    for item, result in zip(files, results, strict=True):
        if not isinstance(result, dict):
            raise ValueError("Syntax parser output is invalid")
        if result.get("unsupported") == "conditional_preprocessor":
            raise ValueError(f"{item['file']} contains conditional preprocessor branches. "
                             "Use explicit --lines or native navigation with the active project configuration.")
        if type(result.get("error_line")) is int:
            raise ValueError(f"Syntax error in {item['file']} at parser line {result['error_line']}. "
                             "Use explicit --lines for an unparsed excerpt.")
        if (not isinstance(result.get("entries"), list) or len(result["entries"]) > MAX_ENTRIES
                or type(result.get("unindexed")) is not int or result["unindexed"] < 0):
            raise ValueError(f"Syntax outline is invalid or too large for {item['file']}. Use explicit --lines.")
    return results
