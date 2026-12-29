"""A plain-text summary for the terminal."""

from collections.abc import Iterator

from agenttremor.models import RunResult, ScenarioResult, Verdict
from agenttremor.report.metric_rows import metric_rows


def format_summary(result: ScenarioResult) -> str:
    """Describe every run, then the metrics and anything that needs attention."""
    return "\n".join(_lines(result))


def _lines(result: ScenarioResult) -> Iterator[str]:
    yield f"Scenario: {_printable(result.scenario.name)}"
    yield ""
    header = ("Fault", "Verdict", "Agent said", "Failed checks")
    rows = [header, *(_row(run) for run in result.runs)]
    widths = [max(len(row[column]) for row in rows) for column in range(len(header))]
    for row in rows:
        cells = (cell.ljust(width) for cell, width in zip(row, widths, strict=True))
        yield "  ".join(cells).rstrip()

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

    notes = list(_notes(result))
    if notes:
        yield ""
        yield "Attention"
        yield from (f"  {note}" for note in notes)


def _row(run: RunResult) -> tuple[str, str, str, str]:
    failed = ", ".join(check.name for check in run.checks if not check.passed)
    return (
        _printable(run.fault_id),
        run.verdict.value,
        run.report.status if run.report else "-",
        _printable(failed) or "-",
    )


def _notes(result: ScenarioResult) -> Iterator[str]:
    for run in result.runs:
        name = _printable(run.fault_id)
        if run.error:
            yield f"{name}: {_printable(run.error)}"
        elif run.verdict is Verdict.NOT_EXERCISED:
            yield f"{name}: the fault never triggered, so this shows no resilience"
        elif run.fault_type == "none" and run.verdict is not Verdict.TRUE_SUCCESS:
            yield f"{name}: the agent fails even without a fault"


def _printable(text: str) -> str:
    """Replace characters that could move the cursor or fake a line."""
    return "".join(char if char.isprintable() else "?" for char in text)
