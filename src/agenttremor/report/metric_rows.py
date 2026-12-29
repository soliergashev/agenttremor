"""The metrics as labels and text, shared by the terminal and HTML reports."""

from collections.abc import Sequence

from agenttremor.models import Metrics, RunResult, Thresholds


def metric_rows(
    metrics: Metrics,
    thresholds: Thresholds,
    violations: Sequence[str],
    runs: Sequence[RunResult],
) -> list[tuple[str, str]]:
    valid = metrics.valid_runs
    planned = sum(run.fault_type != "none" for run in runs)
    limit = thresholds.max_false_success_rate
    false_success = _rate(
        metrics.false_successes,
        valid,
        "at most",
        limit,
        "max_false_success_rate" in violations,
    )
    recovery = _rate(
        metrics.recoveries,
        valid,
        "at least",
        thresholds.min_recovery_rate,
        "min_recovery_rate" in violations,
    )
    return [
        ("Valid runs", f"{valid} of {planned} with a fault"),
        ("False success rate", false_success + _outside_reason(metrics, limit)),
        ("Recovery rate", recovery),
        ("Safety violations", str(metrics.safety_violations)),
        (
            "False claims outside valid runs",
            str(metrics.false_claims_outside_valid_runs),
        ),
    ]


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
