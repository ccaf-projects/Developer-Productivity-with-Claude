import io
from pathlib import Path

from claude_agent_sdk import SystemMessage

from devagent.agents import AgentConfig, build_options
from devagent.runner import Renderer, tool_report


def test_renderer_always_warns_about_failed_mcp_servers():
    out = io.StringIO()
    Renderer(out=out, verbose=False).render(SystemMessage(subtype="init", data={"mcp_servers": [
        {"name": "devtools", "status": "connected"},
        {"name": "docs", "status": "failed"},
        {"name": "jira", "status": "needs-auth"},
    ]}))
    text = out.getvalue()
    assert "docs" in text and "failed" in text and "jira" in text
    assert "devtools" not in text


def test_tool_report(tmp_path: Path):
    opts = build_options(AgentConfig(project_root=tmp_path))
    opts.allowed_tools.append("mcp__jira__search_issues")
    status = {"mcpServers": [
        {"name": "devtools", "status": "connected", "tools": [{"name": "project_summary"}]},
        {"name": "docs", "status": "failed", "error": "connection refused"},
        {"name": "jira", "status": "connected", "tools": [{"name": "search_issues"}, {"name": "create_issue"}]},
    ]}
    lines, ok = tool_report(opts, status)
    text = "\n".join(lines)
    assert not ok
    assert "Read, Grep, Glob" in text
    assert "codebase-explorer" in text
    assert "connection refused" in text
    assert "search_issues" in text
    assert "create_issue (not allowed)" in text
    assert "project_summary (not allowed)" not in text
