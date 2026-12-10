import json
from pathlib import Path

from devagent.agents import AgentConfig, build_options


def test_read_only_defaults(tmp_path: Path):
    opts = build_options(AgentConfig(project_root=tmp_path))
    assert "Write" in opts.disallowed_tools and "Bash" in opts.disallowed_tools
    assert "Write" not in opts.allowed_tools
    assert "boilerplate-generator" not in opts.agents
    assert opts.permission_mode == "default"
    assert opts.model == "claude-opus-5-5"
    assert "devtools" in opts.mcp_servers
    assert "mcp__devtools__project_summary" in opts.allowed_tools


def test_writes_enabled(tmp_path: Path):
    opts = build_options(AgentConfig(project_root=tmp_path, allow_writes=True, allow_bash=True))
    assert {"Write", "Edit", "Bash"} <= set(opts.allowed_tools)
    assert opts.disallowed_tools == []
    assert "boilerplate-generator" in opts.agents
    assert opts.permission_mode == "acceptEdits"


def test_external_mcp_config(tmp_path: Path):
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": {"docs": {"type": "http", "url": "http://localhost:9000/mcp"}}}))
    opts = build_options(AgentConfig(project_root=tmp_path, mcp_config=cfg))
    assert opts.mcp_servers["docs"]["url"] == "http://localhost:9000/mcp"
    assert "mcp__docs" in opts.allowed_tools
