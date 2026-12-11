"""Running the agent: one-shot tasks via query() and an interactive session via
ClaudeSDKClient. Messages are rendered to the terminal as they stream."""

from __future__ import annotations

import asyncio
import signal
import sys
from pathlib import Path
from typing import Any, TextIO

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
    query,
)

DIM = "\033[2m"
RESET = "\033[0m"


def _summarize_tool_input(block: ToolUseBlock) -> str:
    inp: dict[str, Any] = block.input or {}
    for key in ("file_path", "path", "pattern", "command", "description", "subagent_type"):
        if key in inp and inp[key]:
            value = str(inp[key]).replace("\n", " ")
            return value[:100] + ("…" if len(value) > 100 else "")
    return ""


class Renderer:
    def __init__(self, out: TextIO = sys.stdout, verbose: bool = False):
        self.out = out
        self.verbose = verbose
        self.color = out.isatty()

    def _dim(self, text: str) -> str:
        return f"{DIM}{text}{RESET}" if self.color else text

    def render(self, message: Any) -> ResultMessage | None:
        if isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock):
                    print(block.text, file=self.out, flush=True)
                elif isinstance(block, ToolUseBlock):
                    print(self._dim(f"  ⏺ {block.name} {_summarize_tool_input(block)}"), file=self.out, flush=True)
        elif isinstance(message, SystemMessage) and message.subtype == "init":
            servers = message.data.get("mcp_servers", [])
            # A server that did not connect silently removes its tools, so always say so.
            for server in servers:
                if server.get("status") != "connected":
                    print(f"warning: MCP server '{server.get('name')}' is {server.get('status')}; "
                          "its tools are unavailable this run", file=self.out)
            if self.verbose:
                status = ", ".join(f"{s.get('name')}={s.get('status')}" for s in servers)
                print(self._dim(f"[init] MCP servers: {status or 'none'}"), file=self.out)
        elif isinstance(message, ResultMessage):
            cost = f"${message.total_cost_usd:.4f}" if message.total_cost_usd is not None else "n/a"
            print(
                self._dim(f"\n[{message.subtype}] {message.num_turns} turns · "
                          f"{message.duration_ms / 1000:.1f}s · {cost}"),
                file=self.out,
            )
            return message
        return None


async def run_task(
    prompt: str, options: ClaudeAgentOptions, verbose: bool = False, output: Path | None = None
) -> int:
    renderer = Renderer(verbose=verbose)
    result: ResultMessage | None = None
    async for message in query(prompt=prompt, options=options):
        result = renderer.render(message) or result
    if result is None or result.is_error:
        return 1
    if output is not None and result.result:
        output.write_text(result.result.rstrip() + "\n", encoding="utf-8")
        print(renderer._dim(f"Report saved to {output}"))
    print(renderer._dim(f"Ask follow-up questions: devagent chat -C {options.cwd} --resume {result.session_id}"))
    return 0


async def run_chat(options: ClaudeAgentOptions, verbose: bool = False) -> int:
    renderer = Renderer(verbose=verbose)
    print("devagent chat — ask about the codebase. Ctrl-C stops an answer; type 'exit' to quit.\n")
    async with ClaudeSDKClient(options=options) as client:
        while True:
            try:
                user_input = input("› ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if user_input.lower() in {"exit", "quit", ":q"}:
                break
            if not user_input:
                continue
            await client.query(user_input)
            # Ctrl-C while Claude is answering stops that answer, not the session.
            loop = asyncio.get_running_loop()
            try:
                loop.add_signal_handler(signal.SIGINT, lambda: asyncio.ensure_future(client.interrupt()))
                handler_set = True
            except (NotImplementedError, RuntimeError):  # e.g. Windows event loops
                handler_set = False
            try:
                async for message in client.receive_response():
                    renderer.render(message)
            finally:
                if handler_set:
                    loop.remove_signal_handler(signal.SIGINT)
            print()
    return 0


def _is_allowed(server: str, tool: str, allowed: list[str]) -> bool:
    return f"mcp__{server}" in allowed or f"mcp__{server}__{tool}" in allowed


def tool_report(options: ClaudeAgentOptions, mcp_status: dict[str, Any]) -> tuple[list[str], bool]:
    """Lines describing the tools a run would have, and whether every MCP server connected."""
    builtin = [t for t in options.tools or [] if t not in ("Agent", "Task")]
    lines = [
        f"Working directory: {options.cwd}",
        f"Built-in tools: {', '.join(builtin)}",
        f"Subagents: {', '.join(options.agents or {}) or 'none'}",
        f"Bash sandbox: {'on' if options.sandbox else 'off (Bash not allowed)' if 'Bash' not in builtin else 'off'}",
        "MCP servers:",
    ]
    ok = True
    for server in mcp_status.get("mcpServers", []):
        name, status = server.get("name"), server.get("status")
        line = f"  {name}: {status}"
        if status != "connected":
            ok = False
            if server.get("error"):
                line += f" ({server['error']})"
        lines.append(line)
        for tool in server.get("tools", []):
            note = "" if _is_allowed(name, tool["name"], options.allowed_tools) else " (not allowed)"
            lines.append(f"    - {tool['name']}{note}")
    return lines, ok


async def list_tools(options: ClaudeAgentOptions, timeout: float = 30.0) -> int:
    """Connect without sending a prompt (no API usage) and print the run's tools."""
    async with ClaudeSDKClient(options=options) as client:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        expected = set(options.mcp_servers) if isinstance(options.mcp_servers, dict) else set()
        while True:
            status = await client.get_mcp_status()
            servers = status.get("mcpServers", [])
            # Wait until every configured server has reported: one that fails fast
            # can appear before the others are registered.
            reported = {s.get("name") for s in servers if s.get("status") != "pending"}
            settled = not status.get("connectorsPending") and expected <= reported
            if settled or loop.time() > deadline:
                break
            await asyncio.sleep(0.5)
    lines, ok = tool_report(options, status)
    print("\n".join(lines))
    return 0 if ok else 1
