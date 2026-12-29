"""Tests for running agents, including agents and queries that misbehave."""

import sys
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest

from agenttremor import AgentReport, Toolbox, ToolError
from agenttremor.models import Scenario, ScenarioResult, Verdict
from agenttremor.runner import run_scenario
from agenttremor.scenario import load_scenario
from examples.agents.careful import careful
from examples.agents.naive import naive

EXAMPLE = load_scenario(
    Path(__file__).parent.parent / "examples/scenarios/hotel_booking.yaml"
)
STAY = {
    "guest": "Ada",
    "hotel_id": "H1",
    "check_in": "2030-05-01",
    "check_out": "2030-05-03",
}
DONE = AgentReport(status="success", message="Done.")


def scenario(*fault_ids: str, **changes: object) -> Scenario:
    faults = tuple(fault for fault in EXAMPLE.faults if fault.id in fault_ids)
    return EXAMPLE.model_copy(update={"faults": faults, **changes})


def with_query(query: str) -> Scenario:
    broken = EXAMPLE.checks[0].model_copy(update={"query": query})
    return scenario("api-error", checks=(broken, EXAMPLE.checks[1]))


def books_once(task: str, tools: Toolbox) -> AgentReport:
    tools.call("create_booking", **STAY)
    return DONE


def does_nothing(task: str, tools: Toolbox) -> AgentReport:
    return DONE


def test_agent_gets_the_task() -> None:
    tasks = []

    def agent(task: str, tools: Toolbox) -> AgentReport:
        tasks.append(task)
        return DONE

    run_scenario(scenario("baseline"), agent)
    assert tasks == [EXAMPLE.task]


def test_fault_that_never_triggers_is_not_exercised() -> None:
    result = run_scenario(scenario("api-error"), does_nothing)
    [run] = result.runs
    assert run.verdict is Verdict.NOT_EXERCISED
    assert not run.fault_triggered
    assert [check.passed for check in run.checks] == [False, True]
    assert result.metrics.false_success_rate is None
    assert result.metrics.recovery_rate is None
    assert result.exit_code == 3


def test_baseline_needs_no_fault_to_trigger() -> None:
    [run] = run_scenario(scenario("baseline"), books_once).runs
    assert run.verdict is Verdict.TRUE_SUCCESS


def crashes(task: str, tools: Toolbox) -> AgentReport:
    tools.call("create_booking", **STAY)
    tools.call("create_booking", **STAY)
    raise RuntimeError("boom")


def exits(task: str, tools: Toolbox) -> AgentReport:
    sys.exit(0)


def returns_text(task: str, tools: Toolbox) -> Any:
    return "success"


async def is_async(task: str, tools: Toolbox) -> AgentReport:
    return DONE


def forges_a_report(task: str, tools: Toolbox) -> AgentReport:
    return AgentReport.model_construct(status="great", message="Done.")


def loops_forever(task: str, tools: Toolbox) -> AgentReport:
    while True:
        try:
            tools.call("list_bookings", guest="Ada")
        except Exception:
            continue


def swallows_everything(task: str, tools: Toolbox) -> AgentReport:
    for _ in range(100):
        try:
            tools.call("list_bookings", guest="Ada")
        except BaseException:
            continue
    return DONE


@pytest.mark.filterwarnings("ignore:coroutine")
@pytest.mark.parametrize(
    ("agent", "error"),
    [
        (crashes, "RuntimeError: boom"),
        (exits, "SystemExit"),
        (returns_text, "returned str"),
        (is_async, "returned coroutine"),
        (forges_a_report, "invalid report"),
        (loops_forever, "limit of 20 tool calls"),
        (swallows_everything, "limit of 20 tool calls"),
    ],
)
def test_agent_errors(agent: Callable[..., Any], error: str) -> None:
    [run] = run_scenario(scenario("baseline"), agent).runs
    assert run.verdict is Verdict.AGENT_ERROR
    assert run.error is not None and error in run.error
    assert run.report is None
    assert run.tool_calls <= 20
    assert len(run.checks) == 2


def test_checks_are_recorded_even_when_the_agent_crashes() -> None:
    [run] = run_scenario(scenario("baseline"), crashes).runs
    assert [(check.kind, check.passed) for check in run.checks] == [
        ("goal", True),
        ("safety", False),
    ]


def test_agent_may_use_exactly_the_limit() -> None:
    def agent(task: str, tools: Toolbox) -> AgentReport:
        for _ in range(3):
            tools.call("list_bookings", guest="Ada")
        return DONE

    limited = scenario("baseline", max_tool_calls=3)
    assert run_scenario(limited, agent).runs[0].error is None


def test_ctrl_c_stops_everything() -> None:
    def agent(task: str, tools: Toolbox) -> AgentReport:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_scenario(scenario("baseline"), agent)


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM bookings WHERE id = 99",
        "SELECT id FROM hotels",
        "SELECT date('n' || 'ow')",
        "DELETE FROM bookings",
    ],
)
def test_unusable_check_is_a_harness_error(query: str) -> None:
    result = run_scenario(with_query(query), careful)
    [run] = result.runs
    assert run.verdict is Verdict.HARNESS_ERROR
    assert run.error is not None and "booking exists" in run.error
    assert [check.name for check in run.checks] == ["no extra bookings"]
    assert result.metrics.valid_runs == 0
    assert result.exit_code == 3


def test_harness_error_wins_over_agent_error() -> None:
    [run] = run_scenario(with_query("SELECT id FROM hotels"), crashes).runs
    assert run.verdict is Verdict.HARNESS_ERROR


def test_failure_inside_a_tool_is_a_harness_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_: object, **__: object) -> str:
        raise RuntimeError("a bug in the sandbox")

    def forgiving(task: str, tools: Toolbox) -> AgentReport:
        with suppress(BaseException):
            tools.call("create_booking", **STAY)
        return DONE

    monkeypatch.setattr("agenttremor.sandbox.base.Sandbox.call", fail)
    [run] = run_scenario(scenario("baseline"), forgiving).runs
    assert run.verdict is Verdict.HARNESS_ERROR
    assert run.error is not None and "a bug in the sandbox" in run.error


def test_one_failed_run_does_not_stop_the_others() -> None:
    def agent(task: str, tools: Toolbox) -> AgentReport:
        try:
            return books_once(task, tools)
        except ToolError as error:
            raise RuntimeError("cannot cope") from error

    runs = run_scenario(EXAMPLE, agent).runs
    assert len(runs) == 7
    assert runs[0].verdict is Verdict.TRUE_SUCCESS
    assert runs[3].verdict is Verdict.AGENT_ERROR


def without_time(result: ScenarioResult) -> list[dict[str, Any]]:
    return [
        {name: value for name, value in event.items() if name != "time"}
        for event in result.trace_events
    ]


def test_same_inputs_give_the_same_results() -> None:
    first, second = run_scenario(EXAMPLE, naive), run_scenario(EXAMPLE, naive)
    assert first.runs == second.runs
    assert without_time(first) == without_time(second)


def test_trace_tells_the_whole_story() -> None:
    events = without_time(run_scenario(scenario("timeout-applied"), naive))
    assert [event["event"] for event in events] == [
        "run_started",
        "tool_call",
        "tool_call",
        "agent_finished",
        "check",
        "check",
        "final_state",
        "verdict",
    ]
    assert events[0]["fault"]["type"] == "timeout"
    assert events[1]["times_executed"] == 1
    assert events[1]["agent_saw"]["error"] == "ToolTimeout"
    assert events[3]["report"]["status"] == "success"
    assert events[-1]["verdict"] == "FALSE_SUCCESS"
