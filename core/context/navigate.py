"""Deterministic, read-only symbol/section outline and bounded source extraction."""

import ast
import hashlib
import re
import subprocess
import sys

from pathlib import Path

from core.context.memory import encode, open_source, relative
from core.quality.artifacts import identity
from core.quality.fingerprint import project_root


MAX_FILE_BYTES = 2 * 1024 * 1024
HEADING = re.compile(r"^(#{1,6})\s+(.+?)(?:\s+#+)?\s*$")
FENCE = re.compile(r"^(`{3,}|~{3,})(.*)$")
QUALIFIED_LINE = re.compile(r"^(.+)@([1-9][0-9]*)$")


def _read_text(project, file_path):
    rel = relative(file_path)
    with open_source(project, rel) as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("Source file exceeds maximum inspectable size")
    digest = hashlib.sha256(data).hexdigest()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("Source file must be valid UTF-8 text") from error
    return rel, digest, data, text


def _slice_bytes(lines, start_line, end_line):
    return sum(len(lines[idx].encode("utf-8")) for idx in range(start_line - 1, end_line))


def _python_entries(text, lines):
    try:
        tree = ast.parse(text)
    except SyntaxError as error:
        raise ValueError(f"Python syntax error at line {error.lineno}") from None

    entries = []

    def visit(body, prefix=""):
        for node in body:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                kind = (
                    "class" if isinstance(node, ast.ClassDef)
                    else "async def" if isinstance(node, ast.AsyncFunctionDef)
                    else "def"
                )
                name = f"{prefix}{node.name}"
                starts = [node.lineno, *(d.lineno for d in node.decorator_list)]
                start_line = min(starts)
                end_line = node.end_lineno or node.lineno
                entries.append({
                    "name": name,
                    "kind": kind,
                    "start_line": start_line,
                    "end_line": end_line,
                    "bytes": _slice_bytes(lines, start_line, end_line),
                })
                if isinstance(node, ast.ClassDef):
                    visit(node.body, prefix=f"{name}.")

    visit(tree.body)
    return entries


def _markdown_entries(lines):
    raw = []
    fence = None
    for idx, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        fence_match = FENCE.match(stripped.rstrip("\r\n"))
        if fence_match:
            marker, rest = fence_match.group(1), fence_match.group(2)
            if fence is None:
                if marker[0] == "`" and "`" in rest:
                    pass
                else:
                    fence = (marker[0], len(marker))
                    continue
            elif marker[0] == fence[0] and len(marker) >= fence[1] and not rest.strip():
                fence = None
                continue
        if fence is not None:
            continue
        match = HEADING.match(line.rstrip("\r\n"))
        if match:
            raw.append((len(match.group(1)), match.group(2).strip(), idx))

    total = len(lines)
    entries = []
    for pos, (level, title, start_line) in enumerate(raw):
        end_line = total
        for next_level, _, next_start in raw[pos + 1:]:
            if next_level <= level:
                end_line = next_start - 1
                break
        entries.append({
            "name": title,
            "kind": f"h{level}",
            "start_line": start_line,
            "end_line": end_line,
            "bytes": _slice_bytes(lines, start_line, end_line),
        })
    return entries


def _parse_entries(rel, text, lines):
    suffix = Path(rel).suffix.casefold()
    if suffix == ".py":
        return _python_entries(text, lines)
    if suffix in {".md", ".markdown"}:
        return _markdown_entries(lines)
    raise ValueError("Outline supports .py and .md files")


def outline(project, file_path):
    rel, digest, data, text = _read_text(project, file_path)
    lines = text.splitlines(keepends=True)
    entries = _parse_entries(rel, text, lines)
    return {
        "file": rel,
        "sha256": digest,
        "total_lines": len(lines),
        "total_bytes": len(data),
        "entries": entries,
    }


def extract(project, file_path, symbols, *, budget=None):
    if not symbols:
        raise ValueError("At least one symbol or section name is required")
    if budget is not None and budget <= 0:
        raise ValueError("Byte budget must be positive")
    rel, digest, data, text = _read_text(project, file_path)
    lines = text.splitlines(keepends=True)
    entries = _parse_entries(rel, text, lines)

    by_exact = {}
    by_fold = {}
    for entry in entries:
        by_exact.setdefault(entry["name"], []).append(entry)
        by_fold.setdefault(entry["name"].casefold(), []).append(entry)

    def resolve_query(query):
        line_filter = None
        name = query
        qualified = QUALIFIED_LINE.match(query)
        if qualified and query not in by_exact:
            name, line_filter = qualified.group(1), int(qualified.group(2))

        matches = by_exact.get(name) or by_fold.get(name.casefold()) or []
        if line_filter is not None:
            matches = [item for item in matches if item["start_line"] == line_filter]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            locations = ", ".join(str(item["start_line"]) for item in matches)
            raise ValueError(f"Ambiguous symbol or section: {query} (lines {locations})")
        raise ValueError(f"Symbol or section not found: {query}")

    selected = [resolve_query(query) for query in symbols]

    # Merge overlapping or duplicate line spans so code is never emitted twice.
    selected.sort(key=lambda item: (item["start_line"], item["end_line"]))
    merged = []
    for entry in selected:
        if merged and entry["start_line"] <= merged[-1]["end_line"]:
            prev = merged[-1]
            prev["end_line"] = max(prev["end_line"], entry["end_line"])
            if entry["name"] not in prev["symbols"]:
                prev["symbols"].append(entry["name"])
        else:
            merged.append({
                "symbols": [entry["name"]],
                "start_line": entry["start_line"],
                "end_line": entry["end_line"],
            })

    sections = []
    returned_bytes = 0
    for span in merged:
        snippet = "".join(lines[span["start_line"] - 1:span["end_line"]])
        returned_bytes += len(snippet.encode("utf-8"))
        sections.append({
            "symbols": span["symbols"],
            "start_line": span["start_line"],
            "end_line": span["end_line"],
            "text": snippet,
        })

    result = {
        "file": rel,
        "sha256": digest,
        "total_lines": len(lines),
        "total_bytes": len(data),
        "returned_bytes": returned_bytes,
        "sections": sections,
    }
    if budget is not None and len(encode(result)) + 1 > budget:
        raise ValueError("Byte budget cannot fit requested symbols")
    return result


def inspect_command(args):
    try:
        root = project_root(args.project)
        project = {"project": str(root), "root_identity": list(identity(root.stat()))}
        if args.symbol:
            result = extract(project, args.file, args.symbol, budget=args.budget)
        else:
            if args.budget is not None and args.budget <= 0:
                raise ValueError("Byte budget must be positive")
            result = outline(project, args.file)
            if args.budget is not None and len(encode(result)) + 1 > args.budget:
                raise ValueError("Byte budget cannot fit file outline")
        sys.stdout.buffer.write(encode(result) + b"\n")
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Inspect request rejected: {error}", file=sys.stderr)
        return 2


def add_inspect_command(commands):
    parser = commands.add_parser(
        "inspect",
        help="Read-only symbol/section outline and targeted source extraction",
        allow_abbrev=False,
    )
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--file", required=True)
    parser.add_argument("--symbol", action="append", default=[])
    parser.add_argument("--budget", type=int)
