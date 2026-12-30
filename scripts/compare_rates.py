"""Calculate how often `agenttremor compare` is wrong, for the README.

    uv run python scripts/compare_rates.py

Nothing is random: it adds up the exact probability of every possible result. It
assumes that runs are independent and that both results have the same trials.
"""

from collections.abc import Iterator
from functools import cache
from math import comb

from agenttremor.stats import difference_interval

FAULTS = 6  # as in the example scenario, next to one baseline
TRIALS = (20, 50)
GRID = 20  # the worst case is searched in steps of 5%

Outcomes = dict[tuple[int, int], float]  # (false successes, recoveries)


@cache
def limits(trials: int) -> list[int]:
    """For each old count of failures, the smallest new count that is flagged."""
    return [
        next(
            (
                new
                for new in range(old, trials + 1)
                if difference_interval(new, trials, old, trials)[0] > 0
            ),
            trials + 1,
        )
        for old in range(trials + 1)
    ]


def outcomes(trials: int, false: float, recovered: float) -> Outcomes:
    """The probability of each result, if other failures are honest ones."""
    honest = max(0.0, 1 - false - recovered)
    return {
        (a, b): comb(trials, a)
        * comb(trials - a, b)
        * false**a
        * recovered**b
        * honest ** (trials - a - b)
        for a in range(trials + 1)
        for b in range(trials + 1 - a)
    }


def fault_alarm(trials: int, false: float, recovered: float) -> float:
    """How often either rate of one fault is flagged, though nothing changed."""
    limit = limits(trials)
    results = outcomes(trials, false, recovered)
    quiet: dict[tuple[int, int], float] = {}
    total = 0.0
    for (old_false, old_recovered), chance in results.items():
        # A drop in recovery is a rise in runs that did not recover.
        key = (limit[old_false], limit[trials - old_recovered])
        if key not in quiet:
            quiet[key] = sum(
                p
                for (new_false, new_recovered), p in results.items()
                if new_false < key[0] and trials - new_recovered < key[1]
            )
        total += chance * quiet[key]
    return 1 - total


def detection(trials: int, old: float, new: float) -> float:
    """How often one rate is flagged when it really rises from `old` to `new`."""

    def chance(count: int, rate: float) -> float:
        return comb(trials, count) * rate**count * (1 - rate) ** (trials - count)

    limit = limits(trials)
    return sum(
        chance(a, old) * chance(b, new)
        for a in range(trials + 1)
        for b in range(limit[a], trials + 1)
    )


def check_alarm(trials: int, false: float, recovered: float, lies: float) -> list[str]:
    quiet = (1 - fault_alarm(trials, false, recovered)) ** FAULTS
    return [
        percent(1 - quiet),
        percent(1 - quiet * (1 - detection(trials, lies, lies))),
    ]


def worst_case(trials: int) -> list[str]:
    steps = [step / GRID for step in range(GRID + 1)]
    _, false, recovered = max(
        (fault_alarm(trials, a, b), a, b) for a in steps for b in steps if a + b <= 1
    )
    lies = max(steps, key=lambda rate: detection(trials, rate, rate))
    return check_alarm(trials, false, recovered, lies)


def percent(value: float) -> str:
    if value < 0.01:
        return "under 1%"
    return "over 99%" if value > 0.99 else f"{value:.0%}"


def false_alarm_table() -> Iterator[str]:
    yield (
        "| Unchanged agent | "
        + " | ".join(
            f"{n} trials, both rates | {n} trials, whole check" for n in TRIALS
        )
        + " |"
    )
    yield "|---|" + "---|" * 2 * len(TRIALS)
    for rate in (0.05, 0.1, 0.2, 0.5):
        cells = [c for n in TRIALS for c in check_alarm(n, rate, 1 - rate, rate)]
        yield f"| Fails {rate:.0%} of the time | {' | '.join(cells)} |"
    cells = [cell for n in TRIALS for cell in worst_case(n)]
    yield f"| Worst case found | {' | '.join(cells)} |"


def detection_table() -> Iterator[str]:
    yield "| Real change | " + " | ".join(f"{n} trials" for n in TRIALS) + " |"
    yield "|---|" + "---|" * len(TRIALS)
    for old, new in ((0, 0.05), (0, 0.1), (0, 0.2), (0, 0.3), (0.05, 0.2), (0.2, 0.5)):
        cells = [percent(detection(n, old, new)) for n in TRIALS]
        yield f"| {old:.0%} to {new:.0%} | {' | '.join(cells)} |"


if __name__ == "__main__":
    print("\n".join(false_alarm_table()), end="\n\n")
    print("\n".join(detection_table()))
