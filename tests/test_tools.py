import json
import subprocess
from pathlib import Path

import pytest

from devagent.tools import (
    entry_points_tool,
    find_entry_points,
    git_hotspots,
    project_summary_tool,
    python_import_graph,
    scan_markers,
    summarize_project,
)


@pytest.fixture
def sample_repo(tmp_path: Path) -> Path:
    pkg = tmp_path / "app"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "models.py").write_text("class User:\n    pass\n")
    (pkg / "service.py").write_text(
        "from app.models import User\nfrom . import models\nimport os\n# TODO: add caching\n"
    )
    (tmp_path / "main.py").write_text("import app.service\n# FIXME broken on windows\n")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")
    nm = tmp_path / "node_modules"
    nm.mkdir()
    (nm / "ignored.js").write_text("// TODO ignored\n")
    return tmp_path


def test_summarize_project(sample_repo):
    s = summarize_project(sample_repo)
    assert s["manifests"] == ["pyproject.toml"]
    assert s["languages"][0]["language"] == "Python"
    assert s["languages"][0]["files"] == 4
    assert "node_modules/" not in s["top_level_dirs"]


def test_import_graph(sample_repo):
    g = python_import_graph(sample_repo)
    assert g["graph"]["app.service"] == ["app", "app.models"]
    assert g["graph"]["main"] == ["app.service"]
    assert "os" not in g["graph"]["app.service"]


def test_scan_markers_skips_ignored_dirs(sample_repo):
    m = scan_markers(sample_repo)
    assert m["counts"] == {"TODO": 1, "FIXME": 1}
    assert all("node_modules" not in r["file"] for r in m["markers"])


def test_git_hotspots(sample_repo):
    run = lambda *a: subprocess.run(["git", "-C", str(sample_repo), *a], check=True, capture_output=True)
    run("init", "-q")
    run("-c", "user.email=t@t", "-c", "user.name=t", "add", ".")
    run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
    (sample_repo / "main.py").write_text("print(1)\n")
    run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "edit")
    h = git_hotspots(sample_repo)
    assert h["hotspots"][0] == {"path": "main.py", "commits": 2}


async def test_mcp_tool_wrapper(sample_repo):
    result = await project_summary_tool.handler({"path": str(sample_repo)})
    payload = json.loads(result["content"][0]["text"])
    assert payload["total_files"] >= 5

    bad = await project_summary_tool.handler({"path": str(sample_repo / "nope")})
    assert bad["is_error"] is True


@pytest.fixture
def polyglot_repo(tmp_path: Path) -> Path:
    files = {
        "package.json": json.dumps({
            "main": "src/index.js",
            "bin": {"cli": "bin/cli.js"},
            "scripts": {"test": "jest", "start": "node src/index.js"},
        }),
        "pyproject.toml": "[project]\nname = 'x'\n\n[project.scripts]\nmytool = \"pkg.cli:main\"\n\n[tool.pytest]\n",
        "Makefile": ".PHONY: test\nVAR := 1\ntest:\n\tpytest\nbuild: deps\n\tgo build\n",
        "Dockerfile": "FROM python:3.12\nCMD [\"python\", \"-m\", \"pkg\"]\n",
        ".github/workflows/ci.yml": "jobs:\n  t:\n    steps:\n      - run: make test\n      - run: |\n          echo multi\n",
        "pkg/__init__.py": "",
        "pkg/cli.py": "def main():\n    pass\nif __name__ == \"__main__\":\n    main()\n",
        "cmd/server/main.go": "package main\n\nfunc main() {}\n",
        "README.md": "# x\n",
        "docs/arch.md": "",
        "tests/test_cli.py": "",
        "src/app.test.ts": "",
    }
    for rel, body in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return tmp_path


def test_find_entry_points(polyglot_repo):
    e = find_entry_points(polyglot_repo)
    commands = {(c["source"], c["name"]): c["command"] for c in e["commands"]}
    assert commands[("package.json", "test")] == "jest"
    assert commands[("Makefile", "test")] == "make test"
    assert commands[("Makefile", "build")] == "make build"
    assert ("Makefile", "VAR") not in commands and ("Makefile", ".PHONY") not in commands
    assert commands[("Dockerfile", "CMD")] == '["python", "-m", "pkg"]'
    assert commands[(".github/workflows/ci.yml", "run")] == "make test"
    assert all(c["command"] != "|" for c in e["commands"])

    declared = {(d["source"], d["name"]): d["target"] for d in e["declared_entry_points"]}
    assert declared[("package.json", "main")] == "src/index.js"
    assert declared[("package.json", "bin:cli")] == "bin/cli.js"
    assert declared[("pyproject.toml", "mytool")] == "pkg.cli:main"

    code = {(c["file"], c["line"]) for c in e["code_entry_points"]}
    assert ("pkg/cli.py", 3) in code
    assert ("cmd/server/main.go", 3) in code


def test_summary_lists_docs_and_tests(polyglot_repo):
    s = summarize_project(polyglot_repo)
    assert "README.md" in s["docs"] and "docs/" in s["docs"]
    assert s["tests"]["files"] == 2
    assert set(s["tests"]["locations"]) == {"tests", "src"}


async def test_entry_points_wrapper(polyglot_repo):
    result = await entry_points_tool.handler({"path": str(polyglot_repo)})
    assert "make test" in result["content"][0]["text"]
