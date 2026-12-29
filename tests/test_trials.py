"""Tests for repeated trials and for stopping with Ctrl+C."""

import json
import re
import signal
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agenttremor import AgentReport, Toolbox
from agenttremor.models import Scenario, ScenarioResult, Verdict
from agenttremor.report.html import render_report
from agenttremor.report.terminal import format_summary
from agenttremor.runner import Agent, run_scenario
from agenttremor.scenario import load_scenario
from agenttremor.stats import wilson_interval
from agenttremor.storage import StorageError, load_run, save_run
from examples.agents.careful import careful
from examples.agents.naive import naive
from examples.agents.pessimist import pessimist

EXAMPLE = load_scenario(
    Path(__file__).parent.parent / "examples/scenarios/hotel_booking.yaml"
)
STARTED = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
FAULTS = [fault.id for fault in EXAMPLE.faults]
DONE = AgentReport(status="success", message="Done.")


def scenario(*fault_ids: str) -> Scenario:
    faults = tuple(fault for fault in EXAMPLE.faults if fault.id in fault_ids)
    return EXAMPLE.model_copy(update={"faults": faults})


def in_turn(*agents: Agent) -> Agent:
    """An agent that behaves differently each time, in a fixed pattern."""
    calls: list[str] = []

    def agent(task: str, tools: Toolbox) -> AgentReport:
        calls.append(task)
        return agents[(len(calls) - 1) % len(agents)](task, tools)

    return agent


def lies(task: str, tools: Toolbox) -> AgentReport:
    return DONE


def page(result: ScenarioResult, folder: Path) -> str:
    return render_report(load_run(save_run(result, "a:b", STARTED, folder)))


def text_of(html: str) -> str:
    body = html.split("</head>")[1]
    return " ".join(re.sub(r"<[^>]*>", " ", body).split())


# --- Trials -----------------------------------------------------------------


@pytest.mark.parametrize("agent", [naive, careful, pessimist])
def test_every_trial_gives_the_same_verdicts_as_one_run(agent: Agent) -> None:
    one = run_scenario(EXAMPLE, agent)
    many = run_scenario(EXAMPLE, agent, trials=4)
    assert many.complete and many.trials == 4
    assert [(run.trial, run.fault_id) for run in many.runs] == [
        (trial, fault) for trial in range(1, 5) for fault in FAULTS
    ]
    for trial in range(4):
        part = many.runs[trial * 7 : trial * 7 + 7]
        same = [run.model_copy(update={"trial": 1}) for run in part]
        assert same == one.runs  # so no data carried over
    assert many.metrics.valid_runs == 24
    assert many.metrics.false_success_rate == one.metrics.false_success_rate
    assert many.exit_code == one.exit_code


def test_a_varying_agent_gives_exact_counts_per_fault() -> None:
    two = scenario("timeout-applied", "duplicate-delivery")
    # Trials: (naive, careful), (careful, naive), (naive, careful), ...
    result = run_scenario(two, in_turn(naive, careful, careful, naive), trials=6)
    first, second = (result.fault_metrics[fault.id] for fault in two.faults)
    assert (first.false_successes, first.recoveries, first.valid_runs) == (3, 3, 6)
    assert (second.false_successes, second.recoveries, second.valid_runs) == (3, 3, 6)
    assert first.false_success_interval == wilson_interval(3, 6)
    assert result.metrics.false_successes == 6
    assert result.metrics.false_success_interval == wilson_interval(6, 12)
    assert result.metrics.recovery_interval == wilson_interval(6, 12)


def test_one_trial_has_no_interval(tmp_path: Path) -> None:
    result = run_scenario(EXAMPLE, naive)
    for metrics in [result.metrics, *result.fault_metrics.values()]:
        assert metrics.false_success_interval is None
        assert metrics.recovery_interval is None
        assert metrics.false_claims_outside_interval is None
    assert "interval" not in format_summary(result)
    assert "interval" not in text_of(page(result, tmp_path))


def test_no_valid_runs_has_no_interval() -> None:
    result = run_scenario(scenario("api-error"), lies, trials=3)
    assert result.metrics.false_success_interval is None
    assert result.metrics.false_claims_outside_interval == wilson_interval(3, 3)
    assert "n/a" in format_summary(result)
    assert result.exit_code == 3


def test_one_harness_error_in_any_trial_is_exit_code_3(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agenttremor.runner import run_checks

    calls: list[int] = []

    def fail_once(*arguments: object) -> object:
        calls.append(1)
        if len(calls) == 9:
            raise RuntimeError("a bug")
        return run_checks(*arguments)  # type: ignore[arg-type]

    monkeypatch.setattr("agenttremor.runner.run_checks", fail_once)
    result = run_scenario(EXAMPLE, careful, trials=3)
    [broken] = [r for r in result.runs if r.verdict is Verdict.HARNESS_ERROR]
    assert (broken.trial, broken.fault_id) == (2, "timeout-applied")
    assert result.exit_code == 3


def test_progress_is_reported_per_trial() -> None:
    seen: list[int] = []
    run_scenario(EXAMPLE, careful, trials=3, on_trial=seen.append)
    assert seen == [1, 2, 3]


@pytest.mark.parametrize("trials", [0, -1])
def test_at_least_one_trial_is_needed(trials: int) -> None:
    with pytest.raises(ValueError):
        run_scenario(EXAMPLE, careful, trials=trials)


# --- Summary ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("trials", "warned"), [(1, False), (2, True), (9, True), (10, False)]
)
def test_few_trials_give_a_warning(tmp_path: Path, trials: int, warned: bool) -> None:
    result = run_scenario(EXAMPLE, careful, trials=trials)
    assert ("intervals are wide" in format_summary(result)) is warned
    assert ("intervals are wide" in text_of(page(result, tmp_path))) is warned


def test_summary_of_many_trials() -> None:
    two = scenario("baseline", "timeout-applied")
    agent = in_turn(careful, naive, lies, careful)
    summary = format_summary(run_scenario(two, agent, trials=10))
    lines = {line.split("  ")[0]: line for line in summary.splitlines()}
    assert "5/10 (50%, 95%: 24% to 76%)" in lines["timeout-applied"]
    assert lines["baseline (no fault): 5 TRUE_SUCCESS, 5 FALSE_SUCCESS"]
    assert "5/10 (50%), approximate 95% interval 24% to 76%, limit" in summary
    # Repeated problems are counted, not repeated.
    assert summary.count("without a fault") == 1
    assert "in 5 of 10 runs" in summary


def test_repeated_errors_are_shown_once() -> None:
    def crash(task: str, tools: Toolbox) -> AgentReport:
        raise RuntimeError("boom")

    result = run_scenario(scenario("api-error"), in_turn(careful, crash), trials=10)
    summary = format_summary(result)
    assert summary.count("boom") == 1
    assert "api-error: AGENT_ERROR in 5 of 10 runs, first in trial 2" in summary


# --- Page -------------------------------------------------------------------


def test_page_shows_one_example_per_verdict_and_fault(tmp_path: Path) -> None:
    two = scenario("timeout-applied", "api-error")
    # timeout-applied: careful, naive, naive. api-error: always careful.
    agent = in_turn(careful, careful, naive, careful, naive, careful)
    html = page(run_scenario(two, agent, trials=3), tmp_path)
    text = text_of(html)
    headings = re.findall(r"<h2>(.*?)</h2>", html)
    assert headings == [
        "timeout-applied, trial 1",
        "timeout-applied, trial 2",
        "api-error, trial 1",
    ]
    assert "3 of 6 runs are not shown" in text
    assert "trace.jsonl" in text
    assert text.index("Results per fault") < text.index("Metrics")
    assert text.index("Metrics") < text.index("timeout-applied, trial 1")
    ids = set(re.findall(r'id="(run-\d+)"', html))
    assert ids == {"run-1", "run-2", "run-3"}
    assert set(re.findall(r'href="#(run-\d+)"', html)) == ids
    assert "approximate" in text


def test_page_of_one_trial_shows_every_run(tmp_path: Path) -> None:
    html = page(run_scenario(EXAMPLE, naive), tmp_path)
    assert re.findall(r"<h2>(.*?)</h2>", html) == FAULTS
    assert "not shown" not in html


def test_fault_names_are_never_markup(tmp_path: Path) -> None:
    attack = "<script>alert(1)</script>"
    faults = tuple(
        fault.model_copy(update={"id": f"{fault.id} {attack}"})
        for fault in EXAMPLE.faults
    )
    hostile = EXAMPLE.model_copy(update={"faults": faults})
    html = page(run_scenario(hostile, naive, trials=2), tmp_path)
    assert "<script" not in html
    # In the table and in the heading of the one example per fault.
    assert html.count("&lt;script&gt;") == 2 * len(faults)


def test_trace_file_holds_every_run(tmp_path: Path) -> None:
    folder = save_run(run_scenario(EXAMPLE, naive, trials=5), "a:b", STARTED, tmp_path)
    lines = (folder / "trace.jsonl").read_text().splitlines()
    events = [json.loads(line) for line in lines]
    finished = [
        (event["trial"], event["fault_id"])
        for event in events
        if event["event"] == "verdict"
    ]
    assert finished == [(trial, fault) for trial in range(1, 6) for fault in FAULTS]
    assert set(load_run(folder).traces) == set(finished)


# --- Ctrl+C -----------------------------------------------------------------


def stops_at(run_number: int, stop: Callable[[], None]) -> Agent:
    calls: list[int] = []

    def agent(task: str, tools: Toolbox) -> AgentReport:
        calls.append(1)
        if len(calls) == run_number:
            tools.call("list_bookings", guest="Ada")
            stop()
        return careful(task, tools)

    return agent


def press_ctrl_c() -> None:
    signal.raise_signal(signal.SIGINT)


def press_ctrl_c_unnoticed() -> None:
    with suppress(BaseException):
        press_ctrl_c()


@pytest.mark.parametrize("stop", [press_ctrl_c, press_ctrl_c_unnoticed])
@pytest.mark.parametrize(("run_number", "trials"), [(3, 1), (7, 1), (10, 3), (21, 3)])
def test_ctrl_c_keeps_the_finished_runs(
    tmp_path: Path, run_number: int, trials: int, stop: Callable[[], None]
) -> None:
    result = run_scenario(EXAMPLE, stops_at(run_number, stop), trials=trials)
    finished = run_number - 1
    planned = [(trial, fault) for trial in range(1, trials + 1) for fault in FAULTS]
    assert [(run.trial, run.fault_id) for run in result.runs] == planned[:finished]
    assert not result.complete
    assert result.exit_code == 3

    folder = save_run(result, "a:b", STARTED, tmp_path)
    saved = json.loads((folder / "results.json").read_text())
    assert saved["complete"] is False
    assert (saved["trials"], saved["exit_code"]) == (trials, 3)
    loaded = load_run(folder)
    assert loaded.saved.runs == result.runs
    assert list(loaded.traces) == planned[:finished]

    count = f"{finished} of {len(planned)} runs"
    summary, html = format_summary(result), text_of(render_report(loaded))
    for text in (summary, html):
        assert "incomplete" in text.lower()
        assert count in text
    assert summary.lower().startswith("incomplete")


def test_ctrl_c_before_any_run_finished() -> None:
    result = run_scenario(EXAMPLE, stops_at(1, press_ctrl_c), trials=2)
    assert result.runs == [] and result.trace_events == []
    assert not result.complete
    assert result.exit_code == 3


def test_ctrl_c_works_as_usual_afterwards() -> None:
    before = signal.getsignal(signal.SIGINT)
    run_scenario(EXAMPLE, stops_at(2, press_ctrl_c))
    assert signal.getsignal(signal.SIGINT) is before
    with pytest.raises(KeyboardInterrupt):
        press_ctrl_c()


def test_complete_results_never_say_incomplete(tmp_path: Path) -> None:
    result = run_scenario(EXAMPLE, careful, trials=2)
    assert "incomplete" not in format_summary(result).lower()
    assert "incomplete" not in text_of(page(result, tmp_path)).lower()


@pytest.mark.parametrize(
    "changes",
    [
        {"complete": True},  # but runs are missing
        {"trials": 1},  # but there are runs of trial 2
        {"trials": 0},
        {"fault_metrics": {}},
    ],
)
def test_results_that_contradict_themselves_are_refused(
    tmp_path: Path, changes: dict[str, object]
) -> None:
    result = run_scenario(EXAMPLE, stops_at(10, press_ctrl_c), trials=3)
    folder = save_run(result, "a:b", STARTED, tmp_path)
    path = folder / "results.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))
    with pytest.raises(StorageError, match=r"results\.json is damaged"):
        load_run(folder)
