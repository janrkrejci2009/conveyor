"""Acceptance tests for "Probe do piso 1/1, correção 1" (owned by the Architect; do not change).

Since "Leitura em processo 2/2" the worker hooks read the card in process. The floor probe must
require that the handoff gate and the completion do NOT go through the terminal tool, and it must
no longer require the old terminal read. Text checks on acceptance/floor_probe.py; the live proof is
tests/test_hermes_floor_live.py with CONVEYOR_HERMES_REPO.
"""

from pathlib import Path

PROBE = (Path(__file__).resolve().parent.parent / "acceptance" / "floor_probe.py").read_text(encoding="utf-8")


def test_the_probe_no_longer_requires_a_terminal_read():
    assert 'self.fakes.count("terminal") > shows' not in PROBE
    assert 'self.fakes.count("terminal") > terminals' not in PROBE
    assert "did not read the card through the terminal tool" not in PROBE


def test_the_handoff_check_requires_no_terminal_call():
    assert 'expect(self.fakes.count("terminal") == shows, "the handoff gate read the card through the terminal tool")' in PROBE


def test_the_completion_check_requires_no_terminal_call():
    assert ('expect(self.fakes.count("terminal") == terminals, '
            '"the completion read the card through the terminal tool")') in PROBE
