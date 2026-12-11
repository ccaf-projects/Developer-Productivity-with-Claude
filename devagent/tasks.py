"""Prompt templates for each productivity workflow."""

from __future__ import annotations


def explore(focus: str | None) -> str:
    focus_line = (
        f"\n\nFocus especially on: {focus}. Trace how it works end to end and make it "
        "one of the key flows."
        if focus else ""
    )
    return f"""Give me an onboarding tour of this codebase, for an engineer who has never seen it.{focus_line}

How to investigate:
- Orient with the devtools tools first: project_summary (size, languages, docs,
  where the tests live), entry_points (how it is run and where execution starts)
  and git_hotspots (where change concentrates). Use python_dependency_graph for
  Python code. Read the repository's own docs (README, docs/, CONTRIBUTING)
  before the code, and note where they disagree with it.
- Then read the code the entry points lead to. Trace flows by following real
  calls, not by guessing from file names.
- Take install, run and test commands from the repository (manifests, Makefile,
  CI config). Never invent a command; if you could not find one, say so.
- Mark anything you inferred rather than read in the code.
- For a large repository, give separate areas to the codebase-explorer subagent
  and combine its findings.

Produce a Markdown report with these sections:
1. **What it is**: purpose in 2-3 sentences.
2. **How to run it**: install, run and test commands, each with the file it came from.
3. **Architecture map**: main components, how they relate, and the entry points
   (`path:line`). Add a small text diagram if it makes the structure clearer.
4. **Key flows**: trace 1-2 important request or data flows end to end, one
   `path:line` per step.
5. **Where to start reading**: 5-10 files in reading order, and why each one.
6. **Glossary**: domain terms and abbreviations the code uses, with where each is defined.
7. **Gotchas**: surprising conventions, high-churn files, TODO/FIXME clusters, risky areas.
8. **Open questions**: what the code does not answer, to ask the team."""


def explain(target: str) -> str:
    return f"""Explain the legacy code at `{target}` to an engineer who has to change it safely.

How to investigate:
- Find the target first: it may be a file, a directory or a symbol name.
- Use the devtools tools: code_history (age, how often it changes, who changed
  it, and commit subjects that explain why), code_metrics (the biggest and most
  branched functions), related_tests (which tests exist), find_code_markers and
  entry_points (how execution reaches it).
- Find callers with Grep, including indirect ones: names in strings or config
  files, reflection, dependency injection, SQL, scheduled jobs (cron, JCL) and
  code in other languages in the repository.
- Read what it depends on: data formats, database tables, files, environment
  variables and global state.
- To explain why odd code exists, cite the commit that introduced it (hash and
  subject). If the history does not explain it, say so instead of guessing.
- Mark anything you inferred rather than read in the code or history.
- If the area is large, give separate parts to the legacy-analyst subagent and
  combine its findings.

Produce a Markdown report with these sections:
1. **Summary**: what it does and why it exists, in plain language.
2. **Where it fits**: its callers and entry points, and what it calls (`path:line`).
3. **Behaviour and business rules**: inputs, outputs, side effects (I/O,
   database, network, globals). List each business rule the code enforces,
   with `path:line`.
4. **Hidden assumptions and edge cases**: implicit contracts, magic values,
   ordering, encodings, dates and time zones, errors that are not handled.
5. **History**: age, how often it changes, and the commits that explain its current shape.
6. **Risk**: the most complex functions (from code_metrics), dead or duplicated
   code, risky patterns, and how often the risky parts change.
7. **Tests and characterization tests**: what is tested today. Then the
   characterization tests to add first: for each, the input, the current output
   it pins down (even if that output looks wrong), and why it matters.
8. **Modernization plan**: small steps, safest first, each one shippable on its
   own, with how to check that behaviour did not change.
9. **Open questions**: what only people who know the system can answer.

Do not modify any files."""


_DRY_RUN = """

This is a dry run: you cannot modify files or run commands. Investigate as
described above, then report the plan instead of making the change:
- every file you would create or change, with an outline of its contents or the edit{extra}
- the conventions and existing files you would follow
- the commands you would run to verify the result
- assumptions, open questions and risks"""


def scaffold(spec: str, dry_run: bool = False, can_run: bool = True) -> str:
    verify = (
        "5. Verify: run the project's formatter and linter on the new files and run the\n"
        "   new tests, using commands from the repository. Fix failures. Never weaken or\n"
        "   skip a test to make it pass."
        if can_run else
        "5. You cannot run commands in this session, so say plainly that nothing was run."
    )
    prompt = f"""Generate boilerplate for: {spec}

Steps:
1. Learn the conventions: call the devtools project_conventions tool (test
   framework, linters and formatters, file naming, indentation, test layout),
   then find the 1-2 existing files most like what you will create and read them.
2. Mirror those files: directory layout, naming, imports, error handling,
   logging, comments and test style. Where the spec conflicts with the
   conventions, follow the conventions and say so.
3. Write working code with tests in the project's test framework and layout,
   not placeholder stubs. Where the spec leaves a decision open, choose what the
   codebase already does and list it as an assumption.
4. Register the new code wherever the project needs it (router, module index,
   dependency injection, config) with the smallest possible edit. Do not modify
   unrelated files. Do not add dependencies; if one is needed, stop and say so.
{verify}
6. Finish with the files created and changed, your assumptions, and the exact
   command to run the new tests."""
    return prompt + (_DRY_RUN.format(extra="") if dry_run else "")


def automate(task: str, dry_run: bool = False) -> str:
    prompt = f"""Automate this repetitive task: {task}

Steps:
1. Scope it: find every place the task applies and count them. List any you
   will deliberately skip, and why.
2. Take a baseline: before changing anything, run the relevant tests (and the
   linter, if the project uses one) with commands from the repository, so you
   can tell failures you cause from failures that were already there.
3. Choose the approach and say why:
   - A few edits: edit the files directly.
   - Many similar edits: write and run a script or codemod instead of editing
     each file by hand. Prefer syntax-aware tools (an AST-based script, the
     project's own fixers such as `ruff --fix` or `eslint --fix`) over regex
     when the change involves code structure.
   - A task the team will repeat: save a reusable script in the project's
     scripts directory (create `scripts/` if there is none), in the language the
     project already uses for scripts, with usage text and a check-only mode. It
     must be safe to run twice.
4. Apply it to one or two places first and check the result, then apply it everywhere.
5. Verify: rerun the baseline tests and linter and compare. Fix anything you
   broke, and never weaken or skip a test to make it pass. Read a sample of the
   changed files.
6. Summarize: how many places changed, anything skipped, test results before
   and after, and how to run it again."""
    extra = "\n- how many places the task applies to, and the approach you would take"
    return prompt + (_DRY_RUN.format(extra=extra) if dry_run else "")
