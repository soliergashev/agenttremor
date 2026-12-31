"""Tests for the Wilson interval."""

import pytest

from agenttremor.stats import difference_interval, wilson_interval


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


@pytest.mark.parametrize(
    ("counts", "low", "high"),
    [
        # Newcombe (1998), Interval estimation for the difference between
        # independent proportions, Statistics in Medicine 17, 873-890, Table II,
        # method 10.
        ((56, 70, 48, 80), 0.0524, 0.3339),
        ((9, 10, 3, 10), 0.1705, 0.8090),
        ((6, 7, 2, 7), 0.0582, 0.8062),
        ((5, 56, 0, 29), -0.0381, 0.1926),
        ((0, 10, 0, 20), -0.1611, 0.2775),
        ((0, 10, 0, 10), -0.2775, 0.2775),
        ((10, 10, 0, 20), 0.6791, 1.0),
        ((10, 10, 0, 10), 0.6075, 1.0),
    ],
)
def test_published_values_for_differences(
    counts: tuple[int, int, int, int], low: float, high: float
) -> None:
    interval = difference_interval(*counts)
    assert (round(interval[0], 4), round(interval[1], 4)) == (low, high)
    a, m, b, n = counts
    swapped = difference_interval(b, n, a, m)
    assert swapped == pytest.approx((-interval[1], -interval[0]))


def test_interval_has_the_same_digits_on_every_machine() -> None:
    # Calculating the 95% point can give different last digits on macOS and Linux.
    assert wilson_interval(0, 20) == (0.0, 0.16112515805281938)
