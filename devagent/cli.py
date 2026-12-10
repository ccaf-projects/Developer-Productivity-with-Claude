"""Command-line entry point.

    devagent explore  [--focus TEXT]           onboarding tour of a codebase
    devagent explain  TARGET                   explain legacy code (file/dir/symbol)
    devagent scaffold SPEC                     generate boilerplate (writes files)
    devagent automate TASK                     automate a repetitive task (writes + bash)
    devagent chat                              interactive Q&A session
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from . import tasks
from .agents import DEFAULT_MODEL, AgentConfig, build_options
from .runner import run_chat, run_task


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-C", "--project", type=Path, default=Path.cwd(),
                        help="project root to work in (default: current directory)")
    common.add_argument("--model", default=DEFAULT_MODEL)
    common.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], default="high")
    common.add_argument("--mcp-config", type=Path, help="JSON file with extra MCP servers ({\"mcpServers\": {...}})")
    common.add_argument("--max-turns", type=int, default=40)
    common.add_argument("--budget", type=float, help="stop after spending this many USD")
    common.add_argument("-v", "--verbose", action="store_true")

    p = argparse.ArgumentParser(prog="devagent", description="Developer productivity agent (Claude Agent SDK)")
    sub = p.add_subparsers(dest="command", required=True)

    e = sub.add_parser("explore", parents=[common], help="onboarding tour of a codebase")
    e.add_argument("--focus", help="area to focus on, e.g. 'authentication'")

    x = sub.add_parser("explain", parents=[common], help="explain legacy code")
    x.add_argument("target", help="file, directory, or symbol to explain")

    s = sub.add_parser("scaffold", parents=[common], help="generate boilerplate code")
    s.add_argument("spec", help="what to generate, e.g. 'a REST endpoint for invoices with tests'")

    a = sub.add_parser("automate", parents=[common], help="automate a repetitive task")
    a.add_argument("task", help="task description, e.g. 'add type hints to utils/'")

    c = sub.add_parser("chat", parents=[common], help="interactive session")
    c.add_argument("--allow-writes", action="store_true", help="let the agent edit files")
    c.add_argument("--allow-bash", action="store_true", help="let the agent run shell commands")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root: Path = args.project.expanduser().resolve()
    if not root.is_dir():
        print(f"error: {root} is not a directory", file=sys.stderr)
        return 2

    # Least privilege per command: read-only unless the workflow needs more.
    allow_writes = args.command in {"scaffold", "automate"} or getattr(args, "allow_writes", False)
    allow_bash = args.command in {"explain", "automate"} or getattr(args, "allow_bash", False)

    cfg = AgentConfig(
        project_root=root,
        model=args.model,
        effort=args.effort,
        allow_writes=allow_writes,
        allow_bash=allow_bash,
        max_turns=args.max_turns,
        max_budget_usd=args.budget,
        mcp_config=args.mcp_config,
    )
    options = build_options(cfg)

    prompts = {
        "explore": lambda: tasks.explore(args.focus),
        "explain": lambda: tasks.explain(args.target),
        "scaffold": lambda: tasks.scaffold(args.spec),
        "automate": lambda: tasks.automate(args.task),
    }
    try:
        if args.command == "chat":
            return asyncio.run(run_chat(options, verbose=args.verbose))
        return asyncio.run(run_task(prompts[args.command](), options, verbose=args.verbose))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
