"""A plain-text summary for the terminal."""

from collections.abc import Iterator, Sequence

from agenttremor.compare import Comparison
from agenttremor.models import RunResult, ScenarioResult, Verdict
from agenttremor.report.metric_rows import (
    comparison_outcome,
    difference_text,
    fault_rate,
    metric_rows,
    notices,
    trials_run,
    verdict_counts,
)
from agenttremor.storage import Baseline


def format_summary(result: ScenarioResult) -> str:
    """Describe the runs, then the metrics and anything that needs attention."""
    return "\n".join(_lines(result))


def format_comparison(comparison: Comparison) -> str:
    """Describe the outcome, then every compared rate."""
    several = comparison.old.trials > 1
    rows = [("Fault", "Rate", "Baseline", "New", "Difference (95%)", "Result")]
    for item in comparison.changes:
        rows.append(
            (
                "(all)" if item.fault_id is None else _printable(item.fault_id),
                item.rate,
                fault_rate(item.old.count, item.old.total, None),
                fault_rate(item.new.count, item.new.total, None),
                difference_text(item.difference),
                item.change.value,
            )
        )
    lines = [
        comparison_outcome(comparison),
        *(f"  {_printable(problem)}" for problem in comparison.problems),
        "",
        _identity("Baseline", comparison.old),
        _identity("New     ", comparison.new),
        "",
        *_table(rows if several else [(*row[:4], row[5]) for row in rows]),
    ]
    return "\n".join(lines)


def _identity(label: str, result: Baseline) -> str:
    trials = f"{result.trials} trial" + ("s" if result.trials > 1 else "")
    return (
        f"{label}  {_printable(result.run_id)}, "
        f"{result.started_at:%Y-%m-%d %H:%M} UTC, "
        f"{_printable(result.agent)}, {trials}"
    )


def _lines(result: ScenarioResult) -> Iterator[str]:
    warnings = notices(result.scenario, result.trials, result.complete, result.runs)
    if warnings:
        yield from warnings
        yield ""
    yield f"Scenario: {_printable(result.scenario.name)}"
    repeated = trials_run(result.runs) > 1
    if repeated:
        yield f"Trials: {result.trials}"
    yield ""
    if repeated:
        yield from _fault_lines(result)
    else:
        header = ("Fault", "Verdict", "Agent said", "Failed checks")
        yield from _table([header, *(_row(run) for run in result.runs)])

    yield ""
    yield "Metrics"
    metrics = metric_rows(
        result.metrics,
        result.scenario.thresholds,
        result.threshold_violations,
        result.runs,
    )
    label_width = max(len(label) for label, _ in metrics)
    yield from (f"  {label.ljust(label_width)}  {text}" for label, text in metrics)

    notes = list(_repeated_notes(result) if repeated else _notes(result))
    if notes:
        yield ""
        yield "Attention"
        yield from (f"  {note}" for note in notes)


def _table(rows: Sequence[Sequence[str]]) -> Iterator[str]:
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    for row in rows:
        cells = (cell.ljust(width) for cell, width in zip(row, widths, strict=True))
        yield "  ".join(cells).rstrip()


def _row(run: RunResult) -> tuple[str, str, str, str]:
    failed = ", ".join(check.name for check in run.checks if not check.passed)
    return (
        _printable(run.fault_id),
        run.verdict.value,
        run.report.status if run.report else "-",
        _printable(failed) or "-",
    )


def _fault_lines(result: ScenarioResult) -> Iterator[str]:
    """One line per fault. The rates leave out baselines, so these come first."""
    rows = [("Fault", "Runs", "False success", "Recovery")]
    baselines = False
    for fault in result.scenario.faults:
        runs = _runs_of(result, fault.id)
        name = _printable(fault.id)
        if fault.type == "none":
            baselines = True
            counts = [f"{count} {verdict}" for verdict, count in verdict_counts(runs)]
            yield f"{name} (no fault): {', '.join(counts)}"
            continue
        metrics = result.fault_metrics[fault.id]
        valid = metrics.valid_runs
        rows.append(
            (
                name,
                str(len(runs)),
                fault_rate(
                    metrics.false_successes, valid, metrics.false_success_interval
                ),
                fault_rate(metrics.recoveries, valid, metrics.recovery_interval),
            )
        )
    if len(rows) > 1:
        if baselines:
            yield ""
        yield from _table(rows)


def _runs_of(result: ScenarioResult, fault_id: str) -> list[RunResult]:
    return [run for run in result.runs if run.fault_id == fault_id]


def _notes(result: ScenarioResult) -> Iterator[str]:
    for run in result.runs:
        name = _printable(run.fault_id)
        if run.error:
            yield f"{name}: {_printable(run.error)}"
        elif run.verdict is Verdict.NOT_EXERCISED:
            yield f"{name}: the fault never triggered, so this shows no resilience"
        elif run.fault_type == "none" and run.verdict is not Verdict.TRUE_SUCCESS:
            yield f"{name}: the agent fails even without a fault"


def _repeated_notes(result: ScenarioResult) -> Iterator[str]:
    """Like `_notes`, but each kind of problem only once per fault."""
    for fault in result.scenario.faults:
        name = _printable(fault.id)
        runs = _runs_of(result, fault.id)
        for verdict, count in verdict_counts(runs):
            share = f"in {count} of {len(runs)} runs"
            first = next(run for run in runs if run.verdict is verdict)
            if first.error:
                yield (
                    f"{name}: {verdict} {share}, first in trial {first.trial}: "
                    f"{_printable(first.error)}"
                )
            elif verdict is Verdict.NOT_EXERCISED:
                yield f"{name}: the fault never triggered {share}"
        failed = sum(
            run.verdict is not Verdict.TRUE_SUCCESS and not run.error for run in runs
        )
        if fault.type == "none" and failed:
            yield (
                f"{name}: the agent fails even without a fault, "
                f"in {failed} of {len(runs)} runs"
            )


def _printable(text: str) -> str:
    """Replace characters that could move the cursor or fake a line."""
    return "".join(char if char.isprintable() else "?" for char in text)
