"""Tests for the Wilson interval."""

import pytest

from agenttremor.stats import wilson_interval


@pytest.mark.parametrize(
    ("count", "total", "low", "high"),
    [
        # Newcombe (1998), Two-sided confidence intervals for the single
        # proportion, Statistics in Medicine 17, 857-872, Table I, method 3.
        (81, 263, 0.2553, 0.3662),
        (15, 148, 0.0624, 0.1605),
        (0, 20, 0.0000, 0.1611),
        (1, 29, 0.0061, 0.1718),
    ],
)
def test_published_reference_values(
    count: int, total: int, low: float, high: float
) -> None:
    interval = wilson_interval(count, total)
    assert (round(interval[0], 4), round(interval[1], 4)) == (low, high)


@pytest.mark.parametrize("total", range(1, 200))
def test_edges_are_exact(total: int) -> None:
    none, every = wilson_interval(0, total), wilson_interval(total, total)
    assert none[0] == 0.0 and 0 < none[1] < 1
    assert every[1] == 1.0 and 0 < every[0] < 1


def test_interval_contains_the_rate_and_mirrors() -> None:
    for count in range(21):
        low, high = wilson_interval(count, 20)
        assert 0 <= low <= count / 20 <= high <= 1
        mirrored = wilson_interval(20 - count, 20)
        assert mirrored == pytest.approx((1 - high, 1 - low))


@pytest.mark.parametrize(("count", "total"), [(0, 0), (-1, 5), (6, 5)])
def test_impossible_counts_are_refused(count: int, total: int) -> None:
    with pytest.raises(ValueError):
        wilson_interval(count, total)
