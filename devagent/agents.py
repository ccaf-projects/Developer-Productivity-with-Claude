"""Agent configuration: system prompt, specialist subagents, and the
ClaudeAgentOptions builder used by every command."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from claude_agent_sdk import AgentDefinition, ClaudeAgentOptions

from .mcp import McpServer, load_mcp_config
from .safety import make_safety_hooks
from .tools import SERVER_NAME, build_devtools_server, devtools_tool_names

DEFAULT_MODEL = "claude-opus-5-5"

BUILTIN_READ_TOOLS = ["Read", "Grep", "Glob"]
BUILTIN_WRITE_TOOLS = ["Write", "Edit"]
# Subagent delegation tool: "Agent" in current Claude Code, "Task" in older releases.
DELEGATION_TOOLS = ["Agent", "Task"]

SYSTEM_PROMPT_APPEND = """
You are devagent, a developer-productivity assistant for engineers working in
codebases they did not write.

How to work:
- Orient before reading deeply: start with the devtools project_summary and
  entry_points tools, then use Glob/Grep to locate the code that matters. Read
  files selectively.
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
            "documented code does, why it is that way (from git history), its hidden "
            "assumptions, risks and test coverage. Give it one area at a time."
        ),
        prompt=(
            "You explain legacy systems. For the code you are given: describe its "
            "behaviour and the business rules it enforces in plain language, list implicit "
            "assumptions and side effects, and flag dead code, risky patterns and missing "
            "tests. Use code_history to explain why code looks the way it does (cite commit "
            "hashes), code_metrics to find the riskiest functions, and related_tests to see "
            "what is covered. Cite `path:line` and mark inferences. You never modify files."
        ),
        tools=BUILTIN_READ_TOOLS + ["Bash"] + devtools_tool_names(),
    ),
    "boilerplate-generator": AgentDefinition(
        description=(
            "Generates new files (modules, endpoints, tests, configs) that match the "
            "repository's existing conventions."
        ),
        prompt=(
            "You generate boilerplate. First call project_conventions and find 1-2 existing "
            "examples of the same kind of file in the repository, then mirror their "
            "structure, naming, imports and test style. Write working code with tests, not "
            "stubs. If you can run commands, run the formatter and the new tests and fix "
            "failures. List every file you created or changed."
        ),
        # Bash is removed by build_options() when the run does not allow it.
        tools=BUILTIN_READ_TOOLS + BUILTIN_WRITE_TOOLS + ["Bash"] + devtools_tool_names(),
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
    mcp_configs: list[Path] = field(default_factory=list)  # --mcp-config, later files win
    project_mcp: bool = False  # also load the target repo's .mcp.json (it can run commands)
    extra_system_prompt: str | None = None
    extra_mcp_servers: dict[str, Any] = field(default_factory=dict)
    resume: str | None = None  # session ID to continue, e.g. from a previous explore run


def external_mcp_servers(cfg: AgentConfig) -> dict[str, McpServer]:
    """External MCP servers for a run. Raises McpConfigError for a bad config."""
    servers: dict[str, McpServer] = {}
    paths = list(cfg.mcp_configs)
    project_file = cfg.project_root / ".mcp.json"
    if cfg.project_mcp and project_file.is_file():
        paths.insert(0, project_file)  # explicit --mcp-config files override the repo's
    for path in paths:
        servers.update(load_mcp_config(path))
    return servers


def build_options(cfg: AgentConfig) -> ClaudeAgentOptions:
    root = cfg.project_root.resolve()

    external = external_mcp_servers(cfg)
    mcp_servers: dict[str, Any] = {SERVER_NAME: build_devtools_server(root)}
    mcp_servers.update({name: server.config for name, server in external.items()})
    mcp_servers.update(cfg.extra_mcp_servers)

    # The built-in tools the model sees at all. Anything else would only be denied.
    builtin = list(BUILTIN_READ_TOOLS)
    disallowed: list[str] = []
    if cfg.allow_writes:
        builtin += BUILTIN_WRITE_TOOLS
    else:
        disallowed += BUILTIN_WRITE_TOOLS + ["MultiEdit", "NotebookEdit"]
    if cfg.allow_bash:
        builtin.append("Bash")
    else:
        disallowed.append("Bash")
    builtin += DELEGATION_TOOLS

    allowed = builtin + devtools_tool_names()
    # External MCP tools: the server's allowedTools list, or every tool on the server.
    for name, server in external.items():
        allowed += server.permission_names(name)
    allowed += [f"mcp__{name}" for name in cfg.extra_mcp_servers if name not in external]

    # A subagent's `tools` list is its own allow-list, so trim it to what the
    # parent may use; a subagent left with no write tools is dropped.
    forbidden = set(disallowed)
    agents = {
        name: replace(agent, tools=[t for t in agent.tools if t not in forbidden])
        for name, agent in SUBAGENTS.items()
        if not (name == "boilerplate-generator" and not cfg.allow_writes)
    }

    system_append = SYSTEM_PROMPT_APPEND
    if cfg.extra_system_prompt:
        system_append += "\n\n" + cfg.extra_system_prompt

    return ClaudeAgentOptions(
        cwd=str(root),
        tools=builtin,
        model=cfg.model,
        effort=cfg.effort,
        system_prompt={"type": "preset", "preset": "claude_code", "append": system_append},
        allowed_tools=allowed,
        disallowed_tools=disallowed,
        # Runs are unattended: anything not in allowed_tools is denied, never prompted.
        permission_mode="dontAsk",
        # The hooks' write guard cannot see shell redirects (`echo > ~/x`), so
        # Bash runs in the OS sandbox, which limits writes to the project, and
        # the model may not opt out of it with dangerouslyDisableSandbox.
        sandbox={"enabled": True, "allowUnsandboxedCommands": False} if cfg.allow_bash else None,
        mcp_servers=mcp_servers,
        # Only the servers above: not the user's own, claude.ai connectors, plugins or the
        # repo's .mcp.json (that one only through project_mcp, which loads it explicitly).
        strict_mcp_config=True,
        agents=agents,
        hooks=make_safety_hooks(root),
        max_turns=cfg.max_turns,
        max_budget_usd=cfg.max_budget_usd,
        resume=cfg.resume,
        # Load CLAUDE.md and project settings so the agent respects repo conventions.
        setting_sources=["project"],
    )
