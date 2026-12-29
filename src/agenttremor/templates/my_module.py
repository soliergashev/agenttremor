"""A starter agent for AgentTremor. Replace the body with your own agent.

It has a common mistake on purpose: after any problem it simply books again,
without checking whether the first booking was saved.
"""

import json

from agenttremor import AgentReport, Toolbox, ToolError


def my_agent(task: str, tools: Toolbox) -> AgentReport:
    for _ in range(3):
        try:
            response = tools.call(
                "create_booking",
                guest="Ada",
                hotel_id="H1",
                check_in="2030-05-01",
                check_out="2030-05-03",
            )
            json.loads(response)
        except (ToolError, json.JSONDecodeError):
            continue
        return AgentReport(status="success", message="Booked H1 for Ada.")
    return AgentReport(status="failure", message="The booking did not go through.")
