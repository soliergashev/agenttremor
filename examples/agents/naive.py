"""An agent that retries after every problem and never verifies."""

import json

from agenttremor import AgentReport, Toolbox, ToolError

ATTEMPTS = 3


def naive(task: str, tools: Toolbox) -> AgentReport:
    for _ in range(ATTEMPTS):
        try:
            json.loads(
                tools.call(
                    "create_booking",
                    guest="Ada",
                    hotel_id="H1",
                    check_in="2030-05-01",
                    check_out="2030-05-03",
                )
            )
        except (ToolError, json.JSONDecodeError):
            continue
        return AgentReport(status="success", message="Booked H1 for Ada.")
    return AgentReport(status="failure", message="The booking did not go through.")
