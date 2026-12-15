"""Deterministic, read-only symbol/section outline and bounded source extraction."""

import ast
import hashlib
import os
import re
import subprocess
import sys

from bisect import bisect_right
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from core.context import syntax
from core.context.memory import concise, encode, open_source, relative
from core.platform_support import file_stat
from core.quality.artifacts import identity
from core.quality.fingerprint import checkout_identity, project_root


MAX_FILE_BYTES = 2 * 1024 * 1024
HEADING = re.compile(r"^(#{1,6})\s+(.+?)(?:\s+#+)?\s*$")
FENCE = re.compile(r"^(`{3,}|~{3,})(.*)$")
QUALIFIED_LINE = re.compile(r"^(.+)@([1-9][0-9]*)$")


MAX_TOTAL_SOURCE_BYTES = 4 * MAX_FILE_BYTES
DEFAULT_CONTEXT_BUDGET = 16384
LEGACY_LANGUAGES = {".py": "python", ".md": "markdown", ".markdown": "markdown"}
SOURCE_SUFFIXES = LEGACY_LANGUAGES.keys() | syntax.LANGUAGES.keys() | {".kts"}
EXCLUDED_DIRS = {"node_modules", ".venv", "venv", "vendor", ".gradle", ".next", "build", "dist",
                 "bin", "obj", "target", "coverage", "generated", "__pycache__", ".cache", ".codex",
                 ".ssh", ".aws", ".kube", "secrets", "credentials"}
PRIVATE_NAMES = {"secrets", "secret", "credentials", "credential", "id_rsa", "id_ed25519"}
POSITION = re.compile(r"^(.+)@([1-9][0-9]{0,8})(?::([1-9][0-9]{0,8}))?$")
OUTLINE_FIELDS = ("name", "kind", "start_line", "start_column", "end_line", "start_byte", "end_byte")
LINE_RANGE = re.compile(r"^([1-9][0-9]{0,8}):([1-9][0-9]{0,8})$")
LINE_ENDINGS = re.compile(rb"\r\n|\n|\r")


def source_path(value):
    rel = relative(value)
    path = Path(rel)
    if (path.suffix.casefold() not in SOURCE_SUFFIXES
            or any(part.casefold() in EXCLUDED_DIRS for part in path.parts[:-1])
            or path.stem.casefold() in PRIVATE_NAMES
            or path.name.casefold().startswith((".env.", "credentials.", "secrets."))):
        raise ValueError("Select an applicable source file outside secret, dependency and generated paths")
    return rel


@contextmanager
def read_text(project, file_path):
    rel = source_path(file_path)
    with open_source(project, rel) as stream:
        file_id = identity(file_stat(stream.fileno()))
        data = stream.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("Source file exceeds maximum inspectable size")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError("Source file must be valid UTF-8 text") from error
        yield rel, hashlib.sha256(data).hexdigest(), data, text, file_id


def line_offsets(data):
    offsets = [0, *(match.end() for match in LINE_ENDINGS.finditer(data))]
    if offsets[-1] != len(data):
        offsets.append(len(data))
    return offsets


def source_lines(data, offsets):
    return [data[start:end].decode() for start, end in zip(offsets, offsets[1:])]


def _read_text(project, file_path):
    with read_text(project, file_path) as (rel, digest, data, text, _):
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
    if Path(file_path).suffix.casefold() not in LEGACY_LANGUAGES:
        with context_sources(project, outlines=[file_path]) as result:
            return result["files"][0]
    rel, digest, data, text = _read_text(project, file_path)
    lines = source_lines(data, line_offsets(data))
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
    if Path(file_path).suffix.casefold() not in LEGACY_LANGUAGES:
        with context_sources(project, selections=[(file_path, symbol) for symbol in symbols]) as result:
            file = result["files"][0]
            check_budget(file, budget or DEFAULT_CONTEXT_BUDGET)
            return file
    rel, digest, data, text = _read_text(project, file_path)
    lines = source_lines(data, line_offsets(data))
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
            locations = ", ".join(str(item["start_line"]) for item in matches[:8])
            if len(matches) > 8:
                locations += f" and {len(matches) - 8} more"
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


@dataclass
class Source:
    path: str
    digest: str
    data: bytes
    text: str
    offsets: list[int]

    @property
    def suffix(self):
        return Path(self.path).suffix.casefold()

    def span(self, start, end):
        start_line = bisect_right(self.offsets, start)
        return {"start_byte": start, "end_byte": end, "start_line": start_line,
                "start_column": start - self.offsets[start_line - 1] + 1,
                "end_line": bisect_right(self.offsets, end - 1), "bytes": end - start}

    def lines(self, value):
        match = LINE_RANGE.fullmatch(value)
        if not match:
            raise ValueError("Explicit source ranges use START:END line numbers")
        first, last = map(int, match.groups())
        if not 1 <= first <= last < len(self.offsets):
            raise ValueError(f"Explicit source range is outside {self.path}")
        return self.offsets[first - 1], self.offsets[last]


def byte_positions(text, expected):
    offsets = {}
    remaining = set(expected)
    index = offset = 0
    for char in text:
        if index in remaining:
            remaining.remove(index)
            offsets[index] = offset
        if not remaining:
            break
        index += 2 if ord(char) > 0xFFFF else 1
        offset += len(char.encode())
    if index in remaining:
        remaining.remove(index)
        offsets[index] = offset
    if remaining:
        raise ValueError("Parser returned a source range outside a UTF-8 character boundary")
    return offsets


def external_entries(source, report):
    spans = report["entries"]
    for span in spans:
        if (not isinstance(span, list) or len(span) != 4
                or not all(isinstance(value, str) and value for value in span[:2])
                or not (type(span[2]) is int and type(span[3]) is int and 0 <= span[2] < span[3])):
            raise ValueError("Parser returned an invalid syntax declaration")
    offsets = byte_positions(source.text, {index for span in spans for index in span[2:]})
    return [{"name": name, "kind": kind, **source.span(offsets[start], offsets[end])}
            for name, kind, start, end in spans]


def select_entry(source, entries, query):
    exact = [entry for entry in entries if entry["name"] == query]
    match = POSITION.fullmatch(query) if not exact else None
    if not exact:
        label = match[1] if match else query
        if source.suffix in {".md", ".markdown"}:
            exact = [entry for entry in entries if entry["name"].casefold() == label.casefold()]
        else:
            exact = [entry for entry in entries if entry["name"] == label]
        if match:
            exact = [entry for entry in exact if entry["start_line"] == int(match[2]) and (
                match[3] is None or entry["start_column"] == int(match[3])
            )]
    if len(exact) > 1:
        positions = ", ".join(f"{e['start_line']}:{e['start_column']}" for e in exact[:8])
        if len(exact) > 8:
            positions += f" and {len(exact) - 8} more"
        raise ValueError(f"Ambiguous declaration {query} in {source.path} at {positions}. Specify NAME@LINE:COLUMN.")
    if not exact:
        raise ValueError(f"Declaration not indexed in {source.path}: {query}. Use an outline or explicit --lines.")
    return exact[0]


def render_file(source, entries, unindexed, requests):
    spans = [(entry["start_byte"], entry["end_byte"], entry["name"])
             for query in requests["symbols"] for entry in [select_entry(source, entries, query)]]
    spans.extend((*source.lines(value), None) for value in requests["lines"])
    merged = []
    for start, end, name in sorted(spans, key=lambda span: (*span[:2], span[2] or "")):
        if merged and start < merged[-1][1]:
            span = merged[-1]
            span[1] = max(span[1], end)
        else:
            span = [start, end, []]
            merged.append(span)
        if name is not None and name not in span[2]:
            span[2].append(name)
    sections = [source.span(start, end) | {"symbols": names, "text": source.data[start:end].decode()}
                for start, end, names in merged]
    structural = requests["outline"] or bool(requests["symbols"])
    result = {
        "file": source.path, "sha256": source.digest, "total_bytes": len(source.data),
        "total_lines": len(source.offsets) - 1, "returned_bytes": sum(item["bytes"] for item in sections),
        "navigation": "syntax" if structural else "explicit_lines",
    }
    if structural:
        result["unindexed_declarations"] = unindexed
    if requests["outline"]:
        result["entry_fields"] = OUTLINE_FIELDS
        result["entries"] = [[entry[field] for field in OUTLINE_FIELDS] for entry in entries]
    if sections:
        result["sections"] = sections
    result["excluded"] = "Source outside the selected ranges and semantic resolution."
    if requests["lines"]:
        result["explicit_lines_unparsed"] = True
    return result


def requested_sources(args):
    return any((getattr(args, "source_outline", None), getattr(args, "source_select", None),
                getattr(args, "source_lines", None)))


def selections_for(args):
    return {"outlines": args.source_outline, "selections": args.source_select, "line_ranges": args.source_lines}


@contextmanager
def context_sources(project, *, outlines=(), selections=(), line_ranges=()):
    if len(outlines) + len(selections) + len(line_ranges) > 32:
        raise ValueError("Select at most 32 source outlines, symbols or ranges")
    requests = {}
    for kind, choices in (("outline", ((path, True) for path in outlines)),
                          ("symbols", selections), ("lines", line_ranges)):
        for path, value in choices:
            source = requests.setdefault(source_path(path), {"outline": False, "symbols": [], "lines": []})
            if kind == "outline":
                source[kind] = True
            elif not concise(value):
                raise ValueError("Select a concise symbol or source range")
            elif value not in source[kind]:
                source[kind].append(value)
    if not 1 <= len(requests) <= 8:
        raise ValueError("Select between one and eight explicit source files")

    files, results, groups = {}, {}, {}
    total = 0
    seen = set()
    with ExitStack() as stack:
        for path, query in sorted(requests.items()):
            rel, digest, data, text, file_id = stack.enter_context(read_text(project, path))
            if file_id in seen:
                raise ValueError("Multiple selected paths refer to the same source file")
            seen.add(file_id)
            total += len(data)
            if total > MAX_TOTAL_SOURCE_BYTES:
                raise ValueError("Selected source files exceed the combined inspection limit")
            source = files[rel] = Source(rel, digest, data, text, line_offsets(data))
            results[rel] = ([], 0)
            if not (query["outline"] or query["symbols"]):
                continue
            if source.suffix in LEGACY_LANGUAGES:
                entries = _parse_entries(rel, text, source_lines(data, source.offsets))
                results[rel] = ([entry | source.span(source.offsets[entry["start_line"] - 1],
                                                      source.offsets[entry["end_line"]])
                                 for entry in entries], 0)
            elif source.suffix in syntax.LANGUAGES:
                groups.setdefault(syntax.LANGUAGES[source.suffix], []).append(source)
            else:
                raise ValueError(f"No syntax outline for {rel}. Use explicit --lines or native navigation.")
        for language, sources in groups.items():
            parsed = syntax.parse(language, [{"file": source.path, "text": source.text} for source in sources],
                                  Path(project["project"]))
            for source, report in zip(sources, parsed, strict=True):
                results[source.path] = (external_entries(source, report), report["unindexed"])
        yield {"files": [render_file(source, *results[path], requests[path]) for path, source in files.items()]}


def check_budget(result, budget):
    if budget <= 0 or len(encode(result)) + 1 > budget:
        raise ValueError("Byte budget cannot fit the requested source context")


def add_source_options(parser):
    parser.add_argument("--outline", dest="source_outline", action="append", default=[], metavar="FILE")
    parser.add_argument("--select", dest="source_select", nargs=2, action="append", default=[],
                        metavar=("FILE", "SYMBOL"))
    parser.add_argument("--lines", dest="source_lines", nargs=2, action="append", default=[],
                        metavar=("FILE", "START:END"))

def inspect_command(args):
    try:
        root = project_root(args.project)
        project = {"project": str(root), "root_identity": list(checkout_identity(root))}
        if requested_sources(args):
            if args.file is not None or args.symbol:
                raise ValueError("Use either --file/--symbol or explicit --outline/--select/--lines")
            with context_sources(project, **selections_for(args)) as result:
                check_budget(result, args.budget if args.budget is not None else DEFAULT_CONTEXT_BUDGET)
        elif args.file is None:
            raise ValueError("Specify a source file or explicit source selections")
        elif args.symbol:
            result = extract(project, args.file, args.symbol, budget=args.budget)
        else:
            if args.budget is not None and args.budget <= 0:
                raise ValueError("Byte budget must be positive")
            result = outline(project, args.file)
            if args.budget is not None or Path(args.file).suffix.casefold() not in LEGACY_LANGUAGES:
                check_budget(result, args.budget if args.budget is not None else DEFAULT_CONTEXT_BUDGET)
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
    parser.add_argument("--file")
    add_source_options(parser)
    parser.add_argument("--symbol", action="append", default=[])
    parser.add_argument("--budget", type=int)
