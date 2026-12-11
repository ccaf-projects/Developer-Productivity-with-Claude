from devagent import tasks


def test_explore_prompt_uses_orientation_tools():
    prompt = tasks.explore(None)
    for tool in ("project_summary", "entry_points", "git_hotspots"):
        assert tool in prompt
    assert "Open questions" in prompt
    assert "Focus" not in prompt


def test_explore_prompt_focus():
    assert "Focus especially on: payments" in tasks.explore("payments")


def test_explain_prompt_uses_legacy_tools():
    prompt = tasks.explain("src/billing")
    for tool in ("code_history", "code_metrics", "related_tests"):
        assert tool in prompt
    assert "`src/billing`" in prompt
    assert "characterization tests" in prompt


def test_scaffold_prompt():
    prompt = tasks.scaffold("a REST endpoint")
    assert "project_conventions" in prompt and "a REST endpoint" in prompt
    assert "dry run" not in prompt.lower()
    assert "dry run" in tasks.scaffold("x", dry_run=True).lower()


def test_automate_prompt():
    prompt = tasks.automate("add type hints")
    assert "baseline" in prompt and "codemod" in prompt
    assert "dry run" in tasks.automate("x", dry_run=True).lower()
