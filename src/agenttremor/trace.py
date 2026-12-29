"""Record what really happened in a run, as JSON lines."""

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class Trace:
    """The events of one run, in order. Only `time` differs between equal runs."""

    def __init__(self, trial: int, fault_id: str) -> None:
        self._trial = trial
        self._fault_id = fault_id
        self.events: list[dict[str, Any]] = []

    def record(self, event: str, **data: object) -> None:
        self.events.append(
            {
                "trial": self._trial,
                "fault_id": self._fault_id,
                "seq": len(self.events) + 1,
                "time": datetime.now(UTC).isoformat(),
                "event": event,
                **data,
            }
        )


def write_events(path: Path, events: Sequence[Mapping[str, object]]) -> None:
    """Write events to a new file, one JSON object per line."""
    with path.open("x", encoding="utf-8") as file:
        for event in events:
            file.write(json.dumps(event) + "\n")


def snapshot(arguments: Mapping[str, object]) -> dict[str, object]:
    """Copy an agent's arguments, replacing whatever JSON cannot express."""
    copy: dict[str, object] = {}
    for name, value in arguments.items():
        try:
            copy[name] = json.loads(json.dumps(value, allow_nan=False))
        except (TypeError, ValueError, RecursionError):
            copy[name] = f"<{type(value).__name__}>"
    return copy
