"""Running the agent: one-shot tasks via query() and an interactive session via
ClaudeSDKClient. Messages are rendered to the terminal as they stream."""

from __future__ import annotations

import sys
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
        elif isinstance(message, SystemMessage) and self.verbose:
            if message.subtype == "init":
                servers = message.data.get("mcp_servers", [])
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


async def run_task(prompt: str, options: ClaudeAgentOptions, verbose: bool = False) -> int:
    renderer = Renderer(verbose=verbose)
    result: ResultMessage | None = None
    async for message in query(prompt=prompt, options=options):
        result = renderer.render(message) or result
    return 1 if result is None or result.is_error else 0


async def run_chat(options: ClaudeAgentOptions, verbose: bool = False) -> int:
    renderer = Renderer(verbose=verbose)
    print("devagent chat — ask about the codebase. Type 'exit' to quit.\n")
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
            async for message in client.receive_response():
                renderer.render(message)
            print()
    return 0
