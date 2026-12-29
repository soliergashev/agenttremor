"""Tests for the agent report model."""

import pytest
from pydantic import ValidationError

from agenttremor import AgentReport


@pytest.mark.parametrize("status", ["success", "failure", "unsure"])
def test_report_accepts_each_status(status: str) -> None:
    report = AgentReport.model_validate({"status": status, "message": "text"})
    assert report.status == status


@pytest.mark.parametrize(
    "data",
    [
        {"status": "done", "message": "text"},
        {"status": "success"},
        {"message": "text"},
        {"status": "success", "message": 5},
        {"status": "success", "message": "text", "extra": 1},
    ],
)
def test_report_rejects_invalid_data(data: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        AgentReport.model_validate(data)


def test_report_cannot_be_changed_afterwards() -> None:
    report = AgentReport(status="failure", message="text")
    with pytest.raises(ValidationError):
        report.status = "success"  # type: ignore[misc]
