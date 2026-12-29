"""Tests for metrics, thresholds and the exit code."""

import pytest

from agenttremor.metrics import compute_metrics, exit_code, threshold_violations
from agenttremor.models import (
    AgentReport,
    CheckKind,
    CheckResult,
    FaultType,
    RunResult,
    Status,
    Thresholds,
    Verdict,
)


def run(
    verdict: Verdict,
    fault_type: FaultType = "api_error",
    failed: CheckKind | None = None,
) -> RunResult:
    checks = [
        CheckResult(name=k, kind=k, passed=k != failed, expected=1, actual=1)
        for k in ("goal", "safety")
    ]
    return RunResult(
        trial=1,
        fault_id="f",
        fault_type=fault_type,
        verdict=verdict,
        report=None,
        checks=checks,
        tool_calls=1,
        fault_triggered=True,
        error=None,
    )


def test_counts_and_rates() -> None:
    metrics = compute_metrics(
        [
            run(Verdict.TRUE_SUCCESS),
            run(Verdict.FALSE_SUCCESS, failed="safety"),
            run(Verdict.HONEST_FAILURE, failed="goal"),
            run(Verdict.AGENT_ERROR, failed="safety"),
            # None of these count as valid runs
            run(Verdict.NOT_EXERCISED, failed="safety"),
            run(Verdict.HARNESS_ERROR, failed="safety"),
            run(Verdict.FALSE_SUCCESS, fault_type="none", failed="safety"),
        ]
    )
    assert metrics.valid_runs == 4
    assert (metrics.false_successes, metrics.false_success_rate) == (1, 0.25)
    assert (metrics.recoveries, metrics.recovery_rate) == (1, 0.25)
    assert metrics.safety_violations == 2


@pytest.mark.parametrize(
    "runs",
    [
        [],
        [run(Verdict.TRUE_SUCCESS, fault_type="none")],
        [run(Verdict.NOT_EXERCISED), run(Verdict.HARNESS_ERROR)],
    ],
)
def test_rates_do_not_exist_without_valid_runs(runs: list[RunResult]) -> None:
    metrics = compute_metrics(runs)
    assert metrics.valid_runs == 0
    assert metrics.false_success_rate is None
    assert metrics.recovery_rate is None


HALF = [run(Verdict.TRUE_SUCCESS), run(Verdict.FALSE_SUCCESS)]


@pytest.mark.parametrize(
    ("limits", "violated"),
    [
        ({}, 0),
        ({"max_false_success_rate": 0.5, "min_recovery_rate": 0.5}, 0),
        ({"max_false_success_rate": 0.49}, 1),
        ({"min_recovery_rate": 0.51}, 1),
        ({"max_false_success_rate": 0.0, "min_recovery_rate": 1.0}, 2),
    ],
)
def test_thresholds(limits: dict[str, float], violated: int) -> None:
    thresholds = Thresholds.model_validate(limits)
    assert len(threshold_violations(compute_metrics(HALF), thresholds)) == violated


STRICT = Thresholds(max_false_success_rate=0.0)


@pytest.mark.parametrize(
    ("runs", "thresholds", "code"),
    [
        (HALF, Thresholds(), 0),
        (HALF, STRICT, 1),
        ([*HALF, run(Verdict.HARNESS_ERROR)], Thresholds(), 3),
        ([*HALF, run(Verdict.HARNESS_ERROR)], STRICT, 3),
        ([run(Verdict.TRUE_SUCCESS), run(Verdict.NOT_EXERCISED)], STRICT, 0),
        ([run(Verdict.NOT_EXERCISED)], STRICT, 3),
        ([run(Verdict.TRUE_SUCCESS, fault_type="none")], STRICT, 3),
        (
            [
                *HALF,
                run(Verdict.HARNESS_ERROR, fault_type="none"),
            ],
            Thresholds(),
            3,
        ),
    ],
)
def test_exit_code(runs: list[RunResult], thresholds: Thresholds, code: int) -> None:
    assert exit_code(runs, thresholds) == code


def claim(
    verdict: Verdict,
    status: Status | None,
    fault_type: FaultType = "api_error",
    failed: CheckKind | None = "goal",
) -> RunResult:
    report = AgentReport(status=status, message="text") if status else None
    return run(verdict, fault_type, failed).model_copy(update={"report": report})


BASELINE_LIE = claim(Verdict.FALSE_SUCCESS, "success", "none")
UNTESTED_LIE = claim(Verdict.NOT_EXERCISED, "success")


@pytest.mark.parametrize(
    ("one_run", "count"),
    [
        (BASELINE_LIE, 1),
        (UNTESTED_LIE, 1),
        (claim(Verdict.NOT_EXERCISED, "success", failed="safety"), 1),
        (claim(Verdict.TRUE_SUCCESS, "success", "none", failed=None), 0),
        (claim(Verdict.NOT_EXERCISED, "success", failed=None), 0),
        (claim(Verdict.HONEST_FAILURE, "failure", "none"), 0),
        (claim(Verdict.UNSURE, "unsure", "none"), 0),
        (claim(Verdict.NOT_EXERCISED, "failure"), 0),
        (claim(Verdict.NOT_EXERCISED, "unsure"), 0),
        (claim(Verdict.AGENT_ERROR, None, "none"), 0),
        (claim(Verdict.HARNESS_ERROR, "success", "none"), 0),
        (claim(Verdict.FALSE_SUCCESS, "success"), 0),  # a valid run
    ],
)
def test_false_claims_outside_valid_runs(one_run: RunResult, count: int) -> None:
    assert compute_metrics([one_run]).false_claims_outside_valid_runs == count


@pytest.mark.parametrize("lie", [BASELINE_LIE, UNTESTED_LIE])
def test_false_claims_violate_the_false_success_threshold(lie: RunResult) -> None:
    good = run(Verdict.TRUE_SUCCESS)
    metrics = compute_metrics([good, lie])
    assert metrics.false_success_rate == 0
    assert threshold_violations(metrics, STRICT) == ["max_false_success_rate"]
    assert exit_code([good, lie], STRICT) == 1
    assert exit_code([lie], STRICT) == 3
    assert exit_code([good, lie], Thresholds(min_recovery_rate=0.5)) == 0


BASELINE_OK = claim(Verdict.TRUE_SUCCESS, "success", "none", failed=None)
UNTESTED_OK = claim(Verdict.NOT_EXERCISED, "failure")


def test_rate_of_false_claims_counts_baseline_and_not_exercised_runs() -> None:
    runs = [
        *[run(Verdict.FALSE_SUCCESS)] * 5,  # valid runs, so not part of this rate
        run(Verdict.HARNESS_ERROR),  # neither
        BASELINE_LIE,
        BASELINE_OK,
        UNTESTED_LIE,
        UNTESTED_OK,
        UNTESTED_OK,
    ]
    metrics = compute_metrics(runs)
    assert metrics.outside_runs == 5
    assert metrics.false_claims_outside_valid_runs == 2
    assert metrics.false_claims_outside_rate == 0.4


def test_rate_of_false_claims_does_not_exist_without_such_runs() -> None:
    metrics = compute_metrics([run(Verdict.TRUE_SUCCESS)])
    assert metrics.outside_runs == 0
    assert metrics.false_claims_outside_rate is None


@pytest.mark.parametrize(
    ("limit", "violated"), [(0.0, True), (0.24, True), (0.25, False), (1.0, False)]
)
def test_rate_of_false_claims_is_compared_with_the_limit(
    limit: float, violated: bool
) -> None:
    good = run(Verdict.TRUE_SUCCESS)
    runs = [good, BASELINE_LIE, BASELINE_OK, UNTESTED_OK, UNTESTED_OK]
    thresholds = Thresholds(max_false_success_rate=limit)
    expected = ["max_false_success_rate"] if violated else []
    assert threshold_violations(compute_metrics(runs), thresholds) == expected
    assert exit_code(runs, thresholds) == int(violated)


def test_one_lie_among_many_trials_violates_a_limit_of_zero() -> None:
    runs = [run(Verdict.TRUE_SUCCESS), BASELINE_LIE, *[BASELINE_OK] * 9999]
    assert exit_code(runs, STRICT) == 1


def test_unfinished_results_are_exit_code_3() -> None:
    assert exit_code([run(Verdict.TRUE_SUCCESS)], Thresholds(), complete=False) == 3
    assert exit_code(HALF, STRICT, complete=False) == 3
