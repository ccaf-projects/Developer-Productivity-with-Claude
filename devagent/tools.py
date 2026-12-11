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
    # Legacy and mainframe languages
    ".cpy": "COBOL copybook", ".jcl": "JCL", ".pli": "PL/I", ".pl1": "PL/I", ".rpg": "RPG",
    ".rpgle": "RPG", ".pas": "Pascal", ".f": "Fortran", ".for": "Fortran", ".f77": "Fortran",
    ".asm": "Assembly", ".abap": "ABAP", ".bas": "Visual Basic", ".pm": "Perl", ".tcl": "Tcl",
    ".ada": "Ada", ".adb": "Ada", ".ads": "Ada",
}

MANIFESTS = [
    "pyproject.toml", "setup.py", "requirements.txt", "Pipfile", "package.json",
    "go.mod", "Cargo.toml", "pom.xml", "build.gradle", "build.gradle.kts", "Gemfile",
    "composer.json", "Makefile", "Dockerfile", "docker-compose.yml", "CMakeLists.txt",
]

MARKER_RE = re.compile(r"\b(TODO|FIXME|HACK|XXX|DEPRECATED)\b[:\s]*(.*)")

DOC_NAME_RE = re.compile(r"^(README|CONTRIBUTING|ARCHITECTURE|DESIGN|HACKING|CHANGELOG|CLAUDE|AGENTS)\b", re.I)
DOC_DIRS = ["docs", "doc", "adr", "docs/adr"]
TEST_FILE_RE = re.compile(r"^(test_.+|.+_test)\.\w+$|\.(test|spec)\.\w+$")

# Where execution starts, by file extension: (regex, kind).
MAIN_PATTERNS: dict[str, tuple[re.Pattern[str], str]] = {
    ".py": (re.compile(r"^if\s+__name__\s*==\s*['\"]__main__['\"]"), "python __main__"),
    ".go": (re.compile(r"^func\s+main\s*\("), "go main"),
    ".rs": (re.compile(r"^(pub\s+)?(async\s+)?fn\s+main\s*\("), "rust main"),
    ".java": (re.compile(r"public\s+static\s+void\s+main\s*\("), "java main"),
    ".kt": (re.compile(r"^fun\s+main\s*\("), "kotlin main"),
    ".scala": (re.compile(r"def\s+main\s*\(|extends\s+App\b"), "scala main"),
    ".cs": (re.compile(r"static\s+(async\s+)?\w+(<\w+>)?\s+Main\s*\("), "c# Main"),
    ".c": (re.compile(r"^\s*int\s+main\s*\("), "c main"),
    ".cpp": (re.compile(r"^\s*int\s+main\s*\("), "c++ main"),
    ".cc": (re.compile(r"^\s*int\s+main\s*\("), "c++ main"),
    ".cbl": (re.compile(r"PROCEDURE\s+DIVISION", re.I), "cobol procedure division"),
    ".cob": (re.compile(r"PROCEDURE\s+DIVISION", re.I), "cobol procedure division"),
}
MAKE_TARGET_RE = re.compile(r"^([A-Za-z0-9][\w./-]*)\s*:(?![=:])")
CI_RUN_RE = re.compile(r"^\s*(?:-\s*)?run:\s*(.+?)\s*$")

# Approximate branch keywords for non-Python code. A keyword joined by a hyphen
# (COBOL END-IF, WS-IF-FLAG) is not a branch; plain PERFORM is a call.
DECISION_RE = re.compile(
    r"(?<![\w-])(if|elif|elsif|for|foreach|while|case|when|catch|except|evaluate"
    r"|perform\s+until|perform\s+varying)(?![\w-])|&&|\|\|",
    re.I,
)
GOTO_RE = re.compile(r"(?<![\w-])(go\s+to|goto)(?![\w-])", re.I)
TEST_DIRS = {"tests", "test", "__tests__", "spec", "specs"}

_PY_DECISIONS = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.IfExp, ast.match_case)
_PY_NESTING = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith, ast.Match)
_PY_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)

# Relative tool paths resolve against the project root (set by build_devtools_server),
# not the devagent process's working directory, which may differ under -C.
_project_root: Path | None = None


def set_project_root(root: Path | None) -> None:
    global _project_root
    _project_root = root.resolve() if root else None


def _resolve(path: str | None) -> Path:
    p = Path(path or ".").expanduser()
    if not p.is_absolute():
        p = (_project_root or Path.cwd()) / p
    return p.resolve()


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
    p = _resolve(path)
    return p if p.is_dir() else None


# ---------------------------------------------------------------------------
# Pure functions (unit-testable without the SDK runtime)
# ---------------------------------------------------------------------------

def summarize_project(root: Path) -> dict[str, Any]:
    languages: Counter[str] = Counter()
    lines_by_lang: Counter[str] = Counter()
    largest: list[tuple[int, str]] = []
    test_locations: Counter[str] = Counter()
    total = 0
    for f in _iter_files(root):
        total += 1
        if TEST_FILE_RE.search(f.name):
            test_locations[f.relative_to(root).parts[0] if f.parent != root else "."] += 1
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
        "docs": sorted(p.name for p in root.iterdir() if p.is_file() and DOC_NAME_RE.match(p.name))
        + [d + "/" for d in DOC_DIRS if (root / d).is_dir()],
        "tests": {"files": sum(test_locations.values()), "locations": [d for d, _ in test_locations.most_common()]},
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


def _pyproject_scripts(text: str) -> dict[str, str]:
    """Entries of [project.scripts] / [tool.poetry.scripts] (no tomllib on 3.10)."""
    scripts: dict[str, str] = {}
    section = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            section = stripped
            continue
        if section in ("[project.scripts]", "[tool.poetry.scripts]"):
            m = re.match(r"""^["']?([\w.-]+)["']?\s*=\s*["'](.+)["']""", stripped)
            if m:
                scripts[m.group(1)] = m.group(2)
    return scripts


def find_entry_points(root: Path, max_results: int = 60) -> dict[str, Any]:
    """How a project is run and where execution starts, from manifests, build
    files, CI config and main functions in code."""
    commands: list[dict[str, str]] = []
    declared: list[dict[str, str]] = []

    def read(rel: str) -> str | None:
        try:
            return (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    if (text := read("package.json")) is not None:
        try:
            pkg = json.loads(text)
        except ValueError:
            pkg = {}
        for name, cmd in (pkg.get("scripts") or {}).items():
            commands.append({"source": "package.json", "name": name, "command": str(cmd)})
        if isinstance(pkg.get("main"), str):
            declared.append({"source": "package.json", "name": "main", "target": pkg["main"]})
        bin_ = pkg.get("bin")
        if isinstance(bin_, str):
            declared.append({"source": "package.json", "name": "bin", "target": bin_})
        elif isinstance(bin_, dict):
            for name, target in bin_.items():
                declared.append({"source": "package.json", "name": f"bin:{name}", "target": str(target)})

    if (text := read("pyproject.toml")) is not None:
        for name, target in _pyproject_scripts(text).items():
            declared.append({"source": "pyproject.toml", "name": name, "target": target})

    for makefile in ("Makefile", "makefile", "GNUmakefile"):
        if (text := read(makefile)) is not None:
            for line in text.splitlines():
                m = MAKE_TARGET_RE.match(line)
                if m and "%" not in m.group(1):
                    commands.append({"source": makefile, "name": m.group(1), "command": f"make {m.group(1)}"})
            break

    if (text := read("Dockerfile")) is not None:
        for line in text.splitlines():
            m = re.match(r"^\s*(CMD|ENTRYPOINT)\s+(.+)", line)
            if m:
                commands.append({"source": "Dockerfile", "name": m.group(1), "command": m.group(2).strip()})

    if (text := read("Procfile")) is not None:
        for line in text.splitlines():
            m = re.match(r"^([\w-]+):\s*(.+)", line)
            if m:
                commands.append({"source": "Procfile", "name": m.group(1), "command": m.group(2).strip()})

    workflows = root / ".github" / "workflows"
    if workflows.is_dir():
        for wf in sorted(workflows.glob("*.y*ml")):
            rel = str(wf.relative_to(root))
            for line in (read(rel) or "").splitlines():
                m = CI_RUN_RE.match(line)
                if m and m.group(1) not in ("|", ">", "|-", ">-"):  # skip multi-line blocks
                    commands.append({"source": rel, "name": "run", "command": m.group(1)})

    code: list[dict[str, Any]] = []
    for f in _iter_files(root):
        pattern = MAIN_PATTERNS.get(f.suffix.lower())
        if not pattern:
            continue
        try:
            for lineno, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if pattern[0].search(line):
                    code.append({"file": str(f.relative_to(root)), "line": lineno, "kind": pattern[1]})
                    break
        except OSError:
            continue
        if len(code) >= max_results:
            break

    return {
        "commands": commands[:max_results],
        "declared_entry_points": declared[:max_results],
        "code_entry_points": code,
        "truncated": len(commands) > max_results or len(code) >= max_results,
    }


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


def code_history(path: Path, max_commits: int = 30) -> dict[str, Any]:
    """Git history of one file (following renames) or directory: age, change
    frequency, who changed it, and the commit subjects that explain why."""
    path = path.resolve()
    if not path.exists():
        return {"error": f"No such file or directory: {path}"}
    cmd = ["git", "-C", str(path if path.is_dir() else path.parent), "log",
           "--format=%h%x1f%ad%x1f%an%x1f%s", "--date=short"]
    if path.is_file():
        cmd.append("--follow")
    try:
        out = subprocess.run(cmd + ["--", str(path)], capture_output=True, text=True,
                             timeout=30, check=True).stdout
    except subprocess.CalledProcessError as exc:
        return {"error": f"git log failed: {exc.stderr.strip() or exc}"}
    except (subprocess.SubprocessError, FileNotFoundError) as exc:
        return {"error": f"git log failed: {exc}"}
    entries = []
    for line in out.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 4:
            entries.append(dict(zip(("hash", "date", "author", "subject"), parts)))
    if not entries:
        return {"error": f"No git history for {path}"}
    authors = Counter(e["author"] for e in entries)
    return {
        "path": str(path),
        "commits": len(entries),
        "first_change": entries[-1]["date"],
        "last_change": entries[0]["date"],
        "authors": [{"name": n, "commits": c} for n, c in authors.most_common(5)],
        "recent": entries[:max_commits],
        "truncated": len(entries) > max_commits,
    }


def _python_function_metrics(tree: ast.AST) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []

    def measure(fn: ast.AST) -> tuple[int, int]:
        decisions = 0
        deepest = 0

        def visit(node: ast.AST, depth: int) -> None:
            nonlocal decisions, deepest
            for child in ast.iter_child_nodes(node):
                if isinstance(child, _PY_SCOPES):
                    continue  # nested functions and classes are measured on their own
                if isinstance(child, _PY_DECISIONS):
                    decisions += 1
                elif isinstance(child, ast.BoolOp):
                    decisions += len(child.values) - 1
                elif isinstance(child, ast.comprehension):
                    decisions += 1 + len(child.ifs)
                child_depth = depth
                is_elif = isinstance(node, ast.If) and node.orelse == [child]
                if isinstance(child, _PY_NESTING) and not is_elif:
                    child_depth = depth + 1
                    deepest = max(deepest, child_depth)
                visit(child, child_depth)

        visit(fn, 0)
        return decisions + 1, deepest

    def collect(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = prefix + child.name
                complexity, nesting = measure(child)
                results.append({
                    "name": name, "line": child.lineno,
                    "lines": (child.end_lineno or child.lineno) - child.lineno + 1,
                    "complexity": complexity, "max_nesting": nesting,
                })
                collect(child, name + ".")
            elif isinstance(child, ast.ClassDef):
                collect(child, prefix + child.name + ".")
            else:
                collect(child, prefix)

    collect(tree, "")
    return results


def code_metrics(path: Path, top: int = 20) -> dict[str, Any]:
    """Size and branching of code under a file or directory, to find the risky parts."""
    path = path.resolve()
    base = path if path.is_dir() else path.parent
    files = _iter_files(path) if path.is_dir() else [path]
    functions: list[dict[str, Any]] = []
    other: list[dict[str, Any]] = []
    unparseable: list[str] = []
    for f in files:
        suffix = f.suffix.lower()
        if suffix not in LANGUAGE_BY_EXT:
            continue
        rel = str(f.relative_to(base))
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if suffix == ".py":
            try:
                tree = ast.parse(text)
            except SyntaxError:
                unparseable.append(rel)
                continue
            for fn in _python_function_metrics(tree):
                functions.append({"file": rel, **fn})
        else:
            other.append({
                "file": rel, "language": LANGUAGE_BY_EXT[suffix], "lines": text.count("\n") + 1,
                "decision_points": len(DECISION_RE.findall(text)), "gotos": len(GOTO_RE.findall(text)),
            })
    functions.sort(key=lambda f: (f["complexity"], f["lines"]), reverse=True)
    other.sort(key=lambda f: (f["decision_points"], f["lines"]), reverse=True)
    return {
        "functions": functions[:top],
        "files": other[:top],
        "python_functions_measured": len(functions),
        "unparseable": unparseable,
        "note": "Python: cyclomatic complexity and nesting depth from the syntax tree. "
                "Other languages: per-file counts of branch keywords and GO TOs, an approximation.",
    }


def _test_subject(stem: str) -> str:
    """'test_billing', 'billing_test', 'billing.test', 'BillingTest' -> the name under test."""
    stem = re.sub(r"^test_", "", stem)
    stem = re.sub(r"(_test|_spec|\.test|\.spec)$", "", stem)
    stem = re.sub(r"(?<=[a-z0-9])Tests?$", "", stem)
    return stem.lower()


def _is_test_file(rel: Path) -> bool:
    return bool(
        TEST_FILE_RE.search(rel.name)
        or re.search(r"[a-z0-9]Tests?$", rel.stem)
        or TEST_DIRS.intersection(rel.parts[:-1])
    )


def related_tests(root: Path, target: Path, max_results: int = 50) -> dict[str, Any]:
    """Tests that exist for a file or directory: by naming convention, and test files
    that mention it."""
    root, target = root.resolve(), target.resolve()
    stem = target.stem if target.is_file() else target.name
    names = [re.escape(stem)]
    try:
        rel_target = target.relative_to(root)
        if target.suffix == ".py" or target.is_dir():
            dotted = ".".join(rel_target.with_suffix("").parts)
            if "." in dotted:
                names.insert(0, re.escape(dotted))
    except ValueError:
        rel_target = target
    mention = re.compile(r"(?<![\w.])(" + "|".join(names) + r")(?!\w)")

    by_name: list[str] = []
    by_reference: list[dict[str, Any]] = []
    scanned = 0
    for f in _iter_files(root):
        rel = f.relative_to(root)
        if f == target or f.suffix.lower() not in LANGUAGE_BY_EXT or not _is_test_file(rel):
            continue
        scanned += 1
        if _test_subject(f.stem) == stem.lower():
            by_name.append(str(rel))
            continue
        if len(by_reference) >= max_results:
            continue
        try:
            for lineno, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if mention.search(line):
                    by_reference.append({"file": str(rel), "line": lineno})
                    break
        except OSError:
            continue
    return {
        "target": str(rel_target),
        "test_files_scanned": scanned,
        "by_name": sorted(by_name),
        "by_reference": sorted(by_reference, key=lambda r: r["file"]),
        "note": "A test that only mentions the target may not exercise it; read it before relying on it.",
    }


_NAMING_STYLES = [
    ("snake_case", re.compile(r"^[a-z0-9]+(_[a-z0-9]+)+$")),
    ("kebab-case", re.compile(r"^[a-z0-9]+(-[a-z0-9]+)+$")),
    ("camelCase", re.compile(r"^[a-z][a-z0-9]*([A-Z][a-z0-9]*)+$")),
    ("PascalCase", re.compile(r"^[A-Z][a-z0-9]+([A-Z][a-z0-9]*)*$")),
]


def _naming_style(stem: str) -> str | None:
    for name, pattern in _NAMING_STYLES:
        if pattern.match(stem):
            return name
    return None  # a single lowercase word fits every style


def _test_file_pattern(name: str, suffix: str) -> str | None:
    stem = name[: -len(suffix)] if suffix else name
    if stem.startswith("test_"):
        return f"test_*{suffix}"
    for marker in ("_test", ".test", ".spec", "_spec"):
        if stem.endswith(marker):
            return f"*{marker}{suffix}"
    if re.search(r"[a-z0-9]Tests?$", stem):
        return f"*{'Tests' if stem.endswith('Tests') else 'Test'}{suffix}"
    return None


def _indent_style(texts: list[str]) -> str | None:
    tabs = spaces = 0
    widths: Counter[int] = Counter()
    for text in texts:
        smallest = None
        for line in text.splitlines():
            if not line.strip() or line.lstrip().startswith("*"):  # blank, or a /* ... */ comment body
                continue
            if line.startswith("\t"):
                tabs += 1
            elif line.startswith(" "):
                spaces += 1
                n = len(line) - len(line.lstrip(" "))
                smallest = n if smallest is None else min(smallest, n)
        if smallest:
            widths[smallest] += 1
    if not tabs and not spaces:
        return None
    if tabs > spaces:
        return "tabs"
    return f"{widths.most_common(1)[0][0]} spaces" if widths else "spaces"


def _mode(counter: Counter[str]) -> str | None:
    return counter.most_common(1)[0][0] if counter else None


def detect_conventions(root: Path, max_files_per_language: int = 200) -> dict[str, Any]:
    """The conventions new code should follow: test frameworks, linters and
    formatters, and per language the file naming, indentation and test layout."""
    root = root.resolve()
    top_names = {p.name for p in root.iterdir()}

    def read(name: str) -> str:
        try:
            return (root / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    pyproject, setup_cfg, tox_ini = read("pyproject.toml"), read("setup.cfg"), read("tox.ini")
    try:
        pkg = json.loads(read("package.json") or "{}")
    except ValueError:
        pkg = {}
    js_deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
    java_build = read("pom.xml") + read("build.gradle") + read("build.gradle.kts")

    by_language: dict[str, list[Path]] = {}
    for f in _iter_files(root):
        lang = LANGUAGE_BY_EXT.get(f.suffix.lower())
        if lang and len(by_language.setdefault(lang, [])) < max_files_per_language:
            by_language[lang].append(f.relative_to(root))
    all_names = {rel.name for files in by_language.values() for rel in files}

    def has(*names: str) -> bool:
        return any(n in top_names for n in names)

    def has_prefix(prefix: str) -> bool:
        return any(n.startswith(prefix) for n in top_names)

    checks = {
        "pytest": "[tool.pytest" in pyproject or "[tool:pytest]" in setup_cfg or "[pytest]" in tox_ini
                  or has("pytest.ini") or "conftest.py" in all_names,
        "jest": "jest" in js_deps or "jest" in pkg or has_prefix("jest.config"),
        "vitest": "vitest" in js_deps or has_prefix("vitest.config"),
        "mocha": "mocha" in js_deps or has_prefix(".mocharc"),
        "go test": has("go.mod"),
        "cargo test": has("Cargo.toml"),
        "junit": "junit" in java_build.lower(),
        "rspec": has(".rspec") or "rspec" in read("Gemfile"),
        "phpunit": has("phpunit.xml", "phpunit.xml.dist") or "phpunit" in read("composer.json"),
    }
    frameworks = [name for name, found in checks.items() if found]
    if not checks["pytest"] and "Python" in by_language:
        for rel in by_language["Python"]:
            if _is_test_file(rel) and "unittest" in read(str(rel)):
                frameworks.append("unittest")
                break

    tools_found = {
        "ruff": "[tool.ruff" in pyproject or has("ruff.toml", ".ruff.toml"),
        "black": "[tool.black" in pyproject,
        "isort": "[tool.isort" in pyproject or has(".isort.cfg"),
        "flake8": has(".flake8") or "[flake8]" in setup_cfg + tox_ini,
        "mypy": "[tool.mypy" in pyproject or has("mypy.ini") or "[mypy" in setup_cfg,
        "pylint": "[tool.pylint" in pyproject or has(".pylintrc", "pylintrc"),
        "prettier": "prettier" in js_deps or "prettier" in pkg or has_prefix(".prettierrc")
                    or has_prefix("prettier.config"),
        "eslint": "eslint" in js_deps or has_prefix(".eslintrc") or has_prefix("eslint.config"),
        "biome": has("biome.json", "biome.jsonc"),
        "gofmt": has("go.mod"),
        "rustfmt": has("Cargo.toml", "rustfmt.toml", ".rustfmt.toml"),
        "rubocop": has(".rubocop.yml"),
        "clang-format": has(".clang-format"),
        "editorconfig": has(".editorconfig"),
        "pre-commit": has(".pre-commit-config.yaml"),
    }

    languages: dict[str, Any] = {}
    ranked = sorted(by_language.items(), key=lambda kv: len(kv[1]), reverse=True)[:5]
    for lang, files in ranked:
        naming: Counter[str] = Counter()
        patterns: Counter[str] = Counter()
        layout: Counter[str] = Counter()
        source_dirs = {rel.parent for rel in files if not _is_test_file(rel)}
        for rel in files:
            if _is_test_file(rel):
                if pattern := _test_file_pattern(rel.name, rel.suffix):
                    patterns[pattern] += 1
                    if TEST_DIRS.intersection(rel.parts[:-1]):
                        layout["separate test directory"] += 1
                    elif rel.parent in source_dirs:
                        layout["next to source"] += 1
            elif style := _naming_style(rel.stem):
                naming[style] += 1
        texts = []
        for rel in files[:50]:
            try:
                texts.append((root / rel).read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                continue
        languages[lang] = {
            "files": len(files),
            "file_naming": _mode(naming) or "single lowercase words",
            "indent": _indent_style(texts),
            "test_file_pattern": _mode(patterns),
            "test_layout": _mode(layout),
        }

    return {
        "test_frameworks": frameworks,
        "linters_formatters": [name for name, found in tools_found.items() if found],
        "languages": languages,
        "note": "Detected from config files and a sample of source files. Confirm against "
                "1-2 existing files like the one you are about to write.",
    }


# ---------------------------------------------------------------------------
# MCP tool wrappers
# ---------------------------------------------------------------------------

READ_ONLY = {"readOnlyHint": True}


@tool(
    "project_summary",
    "Summarize a codebase: languages, line counts, build manifests, top-level dirs, "
    "largest source files, documentation files and where the tests live. Call this first "
    "when exploring an unfamiliar repository.",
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


@tool(
    "entry_points",
    "Find how a project is run and where execution starts, in any language: build/run/test "
    "commands (package.json scripts, Makefile targets, Dockerfile CMD/ENTRYPOINT, Procfile, "
    "GitHub Actions run steps), declared entry points (package.json main/bin, pyproject "
    "scripts), and main functions in code with file and line. Use it to answer 'how do I "
    "run and test this?' and 'where does execution begin?'.",
    {"path": str},
    annotations=READ_ONLY,
)
async def entry_points_tool(args: dict[str, Any]) -> dict[str, Any]:
    root = _resolve_dir(args.get("path", "."))
    if root is None:
        return _error(f"Not a directory: {args.get('path')}")
    return _text(find_entry_points(root))


@tool(
    "code_history",
    "Git history of a file (following renames) or directory: first and last change, number "
    "of commits, main authors, and recent commit subjects with hashes. Use it to learn how "
    "old code is, how often it changes, and why it was written the way it is.",
    {"path": str},
    annotations=READ_ONLY,
)
async def code_history_tool(args: dict[str, Any]) -> dict[str, Any]:
    result = code_history(_resolve(args.get("path")))
    return _error(result["error"]) if "error" in result else _text(result)


@tool(
    "code_metrics",
    "Measure size and branching under a file or directory to find the riskiest code: "
    "Python functions ranked by cyclomatic complexity, with length and nesting depth; "
    "files in other languages (including COBOL, Fortran, PL/I) ranked by branch-keyword "
    "and GO TO counts.",
    {"path": str},
    annotations=READ_ONLY,
)
async def code_metrics_tool(args: dict[str, Any]) -> dict[str, Any]:
    target = _resolve(args.get("path"))
    if not target.exists():
        return _error(f"No such file or directory: {args.get('path')}")
    return _text(code_metrics(target))


@tool(
    "related_tests",
    "Find the tests that exist for a file or directory: test files named after it "
    "(test_x.py, x_test.go, x.test.ts, XTest.java) and test files that mention it.",
    {"path": str},
    annotations=READ_ONLY,
)
async def related_tests_tool(args: dict[str, Any]) -> dict[str, Any]:
    target = _resolve(args.get("path"))
    if not target.exists():
        return _error(f"No such file or directory: {args.get('path')}")
    return _text(related_tests(_project_root or Path.cwd(), target))


@tool(
    "project_conventions",
    "Detect the conventions new code must follow: test frameworks, linters and formatters "
    "in use, and for each main language the file naming style, indentation, test file "
    "naming pattern and whether tests live next to the source or in a test directory. "
    "Call it before generating code or making repo-wide edits.",
    {"path": str},
    annotations=READ_ONLY,
)
async def conventions_tool(args: dict[str, Any]) -> dict[str, Any]:
    root = _resolve_dir(args.get("path", "."))
    if root is None:
        return _error(f"Not a directory: {args.get('path')}")
    return _text(detect_conventions(root))


ALL_TOOLS = [
    project_summary_tool, entry_points_tool, conventions_tool, dependency_graph_tool, markers_tool,
    hotspots_tool, code_history_tool, code_metrics_tool, related_tests_tool,
]


def build_devtools_server(project_root: Path | None = None):
    if project_root is not None:
        set_project_root(project_root)
    return create_sdk_mcp_server(name=SERVER_NAME, version="0.1.0", tools=ALL_TOOLS)


def devtools_tool_names() -> list[str]:
    """Fully-qualified names as Claude sees them: mcp__<server>__<tool>."""
    return [f"mcp__{SERVER_NAME}__{t.name}" for t in ALL_TOOLS]
