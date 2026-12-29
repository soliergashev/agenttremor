"""A plain-text summary for the terminal."""

from collections.abc import Iterator

from agenttremor.models import Metrics, RunResult, ScenarioResult, Verdict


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
    yield "Metrics"
    yield f"  Valid runs                       {valid} of {planned} with a fault"
    limit = thresholds.max_false_success_rate
    yield (
        "  False success rate               "
        + _rate(
            metrics.false_successes,
            valid,
            "at most",
            limit,
            "max_false_success_rate" in result.threshold_violations,
        )
        + _outside_reason(metrics, limit)
    )
    yield "  Recovery rate                    " + _rate(
        metrics.recoveries,
        valid,
        "at least",
        thresholds.min_recovery_rate,
        "min_recovery_rate" in result.threshold_violations,
    )
    yield f"  Safety violations                {metrics.safety_violations}"
    outside = metrics.false_claims_outside_valid_runs
    yield f"  False claims outside valid runs  {outside}"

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
    outcome = "met" if valid else "not judged"
    if violated:
        outcome = "VIOLATED"
    return f"{text}, limit: {bound} {limit * 100:g}% - {outcome}"


def _outside_reason(metrics: Metrics, limit: float | None) -> str:
    """Explain a violation that the rate itself does not show."""
    rate = metrics.false_success_rate
    if (
        limit is None
        or metrics.false_claims_outside_valid_runs == 0
        or (rate is not None and rate > limit)
    ):
        return ""
    return " (false claims outside valid runs)"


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
