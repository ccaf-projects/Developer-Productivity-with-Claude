"""Agent configuration: system prompt, specialist subagents, and the
ClaudeAgentOptions builder used by every command."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from claude_agent_sdk import AgentDefinition, ClaudeAgentOptions

from .safety import make_safety_hooks
from .tools import SERVER_NAME, build_devtools_server, devtools_tool_names

DEFAULT_MODEL = "claude-opus-5-5"

BUILTIN_READ_TOOLS = ["Read", "Grep", "Glob"]
BUILTIN_WRITE_TOOLS = ["Write", "Edit"]

SYSTEM_PROMPT_APPEND = """
You are devagent, a developer-productivity assistant for engineers working in
codebases they did not write.

How to work:
- Orient before reading deeply: start with the devtools project_summary tool,
  then use Glob/Grep to locate the code that matters. Read files selectively.
- Ground every claim in the code. Cite locations as `path:line`.
- When the code is ambiguous or you are inferring intent, say so.
- For generated code, follow the conventions already in the repository
  (naming, layout, test framework, formatting) rather than your own defaults.
- Prefer small, reviewable changes. Never touch files outside the project root.
- When a task is done, finish with a short summary of what you found or changed
  and anything the engineer should verify.
""".strip()

SUBAGENTS: dict[str, AgentDefinition] = {
    "codebase-explorer": AgentDefinition(
        description=(
            "Read-only explorer. Use to map an unfamiliar codebase: architecture, entry "
            "points, data flow, module boundaries, and where a given feature lives."
        ),
        prompt=(
            "You map unfamiliar codebases. Identify entry points, core modules, data "
            "flow, external integrations and build/test setup. Report concisely with "
            "`path:line` references. You never modify files."
        ),
        tools=BUILTIN_READ_TOOLS + devtools_tool_names(),
    ),
    "legacy-analyst": AgentDefinition(
        description=(
            "Read-only analyst for legacy code. Use to explain what old or poorly "
            "documented code does, its hidden assumptions, risks, and how to modernize it."
        ),
        prompt=(
            "You explain legacy systems. For the code you are given: describe its "
            "behaviour in plain language, list implicit assumptions and side effects, "
            "flag dead code, risky patterns and missing tests, and propose an "
            "incremental modernization path (safest steps first). You never modify files."
        ),
        tools=BUILTIN_READ_TOOLS + ["Bash"] + devtools_tool_names(),
    ),
    "boilerplate-generator": AgentDefinition(
        description=(
            "Generates new files (modules, endpoints, tests, configs) that match the "
            "repository's existing conventions."
        ),
        prompt=(
            "You generate boilerplate. First find 1-2 existing examples of the same kind "
            "of file in the repository and mirror their structure, naming, imports and "
            "test style. Then write the new files. List every file you created."
        ),
        tools=BUILTIN_READ_TOOLS + BUILTIN_WRITE_TOOLS,
    ),
}


@dataclass
class AgentConfig:
    project_root: Path
    model: str = DEFAULT_MODEL
    effort: str | None = "high"
    allow_writes: bool = False
    allow_bash: bool = False
    max_turns: int | None = 40
    max_budget_usd: float | None = None
    mcp_config: Path | None = None
    extra_system_prompt: str | None = None
    extra_mcp_servers: dict[str, Any] = field(default_factory=dict)


def load_mcp_config(path: Path) -> dict[str, Any]:
    """Load external MCP servers from a JSON file in the standard
    {"mcpServers": {name: config}} shape (also accepts a bare mapping)."""
    data = json.loads(path.read_text())
    servers = data.get("mcpServers", data)
    if not isinstance(servers, dict):
        raise ValueError(f"{path}: expected an object of MCP server configs")
    return servers


def build_options(cfg: AgentConfig) -> ClaudeAgentOptions:
    root = cfg.project_root.resolve()

    mcp_servers: dict[str, Any] = {SERVER_NAME: build_devtools_server()}
    if cfg.mcp_config:
        mcp_servers.update(load_mcp_config(cfg.mcp_config))
    mcp_servers.update(cfg.extra_mcp_servers)

    # Subagent delegation tool: "Agent" in current Claude Code, "Task" in older releases.
    allowed = BUILTIN_READ_TOOLS + devtools_tool_names() + ["Agent", "Task"]
    disallowed: list[str] = []
    if cfg.allow_writes:
        allowed += BUILTIN_WRITE_TOOLS
    else:
        disallowed += BUILTIN_WRITE_TOOLS + ["MultiEdit", "NotebookEdit"]
    if cfg.allow_bash:
        allowed.append("Bash")
    else:
        disallowed.append("Bash")
    # Tools from external MCP servers are allowed by server-level wildcard.
    allowed += [f"mcp__{name}" for name in mcp_servers if name != SERVER_NAME]

    agents = dict(SUBAGENTS)
    if not cfg.allow_writes:
        agents.pop("boilerplate-generator")

    system_append = SYSTEM_PROMPT_APPEND
    if cfg.extra_system_prompt:
        system_append += "\n\n" + cfg.extra_system_prompt

    return ClaudeAgentOptions(
        cwd=str(root),
        model=cfg.model,
        effort=cfg.effort,
        system_prompt={"type": "preset", "preset": "claude_code", "append": system_append},
        allowed_tools=allowed,
        disallowed_tools=disallowed,
        permission_mode="acceptEdits" if cfg.allow_writes else "default",
        mcp_servers=mcp_servers,
        agents=agents,
        hooks=make_safety_hooks(root),
        max_turns=cfg.max_turns,
        max_budget_usd=cfg.max_budget_usd,
        # Load CLAUDE.md and project settings so the agent respects repo conventions.
        setting_sources=["project"],
    )
