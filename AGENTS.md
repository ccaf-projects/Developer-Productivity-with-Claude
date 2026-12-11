# AGENTS.md

This file provides guidance to Codex and other coding agents when working with code in this repository. It matches `CLAUDE.md`; keep the two in sync.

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
1. `cli.resolve_permissions()` decides per subcommand whether writes and Bash are allowed (least privilege: `explore` is read-only, `explain` adds Bash, `scaffold` and `automate` add writes and Bash, `scaffold --no-run` drops Bash, `--dry-run` drops both, and `chat` takes opt-in flags).
2. `agents.build_options()` turns those flags into `allowed_tools`/`disallowed_tools`. `permission_mode` is always `"dontAsk"`, so anything not pre-approved is denied rather than waiting on a prompt. When Bash is on, it runs in the OS `sandbox`, which the model cannot opt out of. Each subagent's `tools` list in `SUBAGENTS` is a separate allow-list, so `build_options()` removes disallowed tools from it, and drops `boilerplate-generator` when writes are off.
3. `safety.make_safety_hooks()` registers `PreToolUse` hooks that deny dangerous Bash commands (`BLOCKED_BASH_PATTERNS`) and any write that resolves outside the project root, whatever the tool permissions say.

The list of write tools is kept in two places: `agents.BUILTIN_WRITE_TOOLS` (plus the literal `MultiEdit`/`NotebookEdit` in `build_options()`) and `safety.WRITE_TOOLS`. Update both. A new subcommand must be added to the sets in `cli.resolve_permissions()` (and to `tests/test_cli.py`) and to the `prompts` dict in `cli.main()`, and it needs a template in `tasks.py`.

**MCP tool naming:** Claude sees MCP tools as `mcp__<server>__<tool>`. The in-process server is named `devtools` (`tools.SERVER_NAME`). Use `devtools_tool_names()` instead of hard-coding names. External servers are loaded by `mcp.load_mcp_config()`, which validates them, expands `${VAR}` and strips devagent's own `allowedTools` key. They are allowed with a server-level wildcard, `mcp__<name>`, or per tool when `allowedTools` is set. `strict_mcp_config=True`, so only servers devagent passes are loaded. `ClaudeAgentOptions.tools` limits the built-in tools the model sees to those the run allows.

`devagent tools` connects with `ClaudeSDKClient` and calls `get_mcp_status()` without sending a prompt. It costs no API usage, so use it to check tool and MCP changes against the real CLI.

**Custom tools (`tools.py`)** are split into pure functions (`summarize_project`, `find_entry_points`, `detect_conventions`, `python_import_graph`, `scan_markers`, `git_hotspots`, `code_history`, `code_metrics`, `related_tests`) and thin `@tool` async wrappers. The wrappers return `{"content": [{"type": "text", ...}]}` and add `"is_error": True` on failure. Tests call the pure functions directly and call the wrappers through `<tool>.handler(args)`. To add a tool, write both parts and append the wrapper to `ALL_TOOLS`. File walks skip `IGNORED_DIRS`. A relative `path` argument resolves against the project root that `build_devtools_server(root)` stores (`set_project_root`), not the process's working directory.

`workspace.py` snapshots `git status` (with content hashes) before and after a run that can write, so the CLI reports the files the run changed and leaves out edits the user had already made.

## SDK notes

- The default model is `claude-opus-5-5` (`agents.DEFAULT_MODEL`). Effort defaults to `"high"` (`AgentConfig.effort`) and is passed through `ClaudeAgentOptions.effort`.
- The system prompt uses the `claude_code` preset with `SYSTEM_PROMPT_APPEND`. `setting_sources=["project"]` makes the agent load the *target* repo's `CLAUDE.md` and `.claude/settings.json`.
- The subagent delegation tool is allowed under both `"Agent"` (current Claude Code) and `"Task"` (older releases).
- When you change SDK usage, check field names against the installed package source (`.venv/lib/python3.*/site-packages/claude_agent_sdk/types.py`) rather than relying on memory, because the SDK changes quickly.
