"""Hotel sandbox: tables and tool names. Tool behavior is not built yet."""

from agenttremor.sandbox.definition import SandboxDefinition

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

DEFINITION = SandboxDefinition(
    name="hotel",
    schema=SCHEMA,
    tools=frozenset(
        {"search_hotels", "create_booking", "list_bookings", "cancel_booking"}
    ),
)
