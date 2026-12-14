"""Implementer's tests for the piece `merge_check_run`: the cases the Architect's file does not reach."""

import json
import sys
from pathlib import Path

import pytest

from conveyor import merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_main import saved, world  # noqa: E402,F401
from test_v31_merge_check_run import (NO_RUN, CFake, NOT_FOUND, SKIP, WF, build, cfake, check, edit, go,  # noqa: E402
                                      job, lines_of, one, pages, publish, refused, run, scene, settings)


class Unprotected(CFake):
    """main without protection, so a second required name needs no pinned rule."""

    def __call__(self, argv, stdin=None):
        if list(argv[:2]) == ["gh", "api"] and argv[-1].endswith("/branches/main"):
            self.note(list(argv))
            return merge.CommandResult(0, json.dumps({"name": "main", "protected": False}), "")
        return super().__call__(argv, stdin)


def test_a_runs_list_that_answers_404_is_refused_and_not_retried(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    outcome = refused(world, cfake(repo, head, main_read, runs_raw=NOT_FOUND), NO_RUN)
    assert outcome.attempts == 0


@pytest.mark.parametrize("answer", [merge.CommandResult(1, "", "HTTP 403"), merge.CommandResult(1, "", "no network")],
                         ids=["403", "no-http-code"])
def test_another_failed_call_is_the_bounded_retry_ci_query_failed(world, tmp_path, answer):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, always_open=True, runs_raw=answer)
    first = one(world, fake, settings(attempts=2))
    assert (first.action, first.detail) == ("retry", "ci-query-failed") and fake.merges() == []
    (second,) = merge.run_queue(world.root, settings(attempts=2), runner=fake)
    assert (second.action, second.detail) == ("failed", "ci-query-failed") and fake.merges() == []


@pytest.mark.parametrize("raw", ["[]", "null", json.dumps([[]]), json.dumps([{"workflow_runs": {}}])],
                         ids=["no-page", "null", "page-not-object", "list-not-a-list"])
def test_an_odd_runs_answer_is_leitura_falhou(world, tmp_path, raw):
    repo, head, main_read = scene(tmp_path)
    refused(world, cfake(repo, head, main_read, runs_raw=raw), "leitura-falhou")


@pytest.mark.parametrize("path", [".github/workflows/../workflows/verify.yml", "README", ".github/workflows/x\nverify.yml",
                                  ".github/workflows/"])
def test_a_path_that_is_not_a_clean_workflow_file_is_workflow_diferente(world, tmp_path, path):
    repo, head, main_read = scene(tmp_path)
    refused(world, cfake(repo, head, main_read, runs=[run(11, head, path=path)]), "workflow-diferente")


def test_a_run_path_that_is_not_text_is_leitura_falhou(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    refused(world, cfake(repo, head, main_read, runs=[run(11, head, path=None)]), "leitura-falhou")


def test_an_invalid_pull_request_run_beside_an_honest_one_is_workflow_diferente(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, {".github/workflows/other.yml": "name: other\\n"})
    fake = cfake(repo, head, publish(repo, m0), runs=[run(11, head), run(12, head, path=".github/workflows/other.yml")],
                 jobs={11: [job(1, 11)], 12: [job(2, 12)]})
    refused(world, fake, "workflow-diferente")


def test_a_second_name_without_a_job_is_refused_even_when_the_first_has_one(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    lint = {**check(2, head=head, suite=100), "name": "lint"}
    fake = cfake(repo, head, main_read, checks=[check(1, head=head), lint])
    fake.__class__ = Unprotected
    cfg = merge.MergeSettings(enabled=True, repos=("o/r",), required_checks={"o/r": ("test", "lint")},
                              unprotected_repos=("o/r",), v31={"merge_check_run": "on"})
    refused(world, fake, NO_RUN, cfg)


def test_the_jobs_of_a_rerun_match_the_latest_check_of_the_suite(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, checks=[check(1, head=head), check(3, head=head)], jobs={11: [job(3, 11)]})
    assert one(world, fake).action == "merged"


def test_jobs_on_two_pages_are_all_read(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    raw = json.dumps([{"total_count": 2, "jobs": [job(7, 11)]}, {"total_count": 2, "jobs": [job(1, 11)]}])
    assert one(world, cfake(repo, head, main_read, jobs_raw=raw)).action == "merged"


@pytest.mark.parametrize("message", ["work skip-checks:true", "work [No CI]"])
def test_marker_spelling_variants_are_refused(world, tmp_path, message):
    repo, head, main_read = scene(tmp_path, message=message)
    refused(world, cfake(repo, head, main_read), SKIP)


def test_a_refusal_run_twice_stays_one_failed_entry_and_never_merges(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, checks=[check(99, head=head)])
    refused(world, fake, NO_RUN)
    assert go(world, fake, settings()) == []  # the same completion is not queued again
    assert fake.merges() == [] and saved(world.root, "failed")["code"] == NO_RUN


def test_shadow_writes_one_line_per_pass_and_the_text_holds_no_value(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, runs=[])
    assert one(world, fake, settings("shadow")).action == "merged"
    assert lines_of(world) == [("merge_check_run", "t_1", NO_RUN, head)]


def test_a_failed_mirror_read_in_on_mode_is_leitura_falhou(world, tmp_path):
    from conveyor import safegit
    repo, head, main_read = scene(tmp_path)
    world.spy.hook = lambda argv, env: safegit.Result(1, b"", b"") if "commit" in argv and "cat-file" in argv else None
    refused(world, cfake(repo, head, main_read), "leitura-falhou")


def test_the_workflow_file_is_compared_by_blob_with_main(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, {WF: "name: verify\\n# same name, other text\\n"})
    refused(world, cfake(repo, head, publish(repo, m0)), "workflow-diferente")
