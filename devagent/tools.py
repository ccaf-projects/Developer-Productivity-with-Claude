"""Custom in-process MCP tools that complement the built-in Read/Grep/Glob/Bash.

These give the agent cheap, structured overviews of a codebase so it spends
fewer turns (and tokens) on raw file listing.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

from claude_agent_sdk import create_sdk_mcp_server, tool

SERVER_NAME = "devtools"

IGNORED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "__pycache__",
    "dist", "build", "target", ".idea", ".vscode", ".mypy_cache", ".pytest_cache",
    ".tox", ".next", "vendor", "coverage",
}

LANGUAGE_BY_EXT = {
    ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript", ".ts": "TypeScript",
    ".tsx": "TypeScript", ".java": "Java", ".kt": "Kotlin", ".go": "Go", ".rs": "Rust",
    ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".c": "C", ".h": "C/C++ header",
    ".cpp": "C++", ".cc": "C++", ".hpp": "C++", ".swift": "Swift", ".scala": "Scala",
    ".sql": "SQL", ".sh": "Shell", ".cbl": "COBOL", ".cob": "COBOL", ".pl": "Perl",
    ".vb": "Visual Basic", ".f90": "Fortran", ".m": "Objective-C",
}

MANIFESTS = [
    "pyproject.toml", "setup.py", "requirements.txt", "Pipfile", "package.json",
    "go.mod", "Cargo.toml", "pom.xml", "build.gradle", "build.gradle.kts", "Gemfile",
    "composer.json", "Makefile", "Dockerfile", "docker-compose.yml", "CMakeLists.txt",
]

MARKER_RE = re.compile(r"\b(TODO|FIXME|HACK|XXX|DEPRECATED)\b[:\s]*(.*)")


def _text(payload: Any) -> dict[str, Any]:
    body = payload if isinstance(payload, str) else json.dumps(payload, indent=2)
    return {"content": [{"type": "text", "text": body}]}


def _error(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "is_error": True}


def _iter_files(root: Path, limit: int = 20000):
    count = 0
    for path in root.rglob("*"):
        if any(part in IGNORED_DIRS for part in path.relative_to(root).parts):
            continue
        if path.is_file():
            yield path
            count += 1
            if count >= limit:
                return


def _resolve_dir(path: str) -> Path | None:
    p = Path(path or ".").expanduser().resolve()
    return p if p.is_dir() else None


# ---------------------------------------------------------------------------
# Pure functions (unit-testable without the SDK runtime)
# ---------------------------------------------------------------------------

def summarize_project(root: Path) -> dict[str, Any]:
    languages: Counter[str] = Counter()
    lines_by_lang: Counter[str] = Counter()
    largest: list[tuple[int, str]] = []
    total = 0
    for f in _iter_files(root):
        total += 1
        lang = LANGUAGE_BY_EXT.get(f.suffix.lower())
        if not lang:
            continue
        languages[lang] += 1
        try:
            n = sum(1 for _ in f.open("rb"))
        except OSError:
            continue
        lines_by_lang[lang] += n
        largest.append((n, str(f.relative_to(root))))
    largest.sort(reverse=True)
    top_dirs = sorted(
        p.name + "/" for p in root.iterdir() if p.is_dir() and p.name not in IGNORED_DIRS
    )
    return {
        "root": str(root),
        "total_files": total,
        "languages": [
            {"language": lang, "files": count, "lines": lines_by_lang[lang]}
            for lang, count in languages.most_common()
        ],
        "manifests": [m for m in MANIFESTS if (root / m).exists()],
        "top_level_dirs": top_dirs,
        "largest_source_files": [{"path": p, "lines": n} for n, p in largest[:10]],
    }


def python_import_graph(root: Path, max_modules: int = 300) -> dict[str, Any]:
    """Map each Python module to the project-internal modules it imports."""
    modules: dict[str, Path] = {}
    for f in _iter_files(root):
        if f.suffix == ".py":
            rel = f.relative_to(root).with_suffix("")
            parts = list(rel.parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            if parts:
                modules[".".join(parts)] = f
        if len(modules) >= max_modules:
            break

    top_level = {name.split(".")[0] for name in modules}
    graph: dict[str, list[str]] = {}
    parse_errors: list[str] = []
    for name, path in modules.items():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            parse_errors.append(name)
            continue
        deps: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:  # relative import -> resolve against this package
                    base = name.split(".")[: -node.level] if node.level <= name.count(".") else []
                    targets = [".".join(base + ([node.module] if node.module else []))]
                else:
                    targets = [node.module or ""]
            else:
                continue
            for t in targets:
                if t and t.split(".")[0] in top_level:
                    deps.add(t)
        graph[name] = sorted(deps)

    imported_by: Counter[str] = Counter(d for deps in graph.values() for d in deps)
    return {
        "modules": len(graph),
        "graph": graph,
        "most_depended_on": imported_by.most_common(10),
        "unparseable": parse_errors,
    }


def scan_markers(root: Path, max_results: int = 200) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    for f in _iter_files(root):
        if f.suffix.lower() not in LANGUAGE_BY_EXT and f.suffix not in {".md", ".txt", ".yml", ".yaml"}:
            continue
        try:
            for lineno, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                m = MARKER_RE.search(line)
                if m:
                    counts[m.group(1)] += 1
                    if len(results) < max_results:
                        results.append({
                            "file": str(f.relative_to(root)), "line": lineno,
                            "kind": m.group(1), "text": m.group(2).strip()[:160],
                        })
        except OSError:
            continue
    return {"counts": dict(counts), "markers": results, "truncated": sum(counts.values()) > len(results)}


def git_hotspots(root: Path, since: str = "1 year ago", top: int = 15) -> dict[str, Any]:
    """Files changed most often: a good proxy for where complexity and bugs live."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "log", f"--since={since}", "--name-only", "--pretty=format:"],
            capture_output=True, text=True, timeout=30, check=True,
        ).stdout
    except (subprocess.SubprocessError, FileNotFoundError) as exc:
        return {"error": f"git log failed: {exc}"}
    churn = Counter(line for line in out.splitlines() if line.strip())
    return {"since": since, "hotspots": [{"path": p, "commits": n} for p, n in churn.most_common(top)]}


# ---------------------------------------------------------------------------
# MCP tool wrappers
# ---------------------------------------------------------------------------

READ_ONLY = {"readOnlyHint": True}


@tool(
    "project_summary",
    "Summarize a codebase: languages, line counts, build manifests, top-level dirs and "
    "largest source files. Call this first when exploring an unfamiliar repository.",
    {"path": str},
    annotations=READ_ONLY,
)
async def project_summary_tool(args: dict[str, Any]) -> dict[str, Any]:
    root = _resolve_dir(args.get("path", "."))
    if root is None:
        return _error(f"Not a directory: {args.get('path')}")
    return _text(summarize_project(root))


@tool(
    "python_dependency_graph",
    "Build the internal import graph of a Python project, listing which modules each "
    "module imports and which modules are depended on most.",
    {"path": str},
    annotations=READ_ONLY,
)
async def dependency_graph_tool(args: dict[str, Any]) -> dict[str, Any]:
    root = _resolve_dir(args.get("path", "."))
    if root is None:
        return _error(f"Not a directory: {args.get('path')}")
    return _text(python_import_graph(root))


@tool(
    "find_code_markers",
    "Find TODO/FIXME/HACK/XXX/DEPRECATED markers across a codebase, with file and line.",
    {"path": str},
    annotations=READ_ONLY,
)
async def markers_tool(args: dict[str, Any]) -> dict[str, Any]:
    root = _resolve_dir(args.get("path", "."))
    if root is None:
        return _error(f"Not a directory: {args.get('path')}")
    return _text(scan_markers(root))


@tool(
    "git_hotspots",
    "List the files changed most often in git history (churn). 'since' accepts git date "
    "syntax such as '6 months ago'.",
    {"path": str, "since": str},
    annotations=READ_ONLY,
)
async def hotspots_tool(args: dict[str, Any]) -> dict[str, Any]:
    root = _resolve_dir(args.get("path", "."))
    if root is None:
        return _error(f"Not a directory: {args.get('path')}")
    result = git_hotspots(root, since=args.get("since") or "1 year ago")
    return _error(result["error"]) if "error" in result else _text(result)


ALL_TOOLS = [project_summary_tool, dependency_graph_tool, markers_tool, hotspots_tool]


def build_devtools_server():
    return create_sdk_mcp_server(name=SERVER_NAME, version="0.1.0", tools=ALL_TOOLS)


def devtools_tool_names() -> list[str]:
    """Fully-qualified names as Claude sees them: mcp__<server>__<tool>."""
    return [f"mcp__{SERVER_NAME}__{t.name}" for t in ALL_TOOLS]
