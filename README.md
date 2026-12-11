# Developer-Productivity-with-Claude

`devagent` is a developer productivity agent built on the [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk) (Python). It helps engineers:

- **Explore** unfamiliar codebases with an onboarding tour
- **Explain** legacy systems: behaviour, hidden assumptions, risks, and a modernization plan
- **Scaffold** boilerplate that follows the repository's existing conventions
- **Automate** repetitive tasks, either as one-off changes or reusable scripts

It uses the SDK's built-in tools (`Read`, `Write`, `Edit`, `Bash`, `Grep`, `Glob`), an in-process MCP server with codebase-analysis tools, specialist subagents, and any external MCP servers you configure.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

The Agent SDK runs Claude Code under the hood. It uses your existing Claude Code login, or `ANTHROPIC_API_KEY` if that is set.

## Usage

```bash
devagent explore -C ~/src/some-repo --focus "payment processing" -o ONBOARDING.md
devagent explain -C ~/src/legacy-app src/billing/invoice_calc.py -o invoice_calc.md
devagent scaffold -C ~/src/api "a CRUD REST endpoint for invoices, with tests"
devagent automate -C ~/src/api "add type hints to every function in utils/"
devagent automate -C ~/src/api --dry-run "rename get_user to fetch_user everywhere"   # plan only, nothing changes
devagent chat -C ~/src/some-repo                 # read-only Q&A
devagent chat -C ~/src/some-repo --resume <id>   # follow-up questions on an earlier run (the id is printed at the end)
devagent chat -C ~/src/some-repo --allow-writes --allow-bash
```

Common flags: `--model` (default `claude-opus-5-5`), `--effort low|medium|high|xhigh|max`, `--max-turns`, `--budget USD`, `--mcp-config FILE` (repeatable), `--project-mcp`, `-v`.

## Architecture

```
devagent/
├── cli.py      argparse entry point; picks the least privilege each command needs
├── agents.py   ClaudeAgentOptions builder, system prompt, subagent definitions
├── tasks.py    prompt templates for explore / explain / scaffold / automate
├── tools.py    in-process MCP server "devtools" (@tool + create_sdk_mcp_server)
├── safety.py   PreToolUse hooks: block dangerous Bash and writes outside the project
└── runner.py   query() for one-shot tasks, ClaudeSDKClient for chat, output rendering
```

### Permissions by command

| Command  | Read/Grep/Glob | Write/Edit | Bash |
|----------|:-:|:-:|:-:|
| explore  | ✓ |   |   |
| explain  | ✓ |   | ✓ |
| scaffold | ✓ | ✓ | ✓ (to format and test what it wrote; `--no-run` turns it off) |
| automate | ✓ | ✓ | ✓ |
| chat     | ✓ | `--allow-writes` | `--allow-bash` |

`--dry-run` (scaffold and automate) removes writes and Bash and asks for the plan instead. Bash always runs in the OS sandbox. After a run that can write, devagent lists the files that changed according to git, leaving out edits you had already made.

On top of that, the safety hooks in `safety.py` run before every tool call. They deny `sudo`, `rm -rf /`, force pushes, `git reset --hard`, `curl | sh` and similar commands, and any write that resolves outside `--project`.

### Custom MCP tools (`mcp__devtools__*`)

| Tool | Purpose |
|---|---|
| `project_summary` | Languages, line counts, manifests, top-level dirs, largest files, docs, test locations |
| `project_conventions` | Test frameworks, linters/formatters, and per language the file naming, indentation and test layout |
| `entry_points` | Run/build/test commands (package.json, Makefile, Dockerfile, Procfile, CI) and where execution starts, in any language |
| `python_dependency_graph` | Internal import graph and the most depended-on modules |
| `find_code_markers` | TODO / FIXME / HACK / XXX / DEPRECATED markers with locations |
| `git_hotspots` | Files with the most churn in git history |
| `code_history` | Git history of a file (following renames) or directory: age, authors, commit subjects explaining why |
| `code_metrics` | Python functions ranked by cyclomatic complexity and nesting; other languages (incl. COBOL, Fortran, PL/I) by branch-keyword and GO TO counts |
| `related_tests` | Tests for a file or directory, by naming convention and by mention |

### Subagents

- `codebase-explorer`: read-only architecture mapping
- `legacy-analyst`: read-only legacy code analysis (can run read-only shell commands)
- `boilerplate-generator`: writes new files that mirror existing conventions (only available when writes are allowed)

### External MCP servers

Pass `--mcp-config` a JSON file in the standard `{"mcpServers": {...}}` shape (see `mcp_servers.example.json`). You can repeat the flag, and later files override earlier ones.

- `${VAR}` and `${VAR:-default}` in any string are read from the environment, so tokens stay out of the file.
- By default every tool on a server is allowed. Add `"allowedTools": ["search", ...]` to a server to allow only those tools. This matters for read-only commands like `explore`, because an MCP tool can still change things outside the repository.
- Only the servers you pass are loaded. Your own Claude Code servers, claude.ai connectors and plugin servers are not (`strict_mcp_config`). The target repo's `.mcp.json` is loaded only with `--project-mcp`, because its servers run commands the repository chose.
- A server that fails to connect is reported at the start of every run.

Check what a run would get, without using the API:

```bash
devagent tools --as scaffold --mcp-config mcp.json
```

This lists the built-in tools, the subagents, whether Bash is sandboxed, and each MCP server's status and tools, marking any tool that is not allowed. It exits with 1 if a server did not connect.

The agent also loads the target project's `.claude/settings.json` and `CLAUDE.md` (`setting_sources=["project"]`).

## Extending

- **New tool:** add an `@tool` function in `tools.py` and append it to `ALL_TOOLS`.
- **New workflow:** add a prompt template in `tasks.py` and a subcommand in `cli.py`.
- **New specialist:** add an `AgentDefinition` to `SUBAGENTS` in `agents.py`.

## Tests

```bash
pytest
```

The tests cover the safety policy, the analysis tools, and the options builder. They make no API calls.
