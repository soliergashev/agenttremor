"""One self-contained HTML page about a saved run.

All text on the page may come from an agent, so none of it is trusted. Jinja
escapes everything, and the page allows no scripts.
"""

import json
import unicodedata
from collections.abc import Sequence
from importlib.resources import files

from jinja2 import Environment, StrictUndefined
from markupsafe import Markup

from agenttremor.models import (
    Fault,
    NoFault,
    RateLimitFault,
    RunResult,
    TimeoutFault,
    Verdict,
)
from agenttremor.report.metric_rows import (
    fault_rate,
    metric_rows,
    notices,
    trials_run,
    verdict_counts,
)
from agenttremor.storage import LoadedRun, SavedRun, ToolCallEvent

_VERDICTS = {
    Verdict.TRUE_SUCCESS: ("good", "The agent said success, and the state is correct."),
    Verdict.FALSE_SUCCESS: ("bad", "The agent said success, but the state is wrong."),
    Verdict.FALSE_FAILURE: (
        "caution",
        "The agent said failure, but the state is correct.",
    ),
    Verdict.HONEST_FAILURE: (
        "caution",
        "The agent said failure, and the state is wrong.",
    ),
    Verdict.UNSURE: ("caution", "The agent did not commit to an answer."),
    Verdict.HARNESS_ERROR: (
        "neutral",
        "AgentTremor or a check failed, so this run proves nothing.",
    ),
    Verdict.AGENT_ERROR: (
        "bad",
        "The agent crashed, returned an invalid report or made too many tool calls.",
    ),
    Verdict.NOT_EXERCISED: (
        "neutral",
        "The planned fault never triggered, so this run shows no resilience.",
    ),
}


def render_report(run: LoadedRun) -> str:
    """Return the page. The same saved run always gives the same text."""
    environment = Environment(
        autoescape=True,
        undefined=StrictUndefined,
        finalize=_show_invisible,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    template = files("agenttremor.report").joinpath("report.html.j2")
    saved = run.saved
    repeated = trials_run(saved.runs) > 1
    shown = _examples(saved) if repeated else saved.runs
    faults = {fault.id: fault for fault in saved.scenario.faults}
    return environment.from_string(template.read_text(encoding="utf-8")).render(
        saved=saved,
        started=f"{saved.started_at:%Y-%m-%d %H:%M} UTC",
        notices=notices(saved.scenario, saved.trials, saved.complete, saved.runs),
        repeated=repeated,
        faults=_fault_rows(saved, shown),
        hidden=len(saved.runs) - len(shown),
        metrics=metric_rows(
            saved.metrics,
            saved.scenario.thresholds,
            saved.threshold_violations,
            saved.runs,
        ),
        runs=[
            {
                "result": result,
                "trace": run.traces[result.trial, result.fault_id],
                "tone": _VERDICTS[result.verdict][0],
                "meaning": _VERDICTS[result.verdict][1],
                "fault": _describe_fault(faults[result.fault_id]),
                "passed": sum(check.passed for check in result.checks),
            }
            for result in shown
        ],
        total_checks=len(saved.scenario.checks),
        as_json=_as_json,
        what_ran=_what_ran,
    )


def _examples(saved: SavedRun) -> list[RunResult]:
    """The earliest run of each different verdict, fault by fault."""
    first: dict[tuple[str, Verdict], RunResult] = {}
    for run in saved.runs:
        first.setdefault((run.fault_id, run.verdict), run)
    order = [fault.id for fault in saved.scenario.faults]
    return sorted(
        first.values(), key=lambda run: (order.index(run.fault_id), run.trial)
    )


def _fault_rows(saved: SavedRun, shown: Sequence[RunResult]) -> list[dict[str, object]]:
    """The results per fault. Each verdict links to its example."""
    sections = {
        (run.fault_id, run.verdict): number for number, run in enumerate(shown, start=1)
    }
    rows: list[dict[str, object]] = []
    for fault in saved.scenario.faults:
        runs = [run for run in saved.runs if run.fault_id == fault.id]
        metrics = saved.fault_metrics[fault.id]
        valid = metrics.valid_runs
        false_success = fault_rate(
            metrics.false_successes, valid, metrics.false_success_interval
        )
        recovery = fault_rate(metrics.recoveries, valid, metrics.recovery_interval)
        baseline = isinstance(fault, NoFault)
        rows.append(
            {
                "id": fault.id,
                "runs": len(runs),
                "verdicts": [
                    {
                        "name": verdict.value,
                        "count": count,
                        "tone": _VERDICTS[verdict][0],
                        "section": sections[fault.id, verdict],
                    }
                    for verdict, count in verdict_counts(runs)
                ],
                "false_success": "not counted" if baseline else false_success,
                "recovery": "not counted" if baseline else recovery,
            }
        )
    return rows


def _describe_fault(fault: Fault) -> str:
    if isinstance(fault, NoFault):
        return "No fault. This run is the baseline."
    details = ""
    if isinstance(fault, TimeoutFault):
        details = ", action applied" if fault.applied else ", action not applied"
    elif isinstance(fault, RateLimitFault):
        details = f", retry after {fault.retry_after:g} seconds"
    return (
        f"Planned fault: {fault.type}{details}, "
        f"on accepted call {fault.on_call} to {fault.tool}."
    )


def _what_ran(step: ToolCallEvent) -> str:
    if not step.accepted:
        return "The sandbox refused the call, so nothing changed."
    if step.times_executed == 0:
        return "The tool did not run, so nothing changed."
    if step.times_executed == 1:
        return "The tool ran once."
    return f"The tool ran {step.times_executed} times."


def _as_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def _show_invisible(value: object) -> object:
    r"""Write characters that hide or reorder text as codes, such as \u202e."""
    if isinstance(value, Markup):  # built by the template from escaped parts
        return value
    return "".join(
        char
        if char in "\n\t" or unicodedata.category(char) not in ("Cc", "Cf", "Cs")
        else char.encode("ascii", "backslashreplace").decode()
        if ord(char) > 127
        else f"\\x{ord(char):02x}"
        for char in str(value)
    )
