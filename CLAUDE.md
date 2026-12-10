# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

`devagent` is a CLI developer-productivity agent (explore codebases, explain legacy code, scaffold boilerplate, automate tasks) built on the Python **Claude Agent SDK** (`claude-agent-sdk`, which drives the Claude Code CLI as a subprocess). Python ≥ 3.10; the local venv is `.venv`.

## Commands

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"   # setup
.venv/bin/pytest                                              # all tests (no API calls)
.venv/bin/pytest tests/test_tools.py::test_import_graph      # single test
.venv/bin/devagent explore -C <repo> -v                       # live run (costs API usage)
```

There is no linter or formatter configured. pytest runs with `asyncio_mode = "auto"`, so `async def test_*` functions need no decorator.

## Architecture

The flow is: `cli.py` → `AgentConfig` → `agents.build_options()` → `ClaudeAgentOptions` → `runner.run_task()` (one-shot `query()`) or `runner.run_chat()` (`ClaudeSDKClient`). Prompt text for each workflow lives in `tasks.py`.

**Permissions are set in three places that must stay consistent:**
1. `cli.main()` decides per subcommand whether writes and Bash are allowed (least privilege: `explore` is read-only, `explain` adds Bash, `scaffold` adds writes, `automate` adds both, and `chat` takes opt-in flags).
2. `agents.build_options()` turns those flags into `allowed_tools`/`disallowed_tools` and `permission_mode`, and drops the `boilerplate-generator` subagent when writes are off. Each subagent's `tools` list in `SUBAGENTS` is a separate allow-list.
3. `safety.make_safety_hooks()` registers `PreToolUse` hooks that deny dangerous Bash commands (`BLOCKED_BASH_PATTERNS`) and any write that resolves outside the project root, whatever the tool permissions say.

**MCP tool naming:** Claude sees MCP tools as `mcp__<server>__<tool>`. The in-process server is named `devtools` (`tools.SERVER_NAME`). Use `devtools_tool_names()` instead of hard-coding names. External servers from `--mcp-config` are allowed with a server-level wildcard, `mcp__<name>`.

**Custom tools (`tools.py`)** are split into pure functions (`summarize_project`, `python_import_graph`, `scan_markers`, `git_hotspots`) and thin `@tool` async wrappers. The wrappers return `{"content": [{"type": "text", ...}]}` and add `"is_error": True` on failure. Tests call the pure functions directly and call the wrappers through `<tool>.handler(args)`. To add a tool, write both parts and append the wrapper to `ALL_TOOLS`. File walks skip `IGNORED_DIRS`.

## SDK notes

- The default model is `claude-opus-5-5` (`agents.DEFAULT_MODEL`). Effort is passed through `ClaudeAgentOptions.effort`.
- The system prompt uses the `claude_code` preset with `SYSTEM_PROMPT_APPEND`. `setting_sources=["project"]` makes the agent load the *target* repo's `CLAUDE.md` and `.claude/settings.json`.
- The subagent delegation tool is allowed under both `"Agent"` (current Claude Code) and `"Task"` (older releases).
- When you change SDK usage, check field names against the installed package source (`.venv/lib/python3.*/site-packages/claude_agent_sdk/types.py`) rather than relying on memory, because the SDK changes quickly.
