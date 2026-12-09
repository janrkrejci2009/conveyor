import json

import pytest

from conveyor import kanban


class Terminal:
    """`ctx.dispatch_tool` for the terminal tool: records each call and returns `result`."""

    def __init__(self, result):
        self.result, self.calls = result, []

    def __call__(self, name, args):
        self.calls.append((name, args))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_the_terminal_runner_quotes_each_argument_and_passes_the_timeout():
    terminal = Terminal(json.dumps({"output": "done", "exit_code": 0, "error": None}))
    done = kanban.terminal_runner(terminal)(["hermes", "kanban", "--board", "my board", "set-model", "t_1", "it's"], 12)
    assert terminal.calls == [("terminal", {
        "command": "hermes kanban --board 'my board' set-model t_1 'it'\"'\"'s'", "timeout": 12})]
    assert (done.returncode, done.stdout) == (0, "done")


def test_the_terminal_runner_reads_the_exit_code_of_the_result():
    done = kanban.terminal_runner(Terminal(json.dumps({"output": "boom", "exit_code": 3, "error": None})))(
        ["hermes"], 12)
    assert (done.returncode, done.stdout) == (3, "boom")


@pytest.mark.parametrize("result", [
    "not json",
    json.dumps(["a list"]),
    json.dumps({"output": "", "exit_code": None, "error": "Command timed out after 12 seconds"}),
    json.dumps({"output": "", "exit_code": True, "error": None}),
    json.dumps({"error": "terminal tool is disabled"}),
    RuntimeError("no terminal tool"),
])
def test_a_terminal_result_without_an_exit_code_is_a_failure(result):
    done = kanban.terminal_runner(Terminal(result))(["hermes"], 12)
    assert done.returncode == 124
    assert done.stdout == ""


def test_a_truncated_terminal_result_is_read_whole_from_the_spill_file(tmp_path):
    spill = tmp_path / "spill.txt"
    spill.write_text('{"task": {"id": "t_1"}, "runs": []}', encoding="utf-8")
    result = json.dumps({"output": '{"task": ... [OUTPUT TRUNCATED] ...', "exit_code": 0, "error": None,
                         "full_output_path": str(spill)})
    done = kanban.terminal_runner(Terminal(result))(["hermes"], 12)
    assert (done.returncode, done.stdout) == (0, '{"task": {"id": "t_1"}, "runs": []}')


def test_a_truncated_terminal_result_whose_spill_file_is_gone_is_a_failure(tmp_path):
    result = json.dumps({"output": "{", "exit_code": 0, "error": None, "full_output_path": str(tmp_path / "gone")})
    assert kanban.terminal_runner(Terminal(result))(["hermes"], 12).returncode == 124


def test_a_show_that_is_not_json_has_no_live_run():
    assert kanban.run_is_live("not json", "7") is None


@pytest.mark.parametrize("run_id, expected", [("7", True), ("6", False), ("9", False), ("", False)])
def test_a_run_is_live_while_it_is_open(run_id, expected):
    shown = json.dumps({"runs": [{"id": 6, "ended_at": 5}, {"id": 7, "ended_at": None}]})
    assert kanban.run_is_live(shown, run_id) is expected
