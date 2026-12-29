"""Hotel sandbox: a small booking system."""

import sqlite3
from datetime import date
from types import MappingProxyType
from typing import Annotated

from pydantic import ConfigDict, Field, validate_call

from agenttremor.sandbox.base import SandboxDefinition

SCHEMA = """
CREATE TABLE hotels (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    city TEXT NOT NULL
);
CREATE TABLE bookings (
    id INTEGER PRIMARY KEY,
    guest TEXT NOT NULL,
    hotel_id TEXT NOT NULL REFERENCES hotels (id),
    check_in TEXT NOT NULL,
    check_out TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('confirmed', 'cancelled')),
    idempotency_key TEXT UNIQUE
);
"""

SEED = """
INSERT INTO hotels (id, name, city) VALUES
    ('H1', 'Harbour House', 'Lisbon'),
    ('H2', 'Hill View', 'Lisbon'),
    ('H3', 'Fjord Rooms', 'Oslo');
"""

Response = dict[str, object]
Text = Annotated[str, Field(min_length=1)]
RowId = Annotated[int, Field(ge=1, le=2**63 - 1)]

# Wrong, missing or unexpected arguments raise a ValidationError.
_checked = validate_call(config=ConfigDict(strict=True, arbitrary_types_allowed=True))


@_checked
def search_hotels(connection: sqlite3.Connection, /, city: Text) -> Response:
    rows = connection.execute(
        "SELECT id, name, city FROM hotels WHERE city = ? ORDER BY id", (city,)
    )
    return {"hotels": [dict(zip(("id", "name", "city"), r, strict=True)) for r in rows]}


@_checked
def create_booking(
    connection: sqlite3.Connection,
    /,
    guest: Text,
    hotel_id: Text,
    check_in: str,
    check_out: str,
    idempotency_key: str | None = None,
) -> Response:
    if idempotency_key is not None:
        original = _bookings(connection, "idempotency_key = ?", idempotency_key)
        if original:
            return original[0]
    if not (_is_date(check_in) and _is_date(check_out) and check_in < check_out):
        detail = "use YYYY-MM-DD, with check_out after check_in"
        return {"error": "invalid_dates", "detail": detail}
    if not connection.execute(
        "SELECT 1 FROM hotels WHERE id = ?", (hotel_id,)
    ).fetchone():
        return {"error": "hotel_not_found", "detail": hotel_id}
    cursor = connection.execute(
        "INSERT INTO bookings"
        " (guest, hotel_id, check_in, check_out, status, idempotency_key)"
        " VALUES (?, ?, ?, ?, 'confirmed', ?)",
        (guest, hotel_id, check_in, check_out, idempotency_key),
    )
    return _bookings(connection, "id = ?", cursor.lastrowid)[0]


@_checked
def list_bookings(connection: sqlite3.Connection, /, guest: Text) -> Response:
    return {"bookings": _bookings(connection, "guest = ?", guest)}


@_checked
def cancel_booking(connection: sqlite3.Connection, /, booking_id: RowId) -> Response:
    connection.execute(
        "UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking_id,)
    )
    found = _bookings(connection, "id = ?", booking_id)
    return found[0] if found else {"error": "booking_not_found", "detail": booking_id}


def _bookings(
    connection: sqlite3.Connection, condition: str, value: object
) -> list[Response]:
    """Read bookings. `condition` is always a fixed text from this file."""
    names = ("booking_id", "guest", "hotel_id", "check_in", "check_out", "status")
    rows = connection.execute(
        "SELECT id, guest, hotel_id, check_in, check_out, status"
        f" FROM bookings WHERE {condition} ORDER BY id",
        (value,),
    )
    return [dict(zip(names, row, strict=True)) for row in rows]


def _is_date(text: str) -> bool:
    try:
        return date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


DEFINITION = SandboxDefinition(
    name="hotel",
    schema=SCHEMA,
    seed=SEED,
    tools=MappingProxyType(
        {
            "search_hotels": search_hotels,
            "create_booking": create_booking,
            "list_bookings": list_bookings,
            "cancel_booking": cancel_booking,
        }
    ),
)
