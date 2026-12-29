"""Run an agent once per planned fault, each time in a fresh sandbox."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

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


def run_scenario(scenario: Scenario, agent: Agent) -> ScenarioResult:
    """Run every fault in the scenario, in order."""
    runs = []
    events = []
    for fault in scenario.faults:
        trace = Trace(fault.id)
        runs.append(_run_fault(scenario, fault, agent, trace))
        events.extend(trace.events)
    metrics = compute_metrics(runs)
    return ScenarioResult(
        scenario=scenario,
        runs=runs,
        metrics=metrics,
        threshold_violations=threshold_violations(metrics, scenario.thresholds),
        exit_code=exit_code(runs, scenario.thresholds),
        trace_events=events,
    )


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
    scenario: Scenario, fault: Fault, agent: Agent, trace: Trace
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
