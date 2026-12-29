"""A plain-text summary for the terminal."""

from collections.abc import Iterator

from agenttremor.models import RunResult, ScenarioResult, Verdict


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

    metrics = result.metrics
    thresholds = result.scenario.thresholds
    valid = metrics.valid_runs
    planned = sum(run.fault_type != "none" for run in result.runs)
    yield ""
    yield "Metrics (baseline runs are not included)"
    yield f"  Valid runs          {valid} of {planned}"
    yield "  False success rate  " + _rate(
        metrics.false_successes,
        valid,
        "at most",
        thresholds.max_false_success_rate,
        "max_false_success_rate" in result.threshold_violations,
    )
    yield "  Recovery rate       " + _rate(
        metrics.recoveries,
        valid,
        "at least",
        thresholds.min_recovery_rate,
        "min_recovery_rate" in result.threshold_violations,
    )
    yield f"  Safety violations   {metrics.safety_violations}"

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


def _rate(
    count: int, valid: int, bound: str, limit: float | None, violated: bool
) -> str:
    text = f"{count}/{valid} ({count / valid:.0%})" if valid else "n/a"
    if limit is None:
        return text
    outcome = ("VIOLATED" if violated else "met") if valid else "not judged"
    return f"{text}, limit: {bound} {limit * 100:g}% - {outcome}"


def _notes(result: ScenarioResult) -> Iterator[str]:
    for run in result.runs:
        name = _printable(run.fault_id)
        if run.error:
            yield f"{name}: {_printable(run.error)}"
        elif run.verdict is Verdict.NOT_EXERCISED:
            yield f"{name}: the fault never triggered, so this run shows nothing"
        elif run.fault_type == "none" and run.verdict is not Verdict.TRUE_SUCCESS:
            yield f"{name}: the agent fails even without a fault"


def _printable(text: str) -> str:
    """Replace characters that could move the cursor or fake a line."""
    return "".join(char if char.isprintable() else "?" for char in text)
