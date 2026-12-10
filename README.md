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
devagent explore -C ~/src/some-repo --focus "payment processing"
devagent explain -C ~/src/legacy-app src/billing/invoice_calc.py
devagent scaffold -C ~/src/api "a CRUD REST endpoint for invoices, with tests"
devagent automate -C ~/src/api "add type hints to every function in utils/"
devagent chat -C ~/src/some-repo                 # read-only Q&A
devagent chat -C ~/src/some-repo --allow-writes --allow-bash
```

Common flags: `--model` (default `claude-opus-5-5`), `--effort low|medium|high|xhigh|max`, `--max-turns`, `--budget USD`, `--mcp-config FILE`, `-v`.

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
| scaffold | ✓ | ✓ |   |
| automate | ✓ | ✓ | ✓ |
| chat     | ✓ | `--allow-writes` | `--allow-bash` |

On top of that, the safety hooks in `safety.py` run before every tool call. They deny `sudo`, `rm -rf /`, force pushes, `git reset --hard`, `curl | sh` and similar commands, and any write that resolves outside `--project`.

### Custom MCP tools (`mcp__devtools__*`)

| Tool | Purpose |
|---|---|
| `project_summary` | Languages, line counts, manifests, top-level dirs, largest files |
| `python_dependency_graph` | Internal import graph and the most depended-on modules |
| `find_code_markers` | TODO / FIXME / HACK / XXX / DEPRECATED markers with locations |
| `git_hotspots` | Files with the most churn in git history |

### Subagents

- `codebase-explorer`: read-only architecture mapping
- `legacy-analyst`: read-only legacy code analysis (can run read-only shell commands)
- `boilerplate-generator`: writes new files that mirror existing conventions (only available when writes are allowed)

### External MCP servers

Pass `--mcp-config` a JSON file in the standard `{"mcpServers": {...}}` shape (see `mcp_servers.example.json`). Each server's tools are allowed with a server-level wildcard (`mcp__<name>`). The agent also loads the target project's `.claude/settings.json` and `CLAUDE.md` (`setting_sources=["project"]`).

## Extending

- **New tool:** add an `@tool` function in `tools.py` and append it to `ALL_TOOLS`.
- **New workflow:** add a prompt template in `tasks.py` and a subcommand in `cli.py`.
- **New specialist:** add an `AgentDefinition` to `SUBAGENTS` in `agents.py`.

## Tests

```bash
pytest
```

The tests cover the safety policy, the analysis tools, and the options builder. They make no API calls.
