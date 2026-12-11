"""Loading external MCP server configs for --mcp-config and --project-mcp.

The file format is the standard {"mcpServers": {name: config}} used by Claude
Code's .mcp.json (a bare {name: config} mapping is accepted too), with two
additions:

- ``${VAR}`` and ``${VAR:-default}`` in any string are replaced from the
  environment, so tokens stay out of the file.
- An optional per-server ``"allowedTools": ["tool", ...]`` allows only those
  tools instead of every tool on the server. devagent removes the key before
  passing the config to the SDK.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .tools import SERVER_NAME

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
# The name becomes part of every tool name (mcp__<name>__<tool>).
_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class McpConfigError(ValueError):
    """An MCP config file that cannot be used, with a message that says why."""


@dataclass
class McpServer:
    config: dict[str, Any]  # passed to ClaudeAgentOptions.mcp_servers as is
    allowed_tools: list[str] | None = None  # None: every tool on the server

    def permission_names(self, name: str) -> list[str]:
        if self.allowed_tools is None:
            return [f"mcp__{name}"]  # server-level wildcard
        return [f"mcp__{name}__{tool}" for tool in self.allowed_tools]


def expand_env(value: Any, env: Mapping[str, str], where: str) -> Any:
    """Replace ${VAR} and ${VAR:-default} in every string inside value."""
    if isinstance(value, str):
        def sub(m: re.Match[str]) -> str:
            var, default = m.group(1), m.group(2)
            if var in env:
                return env[var]
            if default is not None:
                return default
            raise McpConfigError(f"{where}: environment variable {var} is not set")
        return _ENV_RE.sub(sub, value)
    if isinstance(value, list):
        return [expand_env(v, env, f"{where}[{i}]") for i, v in enumerate(value)]
    if isinstance(value, dict):
        return {k: expand_env(v, env, f"{where}.{k}") for k, v in value.items()}
    return value


def _check_str_list(value: Any, where: str) -> None:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise McpConfigError(f"{where} must be a list of strings")


def _check_str_dict(value: Any, where: str) -> None:
    if not isinstance(value, dict) or not all(isinstance(v, str) for v in value.values()):
        raise McpConfigError(f"{where} must be an object of strings")


def _validate(name: str, raw: Any, source: str) -> McpServer:
    where = f"{source}: server '{name}'"
    if not _NAME_RE.match(name):
        raise McpConfigError(f"{where}: name may only contain letters, digits, '-' and '_'")
    if name == SERVER_NAME:
        raise McpConfigError(f"{where}: the name '{SERVER_NAME}' is reserved for devagent's own tools")
    if not isinstance(raw, dict):
        raise McpConfigError(f"{where}: expected an object")
    config = dict(raw)
    allowed = config.pop("allowedTools", None)
    if allowed is not None:
        _check_str_list(allowed, f"{where}: allowedTools")

    kind = config.get("type", "stdio")
    if kind == "stdio":
        if not isinstance(config.get("command"), str) or not config["command"]:
            raise McpConfigError(f"{where}: a stdio server needs a 'command'")
        if "args" in config:
            _check_str_list(config["args"], f"{where}: args")
        if "env" in config:
            _check_str_dict(config["env"], f"{where}: env")
    elif kind in ("http", "sse"):
        if not isinstance(config.get("url"), str) or not config["url"]:
            raise McpConfigError(f"{where}: an {kind} server needs a 'url'")
        if "headers" in config:
            _check_str_dict(config["headers"], f"{where}: headers")
    else:
        raise McpConfigError(f"{where}: unsupported type '{kind}' (use stdio, http or sse)")
    return McpServer(config=config, allowed_tools=allowed)


def load_mcp_config(path: Path, env: Mapping[str, str] | None = None) -> dict[str, McpServer]:
    """Read, expand and validate one MCP config file."""
    env = os.environ if env is None else env
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise McpConfigError(f"{path}: cannot read file ({exc.strerror or exc})") from exc
    except ValueError as exc:
        raise McpConfigError(f"{path}: invalid JSON ({exc})") from exc
    servers = data.get("mcpServers", data) if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise McpConfigError(f"{path}: expected an object of MCP server configs")
    result = {}
    for name, raw in servers.items():
        server = _validate(name, raw, str(path))
        server.config = expand_env(server.config, env, f"{path}: server '{name}'")
        result[name] = server
    return result
