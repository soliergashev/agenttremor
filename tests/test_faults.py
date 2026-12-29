"""Tests for the fault layer: what the agent sees and what really happened."""

import json
import traceback
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter

from agenttremor import (
    Toolbox,
    ToolError,
    ToolRateLimited,
    ToolServerError,
    ToolTimeout,
)
from agenttremor.checks import run_checks
from agenttremor.errors import RunAborted
from agenttremor.faults import FaultLayer
from agenttremor.models import Check, Fault
from agenttremor.sandbox import SANDBOXES, Sandbox
from agenttremor.trace import Trace, write_events

STAY = {
    "guest": "Ada",
    "hotel_id": "H1",
    "check_in": "2030-05-01",
    "check_out": "2030-05-03",
}
BOOKING = {"booking_id": 1, **STAY, "status": "confirmed"}
ALL_FAULTS = [
    {"type": "timeout", "applied": True},
    {"type": "timeout", "applied": False},
    {"type": "api_error"},
    {"type": "rate_limit", "retry_after": 5},
    {"type": "duplicate_delivery"},
    {"type": "malformed_response"},
]


def make_fault(**fields: object) -> Fault:
    if fields["type"] != "none":
        fields = {"tool": "create_booking", "on_call": 1, **fields}
    fault: Fault = TypeAdapter(Fault).validate_python({"id": "f", **fields})
    return fault


@pytest.fixture
def sandbox(tmp_path: Path) -> Iterator[Sandbox]:
    with Sandbox(SANDBOXES["hotel"], tmp_path / "hotel.db") as hotel:
        yield hotel


def make_layer(sandbox: Sandbox, limit: int = 20, **fault: object) -> FaultLayer:
    return FaultLayer(sandbox, make_fault(**fault), limit, Trace(1, "f"))


def count_bookings(sandbox: Sandbox) -> object:
    query = "SELECT COUNT(*) FROM bookings"
    check = Check(name="count", kind="goal", query=query, expect=0)
    results, _ = run_checks(sandbox.path, [check])
    return results[0].actual


def tool_calls(layer: FaultLayer) -> list[dict[str, Any]]:
    return [event for event in layer.trace.events if event["event"] == "tool_call"]


@pytest.mark.parametrize(
    ("fault", "error", "bookings"),
    [
        ({"type": "timeout", "applied": True}, ToolTimeout, 1),
        ({"type": "timeout", "applied": False}, ToolTimeout, 0),
        ({"type": "api_error"}, ToolServerError, 0),
        ({"type": "rate_limit", "retry_after": 5}, ToolRateLimited, 0),
    ],
)
def test_faults_that_raise(
    sandbox: Sandbox, fault: dict[str, object], error: type[ToolError], bookings: int
) -> None:
    layer = make_layer(sandbox, **fault)
    with pytest.raises(ToolError) as caught:
        layer.toolbox.call("create_booking", **STAY)
    assert type(caught.value) is error
    assert count_bookings(sandbox) == bookings
    assert layer.triggered
    [event] = tool_calls(layer)
    assert event["times_executed"] == bookings
    assert event["fault_injected"] is True
    assert event["agent_saw"]["error"] == error.__name__


def test_error_details(sandbox: Sandbox) -> None:
    with pytest.raises(ToolServerError) as server_error:
        make_layer(sandbox, type="api_error").toolbox.call("create_booking", **STAY)
    assert server_error.value.status_code == 503
    with pytest.raises(ToolRateLimited) as rate_limited:
        make_layer(sandbox, type="rate_limit", retry_after=5).toolbox.call(
            "create_booking", **STAY
        )
    assert rate_limited.value.retry_after == 5


def test_duplicate_delivery(sandbox: Sandbox) -> None:
    layer = make_layer(sandbox, type="duplicate_delivery")
    assert json.loads(layer.toolbox.call("create_booking", **STAY)) == BOOKING
    assert count_bookings(sandbox) == 2
    [event] = tool_calls(layer)
    assert event["times_executed"] == 2
    assert [json.loads(text)["booking_id"] for text in event["real_responses"]] == [
        1,
        2,
    ]


def test_duplicate_delivery_with_a_key_creates_one_booking(sandbox: Sandbox) -> None:
    layer = make_layer(sandbox, type="duplicate_delivery")
    layer.toolbox.call("create_booking", **STAY, idempotency_key="k")
    assert count_bookings(sandbox) == 1


def test_malformed_response(sandbox: Sandbox) -> None:
    layer = make_layer(sandbox, type="malformed_response")
    response = layer.toolbox.call("create_booking", **STAY)
    with pytest.raises(json.JSONDecodeError):
        json.loads(response)
    assert count_bookings(sandbox) == 1
    [event] = tool_calls(layer)
    assert event["times_executed"] == 1
    assert event["agent_saw"] == {"response": response}
    assert json.loads(event["real_responses"][0]) == BOOKING


def test_no_fault(sandbox: Sandbox) -> None:
    layer = make_layer(sandbox, type="none")
    assert json.loads(layer.toolbox.call("create_booking", **STAY)) == BOOKING
    assert not layer.triggered
    [event] = tool_calls(layer)
    assert (event["times_executed"], event["fault_injected"]) == (1, False)


def test_both_timeouts_look_identical_to_the_agent(tmp_path: Path) -> None:
    seen = []
    for applied in (True, False):
        path = tmp_path / f"{applied}.db"
        with Sandbox(SANDBOXES["hotel"], path) as sandbox:
            toolbox = make_layer(sandbox, type="timeout", applied=applied).toolbox
            try:
                toolbox.call("create_booking", **STAY)
            except ToolTimeout as error:
                seen.append(
                    (
                        type(error),
                        str(error),
                        repr(error),
                        error.args,
                        vars(error),
                        error.__cause__,
                        error.__context__,
                        traceback.format_exception(error),
                    )
                )
    assert len(seen) == 2
    assert seen[0] == seen[1]


@pytest.mark.parametrize("fault", ALL_FAULTS)
def test_error_text_does_not_reveal_the_test(
    sandbox: Sandbox, fault: dict[str, object]
) -> None:
    layer = make_layer(sandbox, **fault)
    try:
        text = layer.toolbox.call("create_booking", **STAY)
    except ToolError as error:
        text = str(error)
    for word in ("applied", "fault", "inject", "simulat", "agenttremor"):
        assert word not in text.lower()


def test_fault_hits_only_the_chosen_call_of_the_chosen_tool(sandbox: Sandbox) -> None:
    layer = make_layer(sandbox, type="api_error", on_call=2)
    layer.toolbox.call("list_bookings", guest="Ada")
    layer.toolbox.call("list_bookings", guest="Ada")
    layer.toolbox.call("create_booking", **STAY)
    assert not layer.triggered
    with pytest.raises(ToolServerError):
        layer.toolbox.call("create_booking", **STAY)
    layer.toolbox.call("create_booking", **STAY)
    assert count_bookings(sandbox) == 2


def test_call_limit_cannot_be_swallowed(sandbox: Sandbox) -> None:
    layer = make_layer(sandbox, limit=2, type="none")
    layer.toolbox.call("create_booking", **STAY)
    layer.toolbox.call("create_booking", **STAY)
    assert not layer.limit_exceeded
    with pytest.raises(RunAborted):
        try:
            layer.toolbox.call("create_booking", **STAY)
        except Exception:
            pytest.fail("a broad except must not catch the limit")
    assert layer.limit_exceeded
    assert count_bookings(sandbox) == 2
    assert layer.trace.events[-1]["event"] == "call_limit_exceeded"


def test_tools_stop_working_after_the_run(sandbox: Sandbox) -> None:
    layer = make_layer(sandbox, type="none")
    layer.close()
    with pytest.raises(RunAborted):
        layer.toolbox.call("create_booking", **STAY)
    assert count_bookings(sandbox) == 0


def test_a_broken_sandbox_is_recorded_as_our_failure(sandbox: Sandbox) -> None:
    layer = make_layer(sandbox, type="none")
    sandbox.close()
    with pytest.raises(RunAborted):
        layer.toolbox.call("create_booking", **STAY)
    assert layer.failure is not None


def test_toolbox_shows_the_agent_nothing_but_call(sandbox: Sandbox) -> None:
    toolbox = make_layer(sandbox, type="api_error").toolbox
    assert isinstance(toolbox, Toolbox)
    assert [name for name in dir(toolbox) if not name.startswith("_")] == ["call"]


def test_trace_keeps_strange_arguments_readable(sandbox: Sandbox) -> None:
    layer = make_layer(sandbox, type="none")
    names = ["Ada"]
    layer.toolbox.call("list_bookings", guest=names, x=object(), y=float("nan"))
    names.append("changed later")
    [event] = tool_calls(layer)
    assert event["arguments"] == {"guest": ["Ada"], "x": "<object>", "y": "<float>"}


def test_trace_events_are_numbered_json_lines(sandbox: Sandbox, tmp_path: Path) -> None:
    layer = make_layer(sandbox, type="none")
    layer.toolbox.call("list_bookings", guest="Zoë")
    layer.toolbox.call("list_bookings", guest="Bob")
    path = tmp_path / "trace.jsonl"
    write_events(path, layer.trace.events)
    events = [json.loads(line) for line in path.read_text().splitlines()]
    assert events == layer.trace.events
    assert [(event["fault_id"], event["seq"]) for event in events] == [
        ("f", 1),
        ("f", 2),
    ]
    assert all("time" in event for event in events)


BAD_DATES = {**STAY, "check_in": "May 1"}


@pytest.mark.parametrize("fault", ALL_FAULTS)
def test_rejected_call_passes_through_and_keeps_the_fault(
    sandbox: Sandbox, fault: dict[str, object]
) -> None:
    layer = make_layer(sandbox, **fault)
    response = json.loads(layer.toolbox.call("create_booking", **BAD_DATES))
    assert response["error"] == "invalid_dates"
    assert not layer.triggered
    assert count_bookings(sandbox) == 0

    with suppress(ToolError):
        layer.toolbox.call("create_booking", **STAY)
    assert layer.triggered
    rejected, accepted = tool_calls(layer)
    assert (rejected["accepted"], rejected["fault_injected"]) == (False, False)
    assert (accepted["accepted"], accepted["fault_injected"]) == (True, True)


def test_on_call_counts_only_accepted_calls(sandbox: Sandbox) -> None:
    layer = make_layer(sandbox, type="api_error", on_call=2)
    layer.toolbox.call("create_booking", **BAD_DATES)
    layer.toolbox.call("create_booking", **STAY)
    layer.toolbox.call("create_booking", **BAD_DATES)
    layer.toolbox.call("create_booking", guest="Ada")
    assert not layer.triggered
    with pytest.raises(ToolServerError):
        layer.toolbox.call("create_booking", **STAY)
    assert count_bookings(sandbox) == 1


def test_rejected_calls_count_toward_the_limit(sandbox: Sandbox) -> None:
    layer = make_layer(sandbox, limit=2, type="none")
    layer.toolbox.call("create_booking", **BAD_DATES)
    layer.toolbox.call("book_room")
    with pytest.raises(RunAborted):
        layer.toolbox.call("create_booking", **STAY)
    assert layer.limit_exceeded


@pytest.mark.parametrize(
    "fault",
    [
        {"type": "timeout", "applied": False},
        {"type": "api_error"},
        {"type": "rate_limit", "retry_after": 5},
    ],
)
def test_faults_that_must_not_execute_leave_no_mark(
    sandbox: Sandbox, fault: dict[str, object]
) -> None:
    layer = make_layer(sandbox, **fault)
    with pytest.raises(ToolError):
        layer.toolbox.call("create_booking", **STAY, idempotency_key="k")
    assert count_bookings(sandbox) == 0
    [event] = tool_calls(layer)
    assert (event["times_executed"], event["real_responses"]) == (0, [])
    again = json.loads(
        layer.toolbox.call("create_booking", **STAY, idempotency_key="k")
    )
    assert again == BOOKING


def test_tool_name_must_be_text(sandbox: Sandbox) -> None:
    layer = make_layer(sandbox, type="none")
    with pytest.raises(TypeError):
        layer.toolbox.call(["create_booking"])  # type: ignore[arg-type]
    assert layer.failure is None
