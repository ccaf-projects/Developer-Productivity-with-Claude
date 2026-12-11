import json
from pathlib import Path

import pytest

from devagent.mcp import McpConfigError, expand_env, load_mcp_config


def _cfg(tmp_path: Path, data) -> Path:
    p = tmp_path / "mcp.json"
    p.write_text(json.dumps(data))
    return p


def test_expand_env():
    env = {"TOKEN": "s3cret"}
    assert expand_env("Bearer ${TOKEN}", env, "x") == "Bearer s3cret"
    assert expand_env("http://localhost:${PORT:-9000}/mcp", env, "x") == "http://localhost:9000/mcp"
    with pytest.raises(McpConfigError, match="MISSING"):
        expand_env("${MISSING}", env, "docs.url")


def test_load_expands_env_and_splits_allowed_tools(tmp_path: Path):
    path = _cfg(tmp_path, {"mcpServers": {
        "jira": {
            "type": "http", "url": "https://jira.example/mcp",
            "headers": {"Authorization": "Bearer ${JIRA_TOKEN}"},
            "allowedTools": ["search_issues", "get_issue"],
        },
        "docs": {"command": "docs-server", "args": ["--root", "${HOME_DIR:-/srv}"]},
    }})
    servers = load_mcp_config(path, env={"JIRA_TOKEN": "abc"})
    assert servers["jira"].config == {"type": "http", "url": "https://jira.example/mcp",
                                      "headers": {"Authorization": "Bearer abc"}}
    assert servers["jira"].allowed_tools == ["search_issues", "get_issue"]
    assert servers["docs"].config["args"] == ["--root", "/srv"]
    assert servers["docs"].allowed_tools is None


def test_bare_mapping_accepted(tmp_path: Path):
    servers = load_mcp_config(_cfg(tmp_path, {"docs": {"type": "sse", "url": "http://x/sse"}}), env={})
    assert servers["docs"].config["type"] == "sse"


@pytest.mark.parametrize("servers, message", [
    ({"docs": {"args": []}}, "command"),
    ({"docs": {"type": "http"}}, "url"),
    ({"docs": {"type": "websocket", "url": "ws://x"}}, "type"),
    ({"my docs": {"command": "x"}}, "name"),
    ({"devtools": {"command": "x"}}, "reserved"),
    ({"docs": {"command": "x", "allowedTools": "search"}}, "allowedTools"),
    ({"docs": {"command": "x", "args": [1]}}, "args"),
])
def test_invalid_configs(tmp_path: Path, servers, message):
    with pytest.raises(McpConfigError, match=message):
        load_mcp_config(_cfg(tmp_path, {"mcpServers": servers}), env={})


def test_invalid_json(tmp_path: Path):
    p = tmp_path / "mcp.json"
    p.write_text("{not json")
    with pytest.raises(McpConfigError, match="JSON"):
        load_mcp_config(p, env={})
