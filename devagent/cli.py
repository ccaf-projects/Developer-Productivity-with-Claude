"""Command-line entry point.

    devagent explore  [--focus TEXT]           onboarding tour of a codebase
    devagent explain  TARGET                   explain legacy code (file/dir/symbol)
    devagent scaffold SPEC                     generate boilerplate (writes files, runs its tests)
    devagent automate TASK                     automate a repetitive task (writes + bash)
    devagent chat                              interactive Q&A session
    devagent tools [--as COMMAND]              list the tools and MCP servers a run would get
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from . import tasks
from .agents import DEFAULT_MODEL, AgentConfig, build_options
from .mcp import McpConfigError
from .runner import list_tools, run_chat, run_task
from .workspace import changed_files, snapshot


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-C", "--project", type=Path, default=Path.cwd(),
                        help="project root to work in (default: current directory)")
    common.add_argument("--model", default=DEFAULT_MODEL)
    common.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], default="high")
    common.add_argument("--mcp-config", type=Path, action="append", default=[], metavar="FILE",
                        help="JSON file of extra MCP servers ({\"mcpServers\": {...}}); repeatable")
    common.add_argument("--project-mcp", action="store_true",
                        help="also load the project's .mcp.json (its servers can run commands)")
    common.add_argument("--max-turns", type=int, default=40)
    common.add_argument("--budget", type=float, help="stop after spending this many USD")
    common.add_argument("-v", "--verbose", action="store_true")

    p = argparse.ArgumentParser(prog="devagent", description="Developer productivity agent (Claude Agent SDK)")
    sub = p.add_subparsers(dest="command", required=True)

    e = sub.add_parser("explore", parents=[common], help="onboarding tour of a codebase")
    e.add_argument("--focus", help="area to focus on, e.g. 'authentication'")
    e.add_argument("-o", "--output", type=Path, help="also save the report to this Markdown file")

    x = sub.add_parser("explain", parents=[common], help="explain legacy code")
    x.add_argument("target", help="file, directory, or symbol to explain")
    x.add_argument("-o", "--output", type=Path, help="also save the report to this Markdown file")

    s = sub.add_parser("scaffold", parents=[common], help="generate boilerplate code")
    s.add_argument("spec", help="what to generate, e.g. 'a REST endpoint for invoices with tests'")
    s.add_argument("--no-run", action="store_true",
                   help="do not let the agent run commands (it then cannot test or format what it writes)")

    a = sub.add_parser("automate", parents=[common], help="automate a repetitive task")
    a.add_argument("task", help="task description, e.g. 'add type hints to utils/'")

    for writer in (s, a):
        writer.add_argument("--dry-run", action="store_true",
                       help="change nothing: report the plan (files, edits, commands) instead")
        writer.add_argument("-o", "--output", type=Path, help="also save the final report to this Markdown file")

    c = sub.add_parser("chat", parents=[common], help="interactive session")
    c.add_argument("--allow-writes", action="store_true", help="let the agent edit files")
    c.add_argument("--allow-bash", action="store_true", help="let the agent run shell commands")
    t = sub.add_parser("tools", parents=[common],
                       help="list the tools and MCP servers a run would get (no API usage)")
    t.add_argument("--as", dest="as_command", default="explore",
                   choices=["explore", "explain", "scaffold", "automate", "chat"],
                   help="show the permissions of this command (default: explore)")

    c.add_argument("--resume", metavar="SESSION_ID",
                   help="continue an earlier session, e.g. ask follow-up questions after explore")
    return p


def resolve_permissions(
    command: str,
    *,
    allow_writes: bool = False,
    allow_bash: bool = False,
    no_run: bool = False,
    dry_run: bool = False,
) -> tuple[bool, bool]:
    """(writes, bash) for a command: the least privilege each workflow needs."""
    writes = command in {"scaffold", "automate"} or allow_writes
    # scaffold runs Bash only to format and test the code it wrote (sandboxed, see agents.py).
    bash = command in {"explain", "scaffold", "automate"} or allow_bash
    if no_run:
        bash = False
    if dry_run:
        writes = bash = False
    return writes, bash


def _report_changes(root: Path, before) -> None:
    if before is None:
        return
    changes = changed_files(before, snapshot(root) or {})
    if not changes:
        print("\nNo files changed.")
        return
    print(f"\nFiles changed (from git, {len(changes)}):")
    for change, path in changes:
        print(f"  {change:<9} {path}")
    print("Review with: git diff")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root: Path = args.project.expanduser().resolve()
    if not root.is_dir():
        print(f"error: {root} is not a directory", file=sys.stderr)
        return 2

    dry_run = getattr(args, "dry_run", False)
    allow_writes, allow_bash = resolve_permissions(
        getattr(args, "as_command", None) or args.command,
        allow_writes=getattr(args, "allow_writes", False),
        allow_bash=getattr(args, "allow_bash", False),
        no_run=getattr(args, "no_run", False),
        dry_run=dry_run,
    )

    cfg = AgentConfig(
        project_root=root,
        model=args.model,
        effort=args.effort,
        allow_writes=allow_writes,
        allow_bash=allow_bash,
        max_turns=args.max_turns,
        max_budget_usd=args.budget,
        mcp_configs=args.mcp_config,
        project_mcp=args.project_mcp,
        resume=getattr(args, "resume", None),
    )
    try:
        options = build_options(cfg)
    except McpConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    prompts = {
        "explore": lambda: tasks.explore(args.focus),
        "explain": lambda: tasks.explain(args.target),
        "scaffold": lambda: tasks.scaffold(args.spec, dry_run=dry_run, can_run=allow_bash),
        "automate": lambda: tasks.automate(args.task, dry_run=dry_run),
    }
    try:
        if args.command == "tools":
            return asyncio.run(list_tools(options))
        if args.command == "chat":
            return asyncio.run(run_chat(options, verbose=args.verbose))
        output = getattr(args, "output", None)
        before = snapshot(root) if allow_writes else None
        if before:
            print(f"Note: {len(before)} file(s) already had uncommitted changes; they are not "
                  "counted below unless this run changes them again.\n")
        try:
            return asyncio.run(run_task(prompts[args.command](), options, verbose=args.verbose, output=output))
        finally:
            _report_changes(root, before)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
