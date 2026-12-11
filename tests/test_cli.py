import pytest

from devagent.cli import _parser, main, resolve_permissions


@pytest.mark.parametrize("command, flags, expected", [
    ("explore", {}, (False, False)),
    ("explain", {}, (False, True)),
    ("scaffold", {}, (True, True)),                     # runs tests/formatters on what it wrote
    ("scaffold", {"no_run": True}, (True, False)),
    ("automate", {}, (True, True)),
    ("automate", {"dry_run": True}, (False, False)),
    ("scaffold", {"dry_run": True}, (False, False)),
    ("chat", {}, (False, False)),
    ("chat", {"allow_writes": True, "allow_bash": True}, (True, True)),
])
def test_resolve_permissions(command, flags, expected):
    assert resolve_permissions(command, **flags) == expected


@pytest.mark.parametrize("argv, command", [
    (["explore"], "explore"),
    (["explain", "src/x.py", "-o", "r.md"], "explain"),
    (["scaffold", "an endpoint", "--no-run", "--dry-run"], "scaffold"),
    (["automate", "add hints", "--dry-run"], "automate"),
    (["chat", "--allow-writes", "--resume", "abc"], "chat"),
    (["tools", "--as", "scaffold"], "tools"),
])
def test_parser_routes_every_subcommand(argv, command):
    assert _parser().parse_args(argv).command == command


def test_mcp_config_is_repeatable():
    args = _parser().parse_args(["explore", "--mcp-config", "a.json", "--mcp-config", "b.json", "--project-mcp"])
    assert [str(p) for p in args.mcp_config] == ["a.json", "b.json"] and args.project_mcp


def test_bad_mcp_config_exits_cleanly(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text('{"mcpServers": {"jira": {"type": "http"}}}')
    assert main(["tools", "-C", str(tmp_path), "--mcp-config", str(bad)]) == 2
    assert "needs a 'url'" in capsys.readouterr().err
