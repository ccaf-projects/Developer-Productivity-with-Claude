"""What a run changed, according to git rather than the model's own summary.

`snapshot()` records every file git reports as changed or untracked, with a hash
of its content. Comparing the snapshots taken before and after a run gives the
files the run touched, without counting edits the engineer had already made.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

Snapshot = dict[str, tuple[str, "str | None"]]  # path -> (git status code, content hash)


def _git(root: Path, *args: str) -> str | None:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30, check=True
        ).stdout
    except (subprocess.SubprocessError, FileNotFoundError):
        return None


def _hash(path: Path) -> str | None:
    try:
        return hashlib.sha1(path.read_bytes()).hexdigest()
    except OSError:  # deleted, or a directory
        return None


def snapshot(root: Path) -> Snapshot | None:
    """Changed and untracked files under `root`, or None if it is not in a git repository.
    Paths are relative to the repository's top level."""
    top = _git(root, "rev-parse", "--show-toplevel")
    out = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", ".")
    if top is None or out is None:
        return None
    top_dir = Path(top.strip())
    result: Snapshot = {}
    tokens = out.split("\0")
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        if status[0] in "RC":  # renames and copies are followed by the original path
            i += 1
        result[path] = (status, _hash(top_dir / path))
    return result


def changed_files(before: Snapshot, after: Snapshot) -> list[tuple[str, str]]:
    """(change, path) pairs, sorted by path. change is created, modified, deleted or restored."""
    changes = []
    for path in sorted(before.keys() | after.keys()):
        old, new = before.get(path), after.get(path)
        if old == new:
            continue
        if new is None:
            change = "restored"  # was changed before the run, matches the last commit now
        elif new[1] is None:
            change = "deleted"
        elif old is None and new[0] in ("??", "A "):
            change = "created"
        else:
            change = "modified"
        changes.append((change, path))
    return changes
