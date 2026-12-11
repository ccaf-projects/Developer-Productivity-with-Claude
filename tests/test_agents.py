import json
from pathlib import Path

from devagent.agents import AgentConfig, build_options


def test_read_only_defaults(tmp_path: Path):
    opts = build_options(AgentConfig(project_root=tmp_path))
    assert "Write" in opts.disallowed_tools and "Bash" in opts.disallowed_tools
    assert "Write" not in opts.allowed_tools
    assert "boilerplate-generator" not in opts.agents
    # Headless runs must never wait on a prompt: deny anything not pre-approved.
    assert opts.permission_mode == "dontAsk"
    # Subagents may not exceed the parent's permissions.
    assert "Bash" not in opts.agents["legacy-analyst"].tools
    assert opts.sandbox is None
    assert opts.model == "claude-opus-5-5"
    assert "devtools" in opts.mcp_servers
    assert "mcp__devtools__project_summary" in opts.allowed_tools


def test_writes_enabled(tmp_path: Path):
    opts = build_options(AgentConfig(project_root=tmp_path, allow_writes=True, allow_bash=True))
    assert {"Write", "Edit", "Bash"} <= set(opts.allowed_tools)
    assert opts.disallowed_tools == []
    assert "boilerplate-generator" in opts.agents
    assert opts.permission_mode == "dontAsk"
    assert "Bash" in opts.agents["legacy-analyst"].tools
    assert "Bash" in opts.agents["boilerplate-generator"].tools
    assert "mcp__devtools__project_conventions" in opts.agents["boilerplate-generator"].tools
    # Bash runs sandboxed, with no escape hatch.
    assert opts.sandbox["enabled"] is True
    assert opts.sandbox["allowUnsandboxedCommands"] is False


def test_external_mcp_config(tmp_path: Path):
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": {"docs": {"type": "http", "url": "http://localhost:9000/mcp"}}}))
    opts = build_options(AgentConfig(project_root=tmp_path, mcp_configs=[cfg]))
    assert opts.mcp_servers["docs"]["url"] == "http://localhost:9000/mcp"
    assert "mcp__docs" in opts.allowed_tools


def test_builtin_tools_match_permissions(tmp_path: Path):
    read_only = build_options(AgentConfig(project_root=tmp_path))
    # The model only sees built-in tools it may use; dontAsk would deny the rest anyway.
    assert read_only.tools == ["Read", "Grep", "Glob", "Agent", "Task"]
    full = build_options(AgentConfig(project_root=tmp_path, allow_writes=True, allow_bash=True))
    assert full.tools == ["Read", "Grep", "Glob", "Write", "Edit", "Bash", "Agent", "Task"]


def test_mcp_is_strict_and_per_tool_allow_list(tmp_path: Path):
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": {
        "jira": {"type": "http", "url": "http://j/mcp", "allowedTools": ["search_issues"]},
    }}))
    opts = build_options(AgentConfig(project_root=tmp_path, mcp_configs=[cfg]))
    # Only the servers devagent passes in: no user, claude.ai or plugin servers.
    assert opts.strict_mcp_config is True
    assert "mcp__jira__search_issues" in opts.allowed_tools
    assert "mcp__jira" not in opts.allowed_tools
    assert "allowedTools" not in opts.mcp_servers["jira"]


def test_multiple_configs_later_wins(tmp_path: Path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps({"docs": {"type": "http", "url": "http://a"}, "wiki": {"command": "wiki"}}))
    b.write_text(json.dumps({"docs": {"type": "http", "url": "http://b"}}))
    opts = build_options(AgentConfig(project_root=tmp_path, mcp_configs=[a, b]))
    assert opts.mcp_servers["docs"]["url"] == "http://b"
    assert "wiki" in opts.mcp_servers


def test_project_mcp_is_opt_in(tmp_path: Path):
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"repo-db": {"command": "db-mcp"}}}))
    assert "repo-db" not in build_options(AgentConfig(project_root=tmp_path)).mcp_servers
    opts = build_options(AgentConfig(project_root=tmp_path, project_mcp=True))
    assert opts.mcp_servers["repo-db"] == {"command": "db-mcp"}
    assert "mcp__repo-db" in opts.allowed_tools


def test_resume_session(tmp_path: Path):
    assert build_options(AgentConfig(project_root=tmp_path)).resume is None
    opts = build_options(AgentConfig(project_root=tmp_path, resume="abc-123"))
    assert opts.resume == "abc-123"


def test_writes_without_bash(tmp_path: Path):
    opts = build_options(AgentConfig(project_root=tmp_path, allow_writes=True))
    assert "Bash" not in opts.agents["boilerplate-generator"].tools
