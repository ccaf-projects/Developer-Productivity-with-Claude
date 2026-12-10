import json
import subprocess
from pathlib import Path

import pytest

from devagent.tools import (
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
