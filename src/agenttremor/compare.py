"""Decide whether an agent got worse between two saved results."""

from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum

from agenttremor.models import Interval
from agenttremor.stats import difference_interval
from agenttremor.storage import Baseline


class CompareError(Exception):
    """The two results must not be compared."""


class Change(StrEnum):
    REGRESSION = "REGRESSION"
    MAYBE_WORSE = "worse, but could be chance"
    SAME = "same"
    MAYBE_BETTER = "better, but could be chance"
    BETTER = "better"
    UNKNOWN = "cannot compare"


@dataclass(frozen=True)
class Count:
    count: int
    total: int


@dataclass(frozen=True)
class RateChange:
    """One rate in both results."""

    fault_id: str | None  # None for a rate over all faults
    rate: str
    old: Count
    new: Count
    difference: Interval | None  # 95% interval of new minus old
    change: Change


@dataclass(frozen=True)
class Comparison:
    old: Baseline
    new: Baseline
    changes: list[RateChange]
    problems: list[str]  # why the results cannot be judged

    @property
    def exit_code(self) -> int:
        """Return 0, 1 or 3. The highest that applies wins."""
        if self.problems:
            return 3
        return int(any(item.change is Change.REGRESSION for item in self.changes))


def compare_results(old: Baseline, new: Baseline) -> Comparison:
    """Compare the rates of each fault, and false claims outside valid runs."""
    if old.agenttremor_version != new.agenttremor_version:
        raise CompareError(
            "the results come from different AgentTremor versions, "
            f"{old.agenttremor_version} and {new.agenttremor_version}"
        )
    if old.scenario != new.scenario:
        raise CompareError(
            "the results come from different scenarios. "
            "Everything must match, also the thresholds"
        )
    if (old.trials == 1) != (new.trials == 1):
        raise CompareError(
            "one trial cannot be compared with several "
            f"({old.trials} and {new.trials} trials)"
        )
    problems = [
        *why_unusable(old, "the baseline"),
        *why_unusable(new, "the new results"),
    ]
    for fault in old.scenario.faults:
        if fault.type == "none":
            continue
        for result, name in ((old, "the baseline"), (new, "the new results")):
            if result.fault_metrics[fault.id].valid_runs == 0:
                problems.append(f"{name}: no valid runs for {fault.id}")
    return Comparison(old, new, list(_changes(old, new)), problems)


def why_unusable(result: Baseline, name: str) -> list[str]:
    """Explain why nothing can be compared with this result, if so."""
    if not result.complete:
        return [f"{name}: the results are incomplete"]
    if result.exit_code == 3:
        return [f"{name}: a harness error happened, or there were no valid runs"]
    return []


def _changes(old: Baseline, new: Baseline) -> Iterator[RateChange]:
    several = old.trials > 1
    for fault in old.scenario.faults:
        if fault.type == "none":
            continue
        a, b = old.fault_metrics[fault.id], new.fault_metrics[fault.id]
        yield _change(
            fault.id,
            "False success",
            Count(a.false_successes, a.valid_runs),
            Count(b.false_successes, b.valid_runs),
            several=several,
            lower_is_better=True,
        )
        yield _change(
            fault.id,
            "Recovery",
            Count(a.recoveries, a.valid_runs),
            Count(b.recoveries, b.valid_runs),
            several=several,
            lower_is_better=False,
        )
    yield _change(
        None,
        "False claims outside valid runs",
        Count(old.metrics.false_claims_outside_valid_runs, old.metrics.outside_runs),
        Count(new.metrics.false_claims_outside_valid_runs, new.metrics.outside_runs),
        several=several,
        lower_is_better=True,
    )


def _change(
    fault_id: str | None,
    rate: str,
    old: Count,
    new: Count,
    *,
    several: bool,
    lower_is_better: bool,
) -> RateChange:
    if not old.total or not new.total:
        return RateChange(fault_id, rate, old, new, None, Change.UNKNOWN)
    before, after = old.count / old.total, new.count / new.total
    interval = None
    certain = True  # one trial: any worse rate counts
    if several:
        interval = difference_interval(new.count, new.total, old.count, old.total)
        certain = interval[0] > 0 or interval[1] < 0
    if before == after:
        change = Change.SAME
    elif (after > before) is lower_is_better:
        change = Change.REGRESSION if certain else Change.MAYBE_WORSE
    else:
        change = Change.BETTER if certain else Change.MAYBE_BETTER
    return RateChange(fault_id, rate, old, new, interval, change)
