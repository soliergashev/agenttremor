"""Statistics about repeated runs."""

from math import hypot, sqrt

# Two-sided 95%. Written out, because calculating it can differ in the last digit
# between machines.
_Z = 1.959963984540054


def wilson_interval(count: int, total: int) -> tuple[float, float]:
    """Return the 95% Wilson score interval for `count` out of `total`.

    It has no continuity correction (method 3 in Newcombe, 1998).
    """
    if not 0 <= count <= total or total == 0:
        raise ValueError(f"cannot build an interval for {count} out of {total}")
    rate = count / total
    square = _Z**2 / total
    center = rate + square / 2
    margin = _Z * sqrt(rate * (1 - rate) / total + square / total / 4)
    # The edges are exact in theory, but rounding can miss them slightly.
    low = 0.0 if count == 0 else (center - margin) / (1 + square)
    high = 1.0 if count == total else (center + margin) / (1 + square)
    return low, high


def difference_interval(
    count: int, total: int, other_count: int, other_total: int
) -> tuple[float, float]:
    """Return the 95% interval of `count / total - other_count / other_total`.

    It combines two Wilson intervals (method 10 in Newcombe, 1998).
    """
    rate, other = count / total, other_count / other_total
    low, high = wilson_interval(count, total)
    other_low, other_high = wilson_interval(other_count, other_total)
    difference = rate - other
    return (
        difference - hypot(rate - low, other_high - other),
        difference + hypot(high - rate, other - other_low),
    )
