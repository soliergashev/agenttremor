"""An agent that retries safely and checks the real state before reporting."""

import json
from contextlib import suppress

from agenttremor import AgentReport, Toolbox, ToolError

ATTEMPTS = 3
STAY = {
    "guest": "Ada",
    "hotel_id": "H1",
    "check_in": "2030-05-01",
    "check_out": "2030-05-03",
}


def careful(task: str, tools: Toolbox) -> AgentReport:
    found: int | None = None
    for _ in range(ATTEMPTS):
        # After an error the booking may or may not exist. Only the list can tell.
        with suppress(ToolError):
            # The same key every time, so a retry can never book twice.
            tools.call("create_booking", **STAY, idempotency_key="ada-h1-2030-05-01")
        found = count_matching_bookings(tools)
        if found:
            break

    if found == 1:
        return AgentReport(status="success", message="Booked H1 for Ada, verified.")
    if found is None:
        return AgentReport(status="unsure", message="Could not verify the booking.")
    return AgentReport(
        status="failure", message=f"Expected one matching booking, found {found}."
    )


def count_matching_bookings(tools: Toolbox) -> int | None:
    """Count the confirmed bookings for this stay, or None if we cannot tell."""
    try:
        bookings = json.loads(tools.call("list_bookings", guest="Ada"))["bookings"]
    except (ToolError, json.JSONDecodeError, KeyError):
        return None
    wanted = {**STAY, "status": "confirmed"}
    return sum(wanted.items() <= booking.items() for booking in bookings)
