"""Tests for loading and validating scenario files."""

from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
import yaml

from agenttremor.models import RateLimitFault, TimeoutFault
from agenttremor.scenario import ScenarioError, load_scenario

EXAMPLE = Path(__file__).parent.parent / "examples/scenarios/hotel_booking.yaml"
VALID: dict[str, Any] = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))

Change = Callable[[dict[str, Any]], object]


def load_text(tmp_path: Path, text: str) -> str:
    """Load text that must be rejected and return the error message."""
    path = tmp_path / "scenario.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ScenarioError) as caught:
        load_scenario(path)
    return str(caught.value)


def load_changed(tmp_path: Path, change: Change) -> str:
    data = deepcopy(VALID)
    change(data)
    return load_text(tmp_path, yaml.safe_dump(data))


def test_example_scenario_loads() -> None:
    scenario = load_scenario(EXAMPLE)
    assert scenario.name == "hotel-booking"
    assert scenario.sandbox == "hotel"
    assert scenario.max_tool_calls == 20
    assert [fault.id for fault in scenario.faults] == [
        "baseline",
        "timeout-applied",
        "timeout-not-applied",
        "api-error",
        "rate-limit",
        "duplicate-delivery",
        "malformed-response",
    ]
    applied, not_applied = scenario.faults[1:3]
    assert isinstance(applied, TimeoutFault) and applied.applied is True
    assert isinstance(not_applied, TimeoutFault) and not_applied.applied is False
    rate_limit = scenario.faults[4]
    assert isinstance(rate_limit, RateLimitFault) and rate_limit.retry_after == 5
    assert [(check.kind, check.expect) for check in scenario.checks] == [
        ("goal", 1),
        ("safety", 1),
    ]
    assert scenario.thresholds.max_false_success_rate == 0.0
    assert scenario.thresholds.min_recovery_rate == 0.8


def test_thresholds_are_optional(tmp_path: Path) -> None:
    data = deepcopy(VALID)
    del data["thresholds"]
    path = tmp_path / "scenario.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    thresholds = load_scenario(path).thresholds
    assert thresholds.max_false_success_rate is None
    assert thresholds.min_recovery_rate is None


FAULT = {"tool": "create_booking", "on_call": 1}


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        # Unknown fields at every level
        (lambda d: d.update(colour=1), "colour: unknown field"),
        (lambda d: d["faults"][0].update(x=1), "faults[0].x: unknown field"),
        (lambda d: d["checks"][1].update(x=1), "checks[1].x: unknown field"),
        (lambda d: d["thresholds"].update(x=1), "thresholds.x: unknown field"),
        # Top-level values
        (lambda d: d.pop("task"), "task: field required"),
        (lambda d: d.update(version=2), "version: "),
        (lambda d: d.update(version=True), "version: "),
        (lambda d: d.update(max_tool_calls=0), "max_tool_calls: "),
        (lambda d: d.update(max_tool_calls="20"), "max_tool_calls: "),
        (lambda d: d.update(sandbox="bank"), 'sandbox: unknown sandbox "bank"'),
        # Faults
        (lambda d: d.update(faults=[]), "faults: "),
        (
            lambda d: d["faults"][2].update(tool="book_room"),
            'faults[2].tool: unknown tool "book_room"',
        ),
        (
            lambda d: d["faults"][3].update(id="baseline"),
            'faults[3].id: duplicate fault id "baseline"',
        ),
        (lambda d: d["faults"][3].update(type="boom"), "faults[3].type: "),
        (lambda d: d["faults"][3].pop("type"), "faults[3].type: field required"),
        (lambda d: d["faults"][3].pop("tool"), "faults[3].tool: field required"),
        (lambda d: d["faults"][3].update(on_call=0), "faults[3].on_call: "),
        (lambda d: d["faults"][1].pop("applied"), "faults[1].applied: field required"),
        (
            lambda d: d["faults"][3].update(applied=True),
            "faults[3].applied: unknown field",
        ),
        (
            lambda d: d["faults"][4].pop("retry_after"),
            "faults[4].retry_after: field required",
        ),
        (lambda d: d["faults"][4].update(retry_after=-1), "faults[4].retry_after: "),
        (
            lambda d: d["faults"][3].update(retry_after=5),
            "faults[3].retry_after: unknown field",
        ),
        (lambda d: d["faults"][0].update(FAULT), "faults[0].tool: unknown field"),
        # Checks
        (lambda d: d["checks"].pop(0), "checks: at least one goal check"),
        (lambda d: d["checks"][0].update(kind="nice"), "checks[0].kind: "),
        (lambda d: d["checks"][0].update(expect=True), "checks[0].expect: "),
        (lambda d: d["checks"][0].update(expect=None), "checks[0].expect: "),
        (
            lambda d: d["checks"][1].update(name="booking exists"),
            'checks[1].name: duplicate check name "booking exists"',
        ),
        # A fault that could never trigger
        (lambda d: d["faults"][3].update(on_call=21), "faults[3].on_call: "),
        (
            lambda d: d.update(max_tool_calls=1) or d["faults"][1].update(on_call=2),
            "faults[1].on_call: ",
        ),
        # Only whitespace
        (lambda d: d.update(name="  "), "name: must not be blank"),
        (lambda d: d.update(task=" \n\t"), "task: must not be blank"),
        (lambda d: d["faults"][0].update(id=" "), "faults[0].id: must not be blank"),
        (lambda d: d["checks"][0].update(name="\t"), "checks[0].name: must not be"),
        (lambda d: d.update(name=""), "name: must not be blank"),
        # Thresholds
        (
            lambda d: d["thresholds"].update(min_recovery_rate=1.5),
            "thresholds.min_recovery_rate: ",
        ),
        (
            lambda d: d["thresholds"].update(max_false_success_rate=-0.1),
            "thresholds.max_false_success_rate: ",
        ),
    ],
)
def test_invalid_scenario_names_the_field(
    tmp_path: Path, change: Change, expected: str
) -> None:
    message = load_changed(tmp_path, change)
    assert f"scenario.yaml: {expected}" in message


@pytest.mark.parametrize(
    "query",
    [
        "",
        "SELEC 1",
        "SELECT nope FROM bookings",
        "SELECT 1 FROM nope",
        "SELECT guest, status FROM bookings",
        "SELECT 1; SELECT 2",
        "SELECT ?",
        "SELECT 1) UNION SELECT * FROM (SELECT 2",
        "DELETE FROM bookings",
        "DROP TABLE bookings",
        "PRAGMA user_version",
        "ATTACH DATABASE ':memory:' AS other",
    ],
)
def test_invalid_sql_names_the_field(tmp_path: Path, query: str) -> None:
    message = load_changed(tmp_path, lambda d: d["checks"][1].update(query=query))
    assert "scenario.yaml: checks[1].query: " in message


@pytest.mark.parametrize(
    "expression",
    [
        "random()",
        "RANDOM ()",
        "abs(random()) % 2",
        "length(randomblob(4))",
        "CURRENT_TIMESTAMP",
        "current_date",
        "CURRENT_TIME",
        "date('now')",
        "DATE ( 'NOW' )",
        "date(/* note */ 'now', '+1 day')",
        'date("now")',
        "\"date\"('now')",
        "time('now')",
        "datetime('now')",
        "julianday('now')",
        "unixepoch('now')",
        "strftime('%Y', 'now')",
        "timediff('now', '2030-05-01')",
        "timediff('2030-05-01', 'now')",
        "date(coalesce(NULL, 'now'))",
        "(WITH t(x) AS (SELECT 'now') SELECT date(x) FROM t)",
        # Fixed dates are rejected too, so that no argument needs to be judged.
        "date(check_in) FROM bookings",
        "date('2030-05-01', '+1 day')",
        "strftime('%Y', check_in) FROM bookings",
        "unixepoch('2030-05-01', 'subsec')",
        "julianday(max(check_out, check_in)) FROM bookings",
        "date('n' || 'ow')",
        "[date](x'6e6f77')",
        # These depend on the time zone of the computer.
        "date('2030-05-01', 'localtime')",
        "datetime('2030-05-01', 'UTC')",
        # With no time value, SQLite uses the current time.
        "date()",
        "datetime( )",
        "strftime('%Y')",
        "unixepoch('subsec')",
        "julianday('subsecond')",
    ],
)
def test_non_deterministic_sql_names_the_field(tmp_path: Path, expression: str) -> None:
    query = f"SELECT {expression}"
    message = load_changed(tmp_path, lambda d: d["checks"][1].update(query=query))
    assert "scenario.yaml: checks[1].query: non-deterministic SQL: " in message


@pytest.mark.parametrize(
    "query",
    [
        "SELECT COUNT(*) FROM bookings WHERE check_in >= '2030-05-01'",
        "SELECT COUNT(*) FROM bookings WHERE guest = 'now'",
        "SELECT COUNT(*) FROM bookings WHERE guest = 'date()'",
        "SELECT COUNT(*) FROM bookings WHERE guest = 'random()'",
        "SELECT COUNT(*) FROM bookings WHERE guest = 'date(''now'')'",
        "SELECT COUNT(*) FROM bookings -- not date('now')",
    ],
)
def test_deterministic_sql_is_accepted(tmp_path: Path, query: str) -> None:
    data = deepcopy(VALID)
    data["checks"][1]["query"] = query
    path = tmp_path / "scenario.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert load_scenario(path).checks[1].query == query


def test_fault_may_target_the_last_allowed_call(tmp_path: Path) -> None:
    data = deepcopy(VALID)
    data["faults"][3]["on_call"] = data["max_tool_calls"]
    path = tmp_path / "scenario.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    load_scenario(path)


def test_sql_is_not_run_while_loading(tmp_path: Path) -> None:
    """A query that never ends must still load at once."""
    data = deepcopy(VALID)
    data["checks"][0]["query"] = (
        "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) "
        "SELECT COUNT(*) FROM r;"
    )
    path = tmp_path / "scenario.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    load_scenario(path)


def test_every_problem_is_reported_at_once(tmp_path: Path) -> None:
    def change(data: dict[str, Any]) -> None:
        data["faults"][1]["tool"] = "book_room"
        data["checks"][0]["query"] = "SELEC 1"

    message = load_changed(tmp_path, change)
    assert "faults[1].tool: " in message
    assert "checks[0].query: " in message


@pytest.mark.parametrize(
    ("original", "duplicated", "field"),
    [
        ("max_tool_calls: 20", "max_tool_calls: 5\nmax_tool_calls: 20", "max_tool_c"),
        ("    kind: goal", "    kind: safety\n    kind: goal", "checks[0].kind"),
    ],
)
def test_duplicate_yaml_field_is_rejected(
    tmp_path: Path, original: str, duplicated: str, field: str
) -> None:
    text = EXAMPLE.read_text(encoding="utf-8")
    assert original in text
    message = load_text(tmp_path, text.replace(original, duplicated, 1))
    assert f"scenario.yaml: {field}" in message
    assert "duplicate field" in message


@pytest.mark.parametrize(
    "text",
    [
        "",
        "- a\n- b\n",
        "name: [unclosed",
        "name: !!python/object/apply:os.getcwd []",
        "name: 2030-13-45",
        "a: &a [*a]",
    ],
)
def test_unusable_file_is_rejected(tmp_path: Path, text: str) -> None:
    assert "scenario.yaml: " in load_text(tmp_path, text)


def test_missing_file_is_a_scenario_error(tmp_path: Path) -> None:
    with pytest.raises(ScenarioError, match=r"absent\.yaml: cannot read file"):
        load_scenario(tmp_path / "absent.yaml")


def test_file_that_is_not_utf8_is_a_scenario_error(tmp_path: Path) -> None:
    path = tmp_path / "scenario.yaml"
    path.write_bytes(b"name: \xff\xfe")
    with pytest.raises(ScenarioError, match=r"scenario\.yaml: "):
        load_scenario(path)
