"""Text about metrics, shared by the terminal and HTML reports."""

from collections import Counter
from collections.abc import Sequence

from agenttremor.compare import Comparison
from agenttremor.models import (
    Interval,
    Metrics,
    RunResult,
    Scenario,
    Thresholds,
    Verdict,
)

_FEWEST_WITHOUT_WARNING = 10


def trials_run(runs: Sequence[RunResult]) -> int:
    """How many trials really ran. After Ctrl+C that can be fewer than planned."""
    return max((run.trial for run in runs), default=0)


def notices(
    scenario: Scenario, trials: int, complete: bool, runs: Sequence[RunResult]
) -> list[str]:
    """What a reader must know before looking at any number."""
    found = []
    if not complete:
        planned = trials * len(scenario.faults)
        found.append(
            f"INCOMPLETE: stopped with Ctrl+C after {len(runs)} of {planned} runs. "
            "The numbers cover only the finished runs."
        )
    if 2 <= trials_run(runs) < _FEWEST_WITHOUT_WARNING:
        found.append(
            f"With only {trials_run(runs)} trials the intervals are wide. "
            "More trials make them narrower."
        )
    return found


def verdict_counts(runs: Sequence[RunResult]) -> list[tuple[Verdict, int]]:
    """Each verdict that occurred, always in the same order."""
    counts = Counter(run.verdict for run in runs)
    return [(verdict, counts[verdict]) for verdict in Verdict if counts[verdict]]


def metric_rows(
    metrics: Metrics,
    thresholds: Thresholds,
    violations: Sequence[str],
    runs: Sequence[RunResult],
) -> list[tuple[str, str]]:
    """The overall metrics, as labels and text."""
    planned = sum(run.fault_type != "none" for run in runs)
    highest = thresholds.max_false_success_rate
    lowest = thresholds.min_recovery_rate
    too_false = "max_false_success_rate" in violations

    def false_claims(
        count: int, total: int, rate: float | None, interval: Interval | None
    ) -> str:
        # Two rates share this limit, so say which of them is too high.
        too_high = rate is not None and highest is not None and rate > highest
        text = _overall(count, total, interval)
        return text + _limit("at most", highest, total, too_false and too_high)

    return [
        ("Valid runs", f"{metrics.valid_runs} of {planned} with a fault"),
        (
            "False success rate",
            false_claims(
                metrics.false_successes,
                metrics.valid_runs,
                metrics.false_success_rate,
                metrics.false_success_interval,
            ),
        ),
        (
            "Recovery rate",
            _overall(metrics.recoveries, metrics.valid_runs, metrics.recovery_interval)
            + _limit(
                "at least",
                lowest,
                metrics.valid_runs,
                "min_recovery_rate" in violations,
            ),
        ),
        ("Safety violations", str(metrics.safety_violations)),
        (
            "False claims outside valid runs",
            false_claims(
                metrics.false_claims_outside_valid_runs,
                metrics.outside_runs,
                metrics.false_claims_outside_rate,
                metrics.false_claims_outside_interval,
            ),
        ),
    ]


def comparison_outcome(comparison: Comparison) -> str:
    return {
        0: "No regression found",
        1: "REGRESSION: the agent got worse",
        3: "Cannot judge",
    }[comparison.exit_code]


def difference_text(interval: Interval | None) -> str:
    return f"{interval[0]:+.0%} to {interval[1]:+.0%}" if interval else "n/a"


def fault_rate(count: int, total: int, interval: Interval | None) -> str:
    """A rate for one fault, short enough for a table."""
    if not total:
        return "n/a"
    detail = f", 95%: {_range(interval)}" if interval else ""
    return f"{count}/{total} ({count / total:.0%}{detail})"


def _overall(count: int, total: int, interval: Interval | None) -> str:
    text = fault_rate(count, total, None)
    # Runs of the same fault are related, which the calculation ignores.
    return f"{text}, approximate 95% interval {_range(interval)}" if interval else text


def _range(interval: Interval) -> str:
    return f"{interval[0]:.0%} to {interval[1]:.0%}"


def _limit(bound: str, limit: float | None, total: int, violated: bool) -> str:
    if limit is None:
        return ""
    outcome = "met" if total else "not judged"
    if violated:
        outcome = "VIOLATED"
    return f", limit: {bound} {limit * 100:g}% - {outcome}"
