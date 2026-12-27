# Acceptance tests frozen by the Architect for card t_b091af44 on the main of 2026-12-11 (with #12 and #18).
# Acceptance tests frozen by the Architect for card t_c9f74360 on the main of 2026-12-11 (with #16, #17, #19).
import argparse
import json
import re
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from conveyor.reviewer import route_review

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = YAML(typ="safe").load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
SKILL_DIRS = sorted(path.parent for path in (ROOT / "skills").glob("*/SKILL.md"))
PROSE = sorted([*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md"), *(ROOT / "skills").rglob("*.md")])

FILL = {"action": "modify", "args": {"reviewer": "rev"}}
REFUSE = {
    "action": "block",
    "message": "`IMPL` implemented this card and cannot review it. "
               "Call kanban_request_review again with no reviewer, or with the REVIEWER the brief names.",
}
SAME = {
    "action": "block",
    "message": "review_chain starts with this same profile, so Hermes would send the review back to the implementer. "
               "The operator must set plugins.entries.conveyor.settings.review_chain to start with a different profile.",
}


class FakeContext:
    def __init__(self, settings=None, profile_name="impl", source="kanban"):
        self.settings = settings or {}
        self.profile_name = profile_name
        self.source = source
        self.skills, self.hooks, self.cli = {}, {}, {}

    def register_skill(self, name, path):
        self.skills[name] = path

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        self.cli[name] = (setup_fn, handler_fn)

    def register_system_prompt_section(self, id, content, *, position="after_memory", max_chars=4000):
        pass

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def session_source(self):
        return self.source

    def dispatch_tool(self, name, args):
        return "{}"


def test_register_exposes_the_three_skills_the_hook_and_the_command(plugin):
    ctx = FakeContext()
    plugin.register(ctx)
    assert sorted(ctx.skills) == ["implement", "review", "worker-contract"]
    assert all(path.is_file() for path in ctx.skills.values())
    assert sorted(ctx.hooks) == sorted(MANIFEST["provides_hooks"]) == [
        "kanban_task_blocked", "kanban_task_claimed", "kanban_task_completed", "on_kanban_dispatch_tick",
        "on_kanban_task_updated", "on_kanban_worker_spawned", "post_tool_call", "pre_api_request",
        "pre_auxiliary_call", "pre_llm_call", "pre_tool_call"]
    assert sorted(ctx.cli) == ["conveyor"]


IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]


@pytest.fixture
def implementer(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("impl", auto_load=IMPLEMENT)


def test_registered_hook_reads_setting_profile_and_session_at_call_time(plugin, implementer):
    ctx = FakeContext()
    plugin.register(ctx)
    hook = ctx.hooks["pre_tool_call"]
    call = {"tool_name": "kanban_request_review", "args": {"summary": "s"}, "task_id": "t"}
    assert hook(**call) is None
    ctx.settings["review_chain"] = ["rev"]
    assert hook(**call) == FILL
    ctx.source = "cli"
    assert hook(**call) is None
    ctx.source = "kanban"
    assert hook(tool_name="kanban_complete", args={"summary": "s"}) is None


@pytest.mark.parametrize(
    "tool, args, chain, profile, source, expected",
    [
        ("kanban_request_review", {"summary": "s"}, ["rev"], "impl", "kanban", FILL),
        ("kanban_request_review", {"reviewer": "  "}, [" rev "], "impl", "kanban", FILL),
        ("kanban_request_review", None, ["rev"], "impl", "kanban", FILL),
        ("kanban_request_review", {"summary": "s"}, ["rev", "sec"], "impl", "kanban", FILL),
        ("kanban_request_review", {"reviewer": "qa"}, ["rev"], "impl", "kanban", None),
        ("kanban_request_review", {"reviewer": "IMPL"}, ["rev"], "impl", "kanban", REFUSE),
        ("kanban_request_review", {"reviewer": "impl"}, [], "impl", "kanban", None),
        ("kanban_request_review", {"summary": "s"}, [], "impl", "kanban", None),
        ("kanban_request_review", {"summary": "s"}, ["Impl", "rev"], "impl", "kanban", SAME),
        ("kanban_request_review", {"summary": "s"}, ["rev"], "impl", "cli", None),
        ("kanban_request_review", {"summary": "s"}, ["rev"], "impl", "", None),
        ("kanban_complete", {"summary": "s"}, ["rev"], "impl", "kanban", None),
    ],
)
def test_route_review(tool, args, chain, profile, source, expected):
    assert route_review(tool, args, review_chain=chain, profile=profile, session_source=source) == expected


@pytest.mark.parametrize(
    "args, own_task, expected",
    [
        ({"task_id": "t2", "summary": "s"}, "t1", None),
        ({"task_id": "t1", "summary": "s"}, "t1", FILL),
        ({"task_id": "t2", "summary": "s"}, "", FILL),
        ({"summary": "s"}, "t1", FILL),
        ({"task_id": "t2", "reviewer": "IMPL"}, "t1", None),
    ],
)
def test_route_review_leaves_another_card_alone(args, own_task, expected):
    result = route_review("kanban_request_review", args, review_chain=["rev"], profile="impl",
                          session_source="kanban", own_task=own_task)
    assert result == expected


def test_chain_starting_with_own_profile_blocks_a_call_with_no_reviewer():
    result = route_review("kanban_request_review", {"summary": "s"}, review_chain=["IMPL"], profile="impl",
                          session_source="kanban", own_task="t1")
    assert result == SAME


def test_registered_hook_passes_the_worker_card_from_the_environment(plugin, monkeypatch, implementer):
    monkeypatch.setattr(plugin.gates, "handoff_refusal", lambda *a, **k: "")
    ctx = FakeContext(settings={"review_chain": ["rev"]})
    plugin.register(ctx)
    hook = ctx.hooks["pre_tool_call"]
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t1")
    assert hook(tool_name="kanban_request_review", args={"task_id": "t2"}) is None
    assert hook(tool_name="kanban_request_review", args={"task_id": "t1", "metadata": {"head_sha": "abc"}}) == {
        "action": "modify", "args": {"reviewer": "rev", "metadata": {
            "head_sha": "abc", "conveyor_required": {"chain": ["rev"], "head_sha": "abc"}}}}
    monkeypatch.delenv("HERMES_KANBAN_TASK")
    assert hook(tool_name="kanban_request_review", args={"task_id": "t2"}) == FILL


def parse_with(ctx, argv):
    setup, handler = ctx.cli["conveyor"]
    parser = argparse.ArgumentParser(prog="hermes conveyor")
    setup(parser)
    return handler, parser.parse_args(argv)


def test_merge_status_is_reachable_through_the_registered_command(plugin, tmp_path, monkeypatch, capsys):
    pending = tmp_path / "isolated-hermes" / "plugin-data" / "conveyor" / "merge-queue" / "pending"
    pending.mkdir(parents=True)
    (pending / "shop--t_1.json").write_text(json.dumps({"board": "shop", "task_id": "t_1", "attempts": 2}))
    ctx = FakeContext()
    plugin.register(ctx)
    handler, args = parse_with(ctx, ["merge", "status", "--json"])
    assert handler(args) == 0
    counts = json.loads(capsys.readouterr().out)["counts"]
    assert counts == {"pending": 1, "done": 0, "failed": 0}


def test_doctor_is_reachable_through_the_registered_command(plugin, home, monkeypatch, capsys):
    home.add("impl", review_chain=["rev"])
    home.add("rev")
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    ctx = FakeContext()
    plugin.register(ctx)
    handler, args = parse_with(ctx, ["doctor", "rev", "--json"])
    assert args.profiles == ["rev"]
    assert handler(args) in (0, 1)
    assert json.loads(capsys.readouterr().out)[0]["profile"] == "rev"


def test_conveyor_with_no_subcommand_prints_usage_and_exits_2(plugin, capsys):
    ctx = FakeContext()
    plugin.register(ctx)
    handler, args = parse_with(ctx, [])
    assert handler(args) == 2
    out = capsys.readouterr().out
    assert out.startswith("Usage: hermes conveyor {doctor ")
    assert "merge {dry-run" in out


def completed_hooks(plugin, monkeypatch, settings):
    ctx = FakeContext(settings=settings)
    plugin.register(ctx)
    return ctx.hooks["kanban_task_completed"]


def queued(tmp_path):
    return sorted(path.name for path in (tmp_path / "isolated-hermes" / "plugin-data" / "conveyor" / "merge-queue").rglob("*.json"))


def test_completion_enqueues_a_merge_only_when_enabled(plugin, tmp_path, monkeypatch):
    call = {"task_id": "t_1", "board": "shop", "profile_name": "rev", "run_id": 7}
    completed_hooks(plugin, monkeypatch, {})(**call)
    assert queued(tmp_path) == []
    completed_hooks(plugin, monkeypatch, {"merge_enabled": True})(**call)
    assert queued(tmp_path) == ["shop--t_1--7.json"]


def test_completion_logs_one_warning_when_the_chain_cleanup_fails(plugin, tmp_path, monkeypatch, caplog):
    def broken(*a, **k):
        raise OSError("disk")
    monkeypatch.setattr(plugin.chain, "forget_card", broken)
    with caplog.at_level("WARNING", logger="conveyor"):
        completed_hooks(plugin, monkeypatch, {})(task_id="t_1", board="shop", run_id=7)
    assert [r.getMessage() for r in caplog.records] == [
        "conveyor: review-chain cleanup failed for board=shop card=t_1 run=7: OSError"]


def test_completion_logs_one_warning_when_the_enqueue_fails(plugin, tmp_path, monkeypatch, caplog):
    def broken(*a, **k):
        raise PermissionError("read-only")
    monkeypatch.setattr(plugin.merge, "enqueue", broken)
    with caplog.at_level("WARNING", logger="conveyor"):
        result = completed_hooks(plugin, monkeypatch, {"merge_enabled": True})(task_id="t_1", board="shop", run_id=7)
    assert result is None
    assert [r.getMessage() for r in caplog.records] == [
        "conveyor: merge enqueue failed for board=shop card=t_1 run=7: PermissionError"]
    assert caplog.records[0].name == "conveyor"


SETTING_TYPES = {"review_chain": "list", "merge_enabled": "bool",
                 "merge_repos": "list", "merge_method": "str", "merge_max_attempts": "int",
                 "merge_secret_scan": "bool", "merge_delete_branch": "bool",
                 "merge_required_checks": "dict", "merge_ci_wait_minutes": "int",
                 "merge_unprotected_repos": "list", "plan_review": "dict",
                 "v31": "dict", "families": "dict", "judge_families": "list", "lineage": "dict",
                 "improvement": "dict"}


def test_manifest_declares_every_setting_the_code_reads_and_nothing_else():
    schema = MANIFEST["config_schema"]
    assert {key: schema[key]["type"] for key in schema} == SETTING_TYPES
    assert schema["review_chain"]["default"] == []
    assert schema["merge_enabled"]["default"] is False
    assert schema["merge_method"]["default"] == "squash"
    assert schema["merge_max_attempts"]["default"] == 5
    assert schema["merge_secret_scan"]["default"] is True
    assert schema["merge_delete_branch"]["default"] is True
    assert schema["merge_required_checks"]["default"] == {}
    assert schema["merge_ci_wait_minutes"]["default"] == 60
    assert all(schema[key]["description"].strip() for key in schema)


def test_every_setting_the_code_reads_is_in_the_manifest():
    # Every *.py of the package, outside tests/ and verificador/, so a new module (modes.py, guard.py) needs no edit here.
    # Two forms read a setting: `get("x", default=` and `"x" in settings`.
    read = set()
    for path in ROOT.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        read |= set(re.findall(r'\bget(?:_config)?\("([a-z_0-9]+)", default=', text))
        read |= set(re.findall(r'"([a-z_0-9]+)" in settings\b', text))
    assert read == set(MANIFEST["config_schema"])


def test_manifest_disclosure_names_every_side_effect_of_the_plugin_code():
    text = MANIFEST["description"]
    for phrase in ("hermes kanban show --json", "kanban_request_changes tool through ctx.dispatch_tool",
                   "plugin-data/conveyor/chains/", "plugin-data/conveyor/merge-queue/", "plugin-data/conveyor/plan-reviews/",
                   "pre_api_request and pre_auxiliary_call", "PLAN SERIES or PLAN ROUND",
                   "pre_llm_call hook and the pre_tool_call hook", "kanban_db.block_task", "the code plan-review",
                   "the hook starts that command itself",
                   "gh pr diff --patch", "gitleaks stdin", "gh pr merge", "gh pr view", "gh api -X DELETE",
                   "hermes kanban comment", "gh pr merge --disable-auto", "12 second", "still the card's active run",
                   "rewrites each GitHub pull request URL in the body of a kanban_comment into owner/repo#number"):
        assert phrase in text, phrase
    for gone in ("kanban request-changes", "kanban request-review"):
        assert gone not in text, gone


def test_catalog_entry_carries_the_description_of_the_manifest():
    entry = YAML(typ="safe").load((ROOT / "docs" / "catalog-entry.yaml").read_text(encoding="utf-8"))
    assert entry["description"] == MANIFEST["description"]
    assert entry["version"] == MANIFEST["version"]
    assert entry["requires_hermes"] == MANIFEST["requires_hermes"]
    assert entry["capabilities"]["provides_hooks"] == MANIFEST["provides_hooks"]


def frontmatter(skill_dir):
    text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    return YAML(typ="safe").load(text.split("---")[1])


@pytest.mark.parametrize("skill_dir", SKILL_DIRS, ids=lambda path: path.name)
def test_skill_frontmatter_fits_the_hermes_index(skill_dir):
    meta = frontmatter(skill_dir)
    assert meta["name"] == skill_dir.name
    assert meta["description"].startswith("Use when ")
    assert len(meta["description"]) <= 60


@pytest.mark.parametrize("path", PROSE, ids=lambda path: str(path.relative_to(ROOT)))
def test_prose_points_only_at_files_and_skills_that_exist(path):
    text = path.read_text(encoding="utf-8")
    skills = {directory.name for directory in SKILL_DIRS}
    # `conveyor:improvement:` is the key prefix of the improvement card, not a skill
    assert set(re.findall(r"conveyor:(?!improvement:)([a-z-]+)", text)) <= skills
    if path.name == "SKILL.md":
        for reference in re.findall(r"references/[\w.-]+", text):
            assert (path.parent / reference).is_file(), reference


@pytest.mark.parametrize("path", PROSE, ids=lambda path: str(path.relative_to(ROOT)))
def test_prose_uses_plain_punctuation(path):
    text = path.read_text(encoding="utf-8")
    assert re.findall(r"[\u2013\u2014\u2018\u2019\u201c\u201d]", text) == []


def test_worker_contract_states_the_precedence_of_a_conflict():
    text = (ROOT / "skills" / "worker-contract" / "SKILL.md").read_text(encoding="utf-8")
    assert (
        "When the two conflict on anything else, the brief wins, then the repository's `AGENTS.md`, "
        "then the method skill, then the conveyor default steps."
    ) in text.splitlines()


def test_review_skill_blocks_approval_when_verify_changed_a_tracked_file():
    text = (ROOT / "skills" / "review" / "SKILL.md").read_text(encoding="utf-8")
    assert "If a command changed a tracked file, that is a blocking finding that names the files." in text


def test_worker_contract_ranks_the_review_skill_above_sdlc_review():
    text = (ROOT / "skills" / "worker-contract" / "SKILL.md").read_text(encoding="utf-8")
    assert "The `review` skill's verdict call and its `metadata` win over any call that `sdlc-review` shows." in text


def test_the_reference_doc_documents_every_doctor_finding_code():
    source = (ROOT / "doctor.py").read_text(encoding="utf-8")
    emitted = set(re.findall(r'(?:error\(|Finding\(Level\.\w+,\s*)"([a-z-]+)"', source))
    reference = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")
    documented = set(re.findall(r"^\| `([a-z-]+)` \| (?:error|warning) \|", reference, re.M))
    assert emitted == documented


def quick_start_commands():
    install = (ROOT / "docs" / "install.md").read_text(encoding="utf-8")
    section = re.split(r"^## ", install.split("\n## Steps\n", 1)[1], flags=re.M)[0]
    blocks = re.findall(r"```bash\n(.*?)```", section, re.S)
    lines = {line.strip() for block in blocks for line in block.splitlines()}
    return {line for line in lines if line.startswith(("hermes ", "for profile", "mkdir -p ~", "ln -sfn", "done"))}


def test_fresh_install_script_runs_the_readme_quick_start_commands():
    script = {line.strip() for line in (ROOT / "acceptance" / "fresh_install.sh").read_text(encoding="utf-8").splitlines()}
    not_run = {line for line in quick_start_commands()
               if line.startswith(("hermes -p implementer chat", "hermes -p reviewer-gpt chat", "hermes -p reviewer-opus chat",
                                   "hermes gateway", "hermes kanban", "hermes plugins install", "hermes model"))}
    missing = {command for command in quick_start_commands() - not_run if not any(line.startswith(command) for line in script)}
    assert missing == set()
    assert "hermes config set kanban.dispatch_profiles '[\"implementer\", \"reviewer-gpt\", \"reviewer-opus\"]'" in script


def test_the_manifest_and_the_catalog_require_the_hermes_1_0_floor():
    entry = YAML(typ="safe").load((ROOT / "docs" / "catalog-entry.yaml").read_text(encoding="utf-8"))
    assert MANIFEST["requires_hermes"] == entry["requires_hermes"] == ">=1.0.0"


def readme_requirement_line():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    lines = [line for line in readme.splitlines() if line.startswith("- Hermes Agent ")]
    assert len(lines) == 1, "the README has exactly one line that starts with '- Hermes Agent '"
    return lines[0]


def install_requirement_paragraph():
    install = (ROOT / "docs" / "install.md").read_text(encoding="utf-8")
    paragraphs = [block for block in install.split("\n\n") if block.startswith("You need Hermes Agent ")]
    assert len(paragraphs) == 1, "docs/install.md has exactly one paragraph that starts with 'You need Hermes Agent '"
    return paragraphs[0]


def test_the_readme_requirement_line_states_the_1_0_0_floor():
    assert readme_requirement_line().startswith("- Hermes Agent 1.0.0 or newer")
    assert install_requirement_paragraph().startswith("You need Hermes Agent 1.0.0 or newer")
    for path in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
        assert "0.23.5 or newer" not in path.read_text(encoding="utf-8"), path.name


def test_the_readme_floor_agrees_with_the_manifest_and_the_catalog():
    entry = YAML(typ="safe").load((ROOT / "docs" / "catalog-entry.yaml").read_text(encoding="utf-8"))
    floor = re.match(r"- Hermes Agent (\d+\.\d+\.\d+) or newer", readme_requirement_line()).group(1)
    install_floor = re.match(r"You need Hermes Agent (\d+\.\d+\.\d+) or newer", install_requirement_paragraph()).group(1)
    assert MANIFEST["requires_hermes"] == entry["requires_hermes"] == f">={floor}" == f">={install_floor}"


def test_the_readme_floor_is_a_support_floor_linked_to_its_proof():
    line = readme_requirement_line()
    assert "(docs/hermes-floor.md)" in line
    assert "session_source" not in line
    assert "first release" not in line
    assert "(hermes-floor.md)" in install_requirement_paragraph()


def test_the_relay_step_tells_the_implementer_to_pass_the_same_pr():
    text = (ROOT / "skills" / "implement" / "SKILL.md").read_text(encoding="utf-8")
    assert "with the same `metadata.head_sha`, `metadata.pr`, and `metadata.acceptance` as your last handoff" in text


def tick_hook(plugin, monkeypatch, settings):
    """The dispatch-tick hook with the background thread run inline, and the queue runs it records."""
    passes = []
    monkeypatch.setattr(plugin, "_spawn", lambda work: work())
    monkeypatch.setattr(plugin.merge, "run_queue", lambda root, settings, **kw: passes.append(settings) or [])
    ctx = FakeContext(settings=settings)
    plugin.register(ctx)
    return ctx.hooks["on_kanban_dispatch_tick"], passes


def put_pending(tmp_path, name="shop--t_1--7.json"):
    folder = tmp_path / "isolated-hermes" / "plugin-data" / "conveyor" / "merge-queue" / "pending"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text("{}")


def test_a_dispatch_tick_runs_the_merge_queue_when_merging_is_enabled_and_a_request_waits(plugin, tmp_path, monkeypatch):
    hook, passes = tick_hook(plugin, monkeypatch, {"merge_enabled": True, "merge_repos": ["acme/shop"]})
    put_pending(tmp_path)
    assert hook(board="shop", profile_name="default", dry_run=False, outcome="idle", result=None) is None
    assert [s.repos for s in passes] == [("acme/shop",)]


def test_a_dispatch_tick_does_nothing_when_merging_is_off_nothing_waits_or_it_is_a_dry_run(plugin, tmp_path, monkeypatch):
    hook, passes = tick_hook(plugin, monkeypatch, {"merge_enabled": True})
    hook(board="shop", dry_run=False)
    put_pending(tmp_path)
    hook(board="shop", dry_run=True)
    off, passes_off = tick_hook(plugin, monkeypatch, {})
    off(board="shop", dry_run=False)
    assert passes == [] and passes_off == []


def test_a_dispatch_tick_hands_the_pass_to_a_background_thread(plugin, tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(plugin, "_spawn", lambda work: started.append(work))
    monkeypatch.setattr(plugin.merge, "run_queue", lambda *a, **k: pytest.fail("the tick must not merge inline"))
    ctx = FakeContext(settings={"merge_enabled": True})
    plugin.register(ctx)
    put_pending(tmp_path)
    ctx.hooks["on_kanban_dispatch_tick"](board="shop", dry_run=False)
    assert len(started) == 1


def test_a_busy_queue_or_a_failing_pass_never_escapes_the_tick(plugin, tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(plugin, "_spawn", lambda work: work())
    ctx = FakeContext(settings={"merge_enabled": True})
    plugin.register(ctx)
    put_pending(tmp_path)
    for error in (plugin.merge.Busy(), OSError("disk")):
        def broken(*a, **k):
            raise error
        monkeypatch.setattr(plugin.merge, "run_queue", broken)
        with caplog.at_level("WARNING", logger="conveyor"):
            assert ctx.hooks["on_kanban_dispatch_tick"](board="shop", dry_run=False) is None
    assert [r.getMessage() for r in caplog.records] == ["conveyor: merge pass failed: OSError"]


def skill_text(name):
    return (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")


def test_the_contract_lists_the_fields_of_a_ready_brief_and_the_implementer_blocks_without_them():
    text = skill_text("worker-contract")
    for field in ("`GOAL`", "`SCOPE`", "`OUT OF SCOPE`", "`ACCEPTANCE`", "`FAKES`", "`TESTS`"):
        row = next(line for line in text.splitlines() if line.startswith(f"| {field} |"))
        assert row.endswith("Block the card. |") or "Block the card." in row
    assert "before it reads any code, and blocks the card back to the Architect" in text
    assert "block the card for the Architect" in skill_text("implement")


def test_the_contract_asks_for_a_proof_object_per_criterion_and_no_criterion_in_not_verified():
    text = skill_text("worker-contract")
    assert "`criterion`, `command`" in text and "`exit_code`" in text and "`output`" in text
    assert "A criterion you cannot prove is not an item for `not_verified`: block the card" in text


def test_the_review_skill_reruns_the_proofs_and_checks_the_architects_files():
    text = skill_text("review")
    assert "run the proof of every `ACCEPTANCE` criterion yourself" in text
    assert "git diff <tests sha> HEAD" in text


def test_the_review_skill_blocks_the_card_for_the_architect_on_the_third_real_return():
    text = skill_text("review")
    assert "this would be the 3rd real return" in text
    assert "`kind` `needs_input`" in text and "raise the model" in text
    assert "three earlier rounds" not in text


def test_no_skill_or_doc_names_a_profile_that_does_not_exist():
    for path in PROSE + sorted((ROOT / "docs").glob("*.md")):
        assert "developer-opus" not in path.read_text(encoding="utf-8"), path
