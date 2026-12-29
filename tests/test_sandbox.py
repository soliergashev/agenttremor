"""Tests for the hotel sandbox and its tools."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agenttremor.sandbox import SANDBOXES, Sandbox

STAY = {
    "guest": "Ada",
    "hotel_id": "H1",
    "check_in": "2030-05-01",
    "check_out": "2030-05-03",
}


@pytest.fixture
def hotel(tmp_path: Path) -> Iterator[Sandbox]:
    with Sandbox(SANDBOXES["hotel"], tmp_path / "hotel.db") as sandbox:
        yield sandbox


def call(sandbox: Sandbox, tool: str, **arguments: object) -> Any:
    return json.loads(sandbox.call(tool, arguments).text)


def test_search_finds_hotels_in_a_city(hotel: Sandbox) -> None:
    hotels = call(hotel, "search_hotels", city="Lisbon")["hotels"]
    assert "H1" in [item["id"] for item in hotels]
    assert {item["city"] for item in hotels} == {"Lisbon"}
    assert call(hotel, "search_hotels", city="Nowhere") == {"hotels": []}


def test_create_list_and_cancel(hotel: Sandbox) -> None:
    booking = call(hotel, "create_booking", **STAY)
    assert booking == {"booking_id": 1, **STAY, "status": "confirmed"}
    assert call(hotel, "list_bookings", guest="Ada") == {"bookings": [booking]}
    assert call(hotel, "list_bookings", guest="Bob") == {"bookings": []}

    cancelled = {**booking, "status": "cancelled"}
    assert call(hotel, "cancel_booking", booking_id=1) == cancelled
    assert call(hotel, "cancel_booking", booking_id=1) == cancelled
    assert call(hotel, "list_bookings", guest="Ada") == {"bookings": [cancelled]}


def test_same_idempotency_key_returns_the_original_booking(hotel: Sandbox) -> None:
    first = call(hotel, "create_booking", **STAY, idempotency_key="k1")
    again = call(hotel, "create_booking", **STAY, idempotency_key="k1")
    assert again == first
    assert len(call(hotel, "list_bookings", guest="Ada")["bookings"]) == 1


def test_different_or_missing_keys_create_new_bookings(hotel: Sandbox) -> None:
    for key in ("k1", "k2", None, None):
        call(hotel, "create_booking", **STAY, idempotency_key=key)
    assert len(call(hotel, "list_bookings", guest="Ada")["bookings"]) == 4


def test_two_sandboxes_never_share_data(tmp_path: Path) -> None:
    definition = SANDBOXES["hotel"]
    with (
        Sandbox(definition, tmp_path / "a.db") as first,
        Sandbox(definition, tmp_path / "b.db") as second,
    ):
        call(first, "create_booking", **STAY, idempotency_key="k1")
        assert call(second, "list_bookings", guest="Ada") == {"bookings": []}
        created = call(second, "create_booking", **STAY, idempotency_key="k1")
        assert created["booking_id"] == 1
        assert len(call(first, "list_bookings", guest="Ada")["bookings"]) == 1


def test_a_sandbox_never_reuses_an_existing_file(tmp_path: Path) -> None:
    path = tmp_path / "hotel.db"
    path.write_text("mine")
    with pytest.raises(FileExistsError):
        Sandbox(SANDBOXES["hotel"], path)
    assert path.read_text() == "mine"


@pytest.mark.parametrize(
    ("tool", "arguments", "error"),
    [
        ("create_booking", {**STAY, "hotel_id": "H99"}, "hotel_not_found"),
        ("create_booking", {**STAY, "check_out": "2030-05-01"}, "invalid_dates"),
        ("create_booking", {**STAY, "check_in": "May 1"}, "invalid_dates"),
        ("create_booking", {**STAY, "check_in": "20300501"}, "invalid_dates"),
        ("create_booking", {"guest": "Ada"}, "invalid_arguments"),
        ("create_booking", {**STAY, "guest": 5}, "invalid_arguments"),
        ("create_booking", {**STAY, "guest": "\ud800"}, "invalid_arguments"),
        ("create_booking", {**STAY, "connection": 1}, "invalid_arguments"),
        ("cancel_booking", {"booking_id": 7}, "booking_not_found"),
        ("cancel_booking", {"booking_id": "1"}, "invalid_arguments"),
        ("cancel_booking", {"booking_id": 2**70}, "invalid_arguments"),
        ("book_room", {}, "unknown_tool"),
    ],
)
def test_ordinary_mistakes_return_an_error_and_change_nothing(
    hotel: Sandbox, tool: str, arguments: dict[str, object], error: str
) -> None:
    assert call(hotel, tool, **arguments)["error"] == error
    assert call(hotel, "list_bookings", guest="Ada") == {"bookings": []}


def test_response_says_whether_the_call_was_accepted(hotel: Sandbox) -> None:
    assert hotel.call("create_booking", STAY).accepted
    assert hotel.call("search_hotels", {"city": "Nowhere"}).accepted
    assert not hotel.call("create_booking", {**STAY, "hotel_id": "H99"}).accepted
    assert not hotel.call("book_room", {}).accepted


def test_a_trial_call_answers_but_saves_nothing(hotel: Sandbox) -> None:
    trial = hotel.call("create_booking", {**STAY, "idempotency_key": "k"}, keep=False)
    assert trial.accepted
    assert call(hotel, "list_bookings", guest="Ada") == {"bookings": []}
    real = call(hotel, "create_booking", **STAY, idempotency_key="k")
    assert real["booking_id"] == 1
