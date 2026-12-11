import subprocess
from pathlib import Path

from devagent.workspace import changed_files, snapshot


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


def test_changed_files_ignores_preexisting_edits(tmp_path: Path):
    _git(tmp_path, "init", "-q")
    for name in ("a.py", "keep.py", "gone.py"):
        (tmp_path / name).write_text("1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "init")
    (tmp_path / "dirty.py").write_text("mine\n")          # user's own uncommitted work
    (tmp_path / "b.py").write_text("draft\n")

    before = snapshot(tmp_path)
    assert set(before) == {"dirty.py", "b.py"}

    (tmp_path / "a.py").write_text("2\n")                  # agent modifies a tracked file
    (tmp_path / "new" ).mkdir()
    (tmp_path / "new" / "c.py").write_text("x\n")          # agent creates a file
    (tmp_path / "b.py").write_text("draft v2\n")           # agent edits an already-dirty file
    (tmp_path / "gone.py").unlink()                        # agent deletes a file

    changes = changed_files(before, snapshot(tmp_path))
    assert changes == [("modified", "a.py"), ("modified", "b.py"), ("deleted", "gone.py"), ("created", "new/c.py")]


def test_snapshot_outside_git(tmp_path: Path):
    assert snapshot(tmp_path) is None
