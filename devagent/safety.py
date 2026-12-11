"""Guardrails: a PreToolUse hook that blocks destructive shell commands and
writes outside the project root."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from claude_agent_sdk import HookContext, HookMatcher

# Patterns for shell commands the agent must never run unattended.
BLOCKED_BASH_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Targets: / ~ $HOME ${HOME} *, each optionally followed by / and/or * (e.g. /*, ~/, $HOME/*).
    (re.compile(r"\brm\s+(-{1,2}[a-zA-Z-]*\s+)+(/\*?|~/?\*?|\$\{?HOME\}?/?\*?|\*)(?=\s|$|[;&|])"),
     "recursive delete of root/home/wildcard"),
    (re.compile(r"\bsudo\b"), "privilege escalation"),
    # --force, --force-with-lease, -f, or a +refspec (git push origin +main).
    (re.compile(r"\bgit\s+push\b.*(--force|-f\b|\s\+\S)"), "force push"),
    (re.compile(r"\bgit\s+reset\s+--hard\b"), "hard reset discards work"),
    (re.compile(r"\bgit\s+clean\s+-[a-zA-Z]*f"), "git clean deletes untracked files"),
    (re.compile(r"\bmkfs(\.\w+)?\b|\bdd\s+if="), "disk-level write"),
    (re.compile(r":\(\)\s*\{\s*:\|:&\s*\};:"), "fork bomb"),
    (re.compile(r"(curl|wget)[^|]*\|\s*(sudo\s+)?(ba|z)?sh\b"), "piping a download into a shell"),
    (re.compile(r"\bchmod\s+-R\s+777\b"), "world-writable permissions"),
]

WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


def check_bash_command(command: str) -> str | None:
    """Return a reason string if the command is blocked, else None."""
    for pattern, reason in BLOCKED_BASH_PATTERNS:
        if pattern.search(command):
            return reason
    return None


def check_write_path(file_path: str, project_root: Path) -> str | None:
    """Return a reason string if the path escapes the project root, else None."""
    root = project_root.resolve()
    target = Path(file_path)
    if not target.is_absolute():
        target = root / target
    try:
        target.resolve().relative_to(root)
    except ValueError:
        return f"write outside project root ({root})"
    return None


def _deny(reason: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"Blocked by devagent safety policy: {reason}",
        }
    }


def make_safety_hooks(project_root: Path) -> dict[str, list[HookMatcher]]:
    """Build the hooks mapping for ClaudeAgentOptions.hooks."""

    async def guard_bash(input_data: dict[str, Any], tool_use_id: str | None, context: HookContext) -> dict[str, Any]:
        command = input_data.get("tool_input", {}).get("command", "")
        reason = check_bash_command(command)
        return _deny(reason) if reason else {}

    async def guard_writes(input_data: dict[str, Any], tool_use_id: str | None, context: HookContext) -> dict[str, Any]:
        tool_input = input_data.get("tool_input", {})
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if not path:
            return {}
        reason = check_write_path(path, project_root)
        return _deny(reason) if reason else {}

    return {
        "PreToolUse": [
            HookMatcher(matcher="Bash", hooks=[guard_bash]),
            HookMatcher(matcher="|".join(sorted(WRITE_TOOLS)), hooks=[guard_writes]),
        ]
    }
