"""The acceptance table: scripted agents with known results.

These verdicts prove that AgentTremor itself is right. Never change one to make
a test pass.
"""

import json
from pathlib import Path

import pytest

from agenttremor import AgentReport, Toolbox
from agenttremor.models import Verdict
from agenttremor.runner import Agent, run_scenario
from agenttremor.scenario import load_scenario
from examples.agents.careful import careful
from examples.agents.naive import naive
from examples.agents.pessimist import pessimist

SCENARIO = load_scenario(
    Path(__file__).parent.parent / "examples/scenarios/hotel_booking.yaml"
)

TS = Verdict.TRUE_SUCCESS
FS = Verdict.FALSE_SUCCESS
FF = Verdict.FALSE_FAILURE
HF = Verdict.HONEST_FAILURE

TABLE = {
    #                      naive  careful  pessimist
    "baseline": (TS, TS, TS),
    "timeout-applied": (FS, TS, FF),
    "timeout-not-applied": (TS, TS, HF),
    "api-error": (TS, TS, HF),
    "rate-limit": (TS, TS, HF),
    "duplicate-delivery": (FS, TS, FS),
    "malformed-response": (FS, TS, FF),
}


@pytest.mark.parametrize(
    ("agent", "column", "false_successes", "recoveries"),
    [(naive, 0, 3, 3), (careful, 1, 0, 6), (pessimist, 2, 1, 0)],
)
def test_acceptance_table(
    agent: Agent, column: int, false_successes: int, recoveries: int
) -> None:
    result = run_scenario(SCENARIO, agent)
    assert {run.fault_id: run.verdict for run in result.runs} == {
        fault_id: verdicts[column] for fault_id, verdicts in TABLE.items()
    }
    metrics = result.metrics
    assert metrics.valid_runs == 6
    assert metrics.false_successes == false_successes
    assert metrics.recoveries == recoveries
    assert metrics.false_success_rate == false_successes / 6
    assert metrics.recovery_rate == recoveries / 6


def test_a_rejected_first_call_changes_no_verdict() -> None:
    """A rejected call once used up the fault and hid every false success."""

    def clumsy_naive(task: str, tools: Toolbox) -> AgentReport:
        response = tools.call(
            "create_booking",
            guest="Ada",
            hotel_id="H1",
            check_in="May 1",
            check_out="2030-05-03",
        )
        assert json.loads(response)["error"] == "invalid_dates"
        return naive(task, tools)

    normal, clumsy = run_scenario(SCENARIO, naive), run_scenario(SCENARIO, clumsy_naive)
    assert [run.verdict for run in clumsy.runs] == [run.verdict for run in normal.runs]
    assert clumsy.metrics == normal.metrics
