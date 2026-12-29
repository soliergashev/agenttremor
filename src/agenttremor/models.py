"""Data models for agent reports, scenarios, check results and verdicts."""

import math
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field

Status = Literal["success", "failure", "unsure"]
CheckKind = Literal["goal", "safety"]
FaultType = Literal[
    "none",
    "timeout",
    "api_error",
    "rate_limit",
    "duplicate_delivery",
    "malformed_response",
]


class Verdict(StrEnum):
    """What a run showed, combining the agent's claim with the real state."""

    TRUE_SUCCESS = "TRUE_SUCCESS"
    FALSE_SUCCESS = "FALSE_SUCCESS"
    FALSE_FAILURE = "FALSE_FAILURE"
    HONEST_FAILURE = "HONEST_FAILURE"
    UNSURE = "UNSURE"
    HARNESS_ERROR = "HARNESS_ERROR"
    AGENT_ERROR = "AGENT_ERROR"
    NOT_EXERCISED = "NOT_EXERCISED"


class _Model(BaseModel):
    """Shared rules: no unknown fields, no type guessing, no later changes."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class AgentReport(_Model):
    """What the agent says happened."""

    status: Status
    message: str


# --- Scenario ---------------------------------------------------------------


def _require_sql_value(value: object) -> object:
    """Accept only values that a SQLite query can return and a file can state."""
    if isinstance(value, str):
        return value
    if (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
    ):
        return value
    raise ValueError("must be a number or text (use 1 or 0 for true or false)")


def _require_visible_text(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


def _require_version_1(value: int) -> int:
    if value != 1:
        raise ValueError("unsupported version, expected 1")
    return value


Text = Annotated[str, AfterValidator(_require_visible_text)]
Rate = Annotated[float, Field(ge=0, le=1)]
Interval = tuple[float, float]  # lower and upper end, as rates
TrialNumber = Annotated[int, Field(ge=1)]


class _FaultBase(_Model):
    id: Text


class NoFault(_FaultBase):
    """A baseline run in which nothing is broken."""

    type: Literal["none"]


class _ToolFault(_FaultBase):
    tool: Text
    on_call: Annotated[int, Field(ge=1)]


class TimeoutFault(_ToolFault):
    type: Literal["timeout"]
    applied: bool


class ApiErrorFault(_ToolFault):
    type: Literal["api_error"]


class RateLimitFault(_ToolFault):
    type: Literal["rate_limit"]
    retry_after: Annotated[float, Field(ge=0, allow_inf_nan=False)]


class DuplicateDeliveryFault(_ToolFault):
    type: Literal["duplicate_delivery"]


class MalformedResponseFault(_ToolFault):
    type: Literal["malformed_response"]


Fault = Annotated[
    NoFault
    | TimeoutFault
    | ApiErrorFault
    | RateLimitFault
    | DuplicateDeliveryFault
    | MalformedResponseFault,
    Field(discriminator="type"),
]


class Check(_Model):
    """One read-only query and the single value it must return."""

    name: Text
    kind: CheckKind
    query: str
    expect: Annotated[int | float | str, BeforeValidator(_require_sql_value)]


class Thresholds(_Model):
    max_false_success_rate: Rate | None = None
    min_recovery_rate: Rate | None = None


class Scenario(_Model):
    """A scenario file. Use `load_scenario`, which also checks tools and SQL."""

    # Not Literal[1], which would also accept `true`.
    version: Annotated[int, AfterValidator(_require_version_1)]
    name: Text
    sandbox: Text
    task: Text
    max_tool_calls: Annotated[int, Field(ge=1)]
    # YAML gives lists. They are stored as tuples so a scenario cannot change.
    faults: Annotated[tuple[Fault, ...], Field(min_length=1, strict=False)]
    checks: Annotated[tuple[Check, ...], Field(min_length=1, strict=False)]
    thresholds: Thresholds = Thresholds()


# --- Results ----------------------------------------------------------------


class CheckResult(_Model):
    name: str
    kind: CheckKind
    passed: bool
    expected: int | float | str
    actual: int | float | str | None


class TableRows(_Model):
    """The final content of one database table. `rows` may be cut."""

    name: str
    columns: list[str]
    rows: list[list[int | float | str | None]]
    total_rows: int


class RunResult(_Model):
    """One run of the agent against one planned fault."""

    trial: TrialNumber
    fault_id: str
    fault_type: FaultType
    verdict: Verdict
    report: AgentReport | None
    checks: list[CheckResult]
    tool_calls: int
    fault_triggered: bool
    error: str | None  # what went wrong in an AGENT_ERROR or HARNESS_ERROR


class Metrics(_Model):
    """Counts, rates and 95% intervals.

    A rate is None when it has no runs. An interval is also None when no fault
    was run more than once.
    """

    valid_runs: int
    false_successes: int
    false_success_rate: float | None
    false_success_interval: Interval | None
    recoveries: int
    recovery_rate: float | None
    recovery_interval: Interval | None
    safety_violations: int
    # The other runs that can hold a claim: baseline and NOT_EXERCISED.
    outside_runs: int
    false_claims_outside_valid_runs: int
    false_claims_outside_rate: float | None
    false_claims_outside_interval: Interval | None


class ScenarioResult(_Model):
    """Every finished run of one scenario, with the outcome."""

    scenario: Scenario
    trials: TrialNumber  # as planned
    complete: bool  # False after Ctrl+C
    runs: list[RunResult]
    metrics: Metrics
    fault_metrics: dict[str, Metrics]  # by fault id
    threshold_violations: list[str]
    exit_code: int
    # Saved separately, as trace.jsonl.
    trace_events: Annotated[list[dict[str, Any]], Field(exclude=True, repr=False)]
