"""Prompt templates for each productivity workflow."""

from __future__ import annotations


def explore(focus: str | None) -> str:
    focus_line = f"\nFocus especially on: {focus}" if focus else ""
    return f"""Give me an onboarding tour of this codebase.{focus_line}

Produce a Markdown report with these sections:
1. **What it is**: purpose in 2-3 sentences.
2. **Tech stack & build**: languages, frameworks, how to install, run and test.
3. **Architecture map**: main components, how they relate, entry points (`path:line`).
4. **Key flows**: trace 1-2 important request/data flows end to end.
5. **Where to start**: the 5-10 files a new engineer should read first, and why.
6. **Gotchas**: surprising conventions, tech debt hotspots, risky areas.

Use the codebase-explorer subagent for broad mapping if useful."""


def explain(target: str) -> str:
    return f"""Explain the legacy code at `{target}`.

Cover:
- What it does, in plain language, and who calls it (find callers).
- Inputs, outputs, side effects (I/O, globals, DB, network) and implicit assumptions.
- Error handling and edge cases, including ones that are not handled.
- Dead code, duplicated logic, and risky patterns.
- Test coverage today and the characterization tests you would add first.
- An incremental modernization plan, safest steps first.

Use the legacy-analyst subagent if the area is large. Do not modify any files."""


def scaffold(spec: str) -> str:
    return f"""Generate boilerplate for: {spec}

Steps:
1. Find existing examples of similar code in this repository and identify its
   conventions (layout, naming, imports, error handling, test framework).
2. Create the new files following those conventions, including tests.
3. Do not modify unrelated files. If an existing file must change (e.g. a router
   registration), keep the edit minimal.
4. Finish with the list of files created/changed and how to run the tests."""


def automate(task: str) -> str:
    return f"""Automate this repetitive task: {task}

Steps:
1. Inspect the repository to understand exactly what needs to change.
2. Decide whether a one-off change or a reusable script (in `scripts/`) is better,
   and say why.
3. Make the change or write the script, then run it / the relevant tests to verify.
4. Summarize what changed and how to re-run it."""
