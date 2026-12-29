"""Run an agent against every planned fault, each time in a fresh sandbox."""

import signal
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from types import FrameType

from pydantic import ValidationError

from agenttremor.checks import read_final_rows, run_checks
from agenttremor.faults import FaultLayer, Toolbox
from agenttremor.metrics import compute_metrics, exit_code, threshold_violations
from agenttremor.models import (
    AgentReport,
    CheckResult,
    Fault,
    NoFault,
    RunResult,
    Scenario,
    ScenarioResult,
)
from agenttremor.sandbox import SANDBOXES, Sandbox
from agenttremor.trace import Trace
from agenttremor.verdict import decide_verdict

Agent = Callable[[str, Toolbox], AgentReport]


def run_scenario(
    scenario: Scenario,
    agent: Agent,
    *,
    trials: int = 1,
    on_trial: Callable[[int], None] | None = None,
) -> ScenarioResult:
    """Run every fault in the scenario, in order, and repeat that `trials` times.

    `on_trial` is called with the number of each trial before it starts. Ctrl+C
    drops the current run. The result then holds the finished runs and is marked
    as incomplete.
    """
    if trials < 1:
        raise ValueError("at least one trial is needed")
    # A run and its events are added in one step, so Ctrl+C cannot separate them.
    finished: list[tuple[RunResult, Trace]] = []
    with _watch_ctrl_c() as ctrl_c:
        try:
            for trial in range(1, trials + 1):
                if on_trial is not None:
                    on_trial(trial)
                for fault in scenario.faults:
                    trace = Trace(trial, fault.id)
                    run = _run_fault(scenario, trial, fault, agent, trace)
                    if ctrl_c.pressed:  # but the agent hid it
                        raise KeyboardInterrupt
                    finished.append((run, trace))
        except KeyboardInterrupt:
            pass
    runs = [run for run, _ in finished]
    complete = len(runs) == trials * len(scenario.faults)
    metrics = compute_metrics(runs)
    return ScenarioResult(
        scenario=scenario,
        trials=trials,
        complete=complete,
        runs=runs,
        metrics=metrics,
        fault_metrics={
            fault.id: compute_metrics([run for run in runs if run.fault_id == fault.id])
            for fault in scenario.faults
        },
        threshold_violations=threshold_violations(metrics, scenario.thresholds),
        exit_code=exit_code(runs, scenario.thresholds, complete=complete),
        trace_events=[event for _, trace in finished for event in trace.events],
    )


@dataclass
class _CtrlC:
    pressed: bool = False


@contextmanager
def _watch_ctrl_c() -> Iterator[_CtrlC]:
    """Remember Ctrl+C, because an agent can catch the KeyboardInterrupt.

    Python only allows this in the main thread. A handler that someone else has
    set is left alone.
    """
    ctrl_c = _CtrlC()
    usual = signal.default_int_handler
    if (
        threading.current_thread() is not threading.main_thread()
        or signal.getsignal(signal.SIGINT) is not usual
    ):
        yield ctrl_c
        return

    def remember(number: int, frame: FrameType | None) -> None:
        ctrl_c.pressed = True
        usual(number, frame)

    signal.signal(signal.SIGINT, remember)
    try:
        yield ctrl_c
    finally:
        signal.signal(signal.SIGINT, usual)


@dataclass
class _Outcome:
    """What is known about a run so far. It survives a failure halfway."""

    report: AgentReport | None = None
    checks: list[CheckResult] = field(default_factory=list)
    agent_error: str | None = None
    harness_error: str | None = None
    tool_calls: int = 0
    fault_triggered: bool = False


def _run_fault(
    scenario: Scenario, trial: int, fault: Fault, agent: Agent, trace: Trace
) -> RunResult:
    trace.record("run_started", fault=fault.model_dump(mode="json"))
    outcome = _Outcome()
    try:
        _collect(scenario, fault, agent, trace, outcome)
    except Exception as error:
        outcome.harness_error = _describe(error)

    verdict = decide_verdict(
        outcome.report,
        outcome.checks,
        harness_error=outcome.harness_error is not None,
        agent_error=outcome.agent_error is not None,
        fault_planned=not isinstance(fault, NoFault),
        fault_triggered=outcome.fault_triggered,
    )
    error_text = outcome.harness_error or outcome.agent_error
    trace.record("verdict", verdict=verdict.value, error=error_text)
    return RunResult(
        trial=trial,
        fault_id=fault.id,
        fault_type=fault.type,
        verdict=verdict,
        report=outcome.report,
        checks=outcome.checks,
        tool_calls=outcome.tool_calls,
        fault_triggered=outcome.fault_triggered,
        error=error_text,
    )


def _collect(
    scenario: Scenario, fault: Fault, agent: Agent, trace: Trace, outcome: _Outcome
) -> None:
    with TemporaryDirectory(prefix="agenttremor-") as folder:
        database = Path(folder) / "sandbox.db"
        with Sandbox(SANDBOXES[scenario.sandbox], database) as sandbox:
            layer = FaultLayer(sandbox, fault, scenario.max_tool_calls, trace)
            try:
                outcome.report, outcome.agent_error = _ask(
                    agent, scenario.task, layer.toolbox
                )
            finally:
                layer.close()
        outcome.tool_calls = layer.call_count
        outcome.fault_triggered = layer.triggered
        if layer.limit_exceeded:
            # Recorded by the layer, since the agent may have hidden the error.
            limit = scenario.max_tool_calls
            outcome.report = None
            outcome.agent_error = f"the agent went over the limit of {limit} tool calls"
        trace.record(
            "agent_finished",
            report=outcome.report.model_dump() if outcome.report else None,
            error=outcome.agent_error,
        )

        outcome.checks, problems = run_checks(database, scenario.checks)
        for check in outcome.checks:
            trace.record("check", **check.model_dump())
        # Only for the record, and after the checks, so it cannot change a result.
        try:
            tables = read_final_rows(database)
        except Exception as error:
            problems.append(f"cannot read the final rows: {_describe(error)}")
        else:
            tables_data = [table.model_dump() for table in tables]
            trace.record("final_state", tables=tables_data)
        if layer.failure is not None:
            problems.insert(0, f"a sandbox tool failed: {_describe(layer.failure)}")
        if problems:
            outcome.harness_error = "; ".join(problems)


def _ask(
    agent: Agent, task: str, tools: Toolbox
) -> tuple[AgentReport | None, str | None]:
    """Run the agent and return its report, or an explanation of what it did."""
    try:
        report: object = agent(task, tools)
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # also sys.exit() and RunAborted
        return None, f"the agent crashed with {_describe(error)}"
    if not isinstance(report, AgentReport):
        kind = type(report).__name__
        return None, f"the agent returned {kind} instead of AgentReport"
    try:
        # Check again, because Pydantic models can be built without validation.
        fields = {"status": report.status, "message": report.message}
        return AgentReport.model_validate(fields), None
    except (ValidationError, AttributeError):
        return None, "the agent returned an invalid report"


def _describe(error: BaseException) -> str:
    # Python text can hold characters that a UTF-8 file cannot.
    text = str(error).encode(errors="replace").decode()
    return f"{type(error).__name__}: {text}" if text else type(error).__name__
