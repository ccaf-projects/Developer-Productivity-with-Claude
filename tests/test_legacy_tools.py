import json
import subprocess
from pathlib import Path

import pytest

from devagent import tools
from devagent.tools import (
    code_history,
    code_history_tool,
    code_metrics,
    find_entry_points,
    project_summary_tool,
    related_tests,
    related_tests_tool,
    set_project_root,
)


def _git(repo: Path, *args: str, author: str = "Ana") -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", f"user.name={author}", "-c", f"user.email={author}@x", *args],
        check=True, capture_output=True,
    )


def test_code_history_follows_renames(tmp_path: Path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "calc.py").write_text("x = 1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "Add interest calculation")
    _git(tmp_path, "mv", "calc.py", "interest.py")
    _git(tmp_path, "commit", "-qm", "Rename module", author="Bo")
    (tmp_path / "interest.py").write_text("x = 2  # regulator rounding rule\n")
    _git(tmp_path, "commit", "-qam", "Round half-even per 2019 audit", author="Bo")

    h = code_history(tmp_path / "interest.py")
    assert h["commits"] == 3
    assert h["recent"][0]["subject"] == "Round half-even per 2019 audit"
    assert h["recent"][-1]["subject"] == "Add interest calculation"
    assert h["authors"][0] == {"name": "Bo", "commits": 2}
    assert h["first_change"] <= h["last_change"]


def test_code_history_outside_git(tmp_path: Path):
    (tmp_path / "a.py").write_text("")
    assert "error" in code_history(tmp_path / "a.py")


def test_code_metrics_python_and_cobol(tmp_path: Path):
    (tmp_path / "billing.py").write_text(
        "class Invoice:\n"
        "    def total(self, items):\n"
        "        t = 0\n"
        "        for i in items:\n"
        "            if i.taxable and i.price > 0:\n"
        "                t += i.price\n"
        "        def helper():\n"
        "            if t:\n"
        "                return 1\n"
        "        return t\n"
        "def simple():\n"
        "    return 1\n"
    )
    (tmp_path / "PAYROLL.cbl").write_text(
        "       PROCEDURE DIVISION.\n"
        "           IF WS-HOURS > 40\n"
        "               PERFORM CALC-OVERTIME\n"
        "           END-IF.\n"
        "           GO TO EXIT-PARA.\n"
    )
    m = code_metrics(tmp_path)
    funcs = {f["name"]: f for f in m["functions"]}
    # for + if + `and` = 3 decision points -> complexity 4; the nested helper is counted on its own.
    assert funcs["Invoice.total"]["complexity"] == 4
    assert funcs["Invoice.total"]["max_nesting"] == 2
    assert funcs["Invoice.total"]["lines"] == 9
    assert funcs["Invoice.total.helper"]["complexity"] == 2
    assert funcs["simple"]["complexity"] == 1
    assert m["functions"][0]["name"] == "Invoice.total"
    cobol = m["files"][0]
    assert cobol["file"] == "PAYROLL.cbl"
    assert cobol["decision_points"] == 1 and cobol["gotos"] == 1  # IF only: PERFORM is a call, END-IF is not a branch


def test_related_tests(tmp_path: Path):
    for rel, body in {
        "app/billing.py": "",
        "tests/test_billing.py": "",
        "tests/test_flow.py": "import os\nfrom app.billing import charge\n",
        "tests/test_other.py": "billing_address = 1\n",
        "src/BillingTest.java": "",
    }.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(body)
    r = related_tests(tmp_path, tmp_path / "app" / "billing.py")
    assert set(r["by_name"]) == {"tests/test_billing.py", "src/BillingTest.java"}
    assert r["by_reference"] == [{"file": "tests/test_flow.py", "line": 2}]


def test_cobol_entry_point(tmp_path: Path):
    (tmp_path / "PAYROLL.cbl").write_text("       IDENTIFICATION DIVISION.\n       PROCEDURE DIVISION.\n")
    code = find_entry_points(tmp_path)["code_entry_points"]
    assert code == [{"file": "PAYROLL.cbl", "line": 2, "kind": "cobol procedure division"}]


@pytest.fixture
def project_root(tmp_path: Path):
    set_project_root(tmp_path)
    yield tmp_path
    set_project_root(None)


async def test_relative_paths_resolve_against_project_root(project_root: Path):
    (project_root / "only_here.py").write_text("")
    result = await project_summary_tool.handler({"path": "."})
    assert json.loads(result["content"][0]["text"])["root"] == str(project_root.resolve())


async def test_legacy_tool_wrappers(project_root: Path):
    (project_root / "a.py").write_text("")
    hist = await code_history_tool.handler({"path": "a.py"})
    assert hist.get("is_error") is True  # not a git repo
    rel = await related_tests_tool.handler({"path": "a.py"})
    assert json.loads(rel["content"][0]["text"])["by_name"] == []
    missing = await related_tests_tool.handler({"path": "nope.py"})
    assert missing["is_error"] is True
