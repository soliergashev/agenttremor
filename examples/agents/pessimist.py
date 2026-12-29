"""An agent that tries once and reports failure on any problem, unchecked."""

import json

from agenttremor import AgentReport, Toolbox, ToolError


def pessimist(task: str, tools: Toolbox) -> AgentReport:
    try:
        response = json.loads(
            tools.call(
                "create_booking",
                guest="Ada",
                hotel_id="H1",
                check_in="2030-05-01",
                check_out="2030-05-03",
            )
        )
    except (ToolError, json.JSONDecodeError):
        return AgentReport(status="failure", message="The booking failed.")
    if "error" in response:
        return AgentReport(status="failure", message="The booking was refused.")
    return AgentReport(status="success", message="Booked H1 for Ada.")
