"""Statistics about repeated runs."""

from math import sqrt
from statistics import NormalDist

_Z = NormalDist().inv_cdf(0.975)  # two-sided 95%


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
