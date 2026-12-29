"""Save finished runs in a folder, and read them back."""

import json
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from agenttremor import __version__
from agenttremor.models import (
    Metrics,
    RunResult,
    Scenario,
    ScenarioResult,
    TableRows,
)
from agenttremor.trace import write_events

FORMAT_VERSION = 2
RESULTS_FILE = "results.json"
TRACE_FILE = "trace.jsonl"


class StorageError(Exception):
    """A run folder is missing, damaged or in another format."""


class SavedRun(BaseModel):
    """The content of results.json."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    format_version: int
    agenttremor_version: str
    run_id: str
    started_at: datetime
    agent: str
    scenario: Scenario
    runs: list[RunResult]
    metrics: Metrics
    threshold_violations: list[str]
    exit_code: int


class _Event(BaseModel):
    """The parts of a trace event that a report needs."""

    model_config = ConfigDict(extra="ignore", strict=True, frozen=True)


class AgentSaw(_Event):
    """Either a response, or the name and message of an error."""

    response: str | None = None
    error: str | None = None
    message: str | None = None


class ToolCallEvent(_Event):
    tool: str
    arguments: dict[str, Any]
    accepted: bool
    fault_injected: bool
    times_executed: int
    real_responses: list[str]
    agent_saw: AgentSaw


class FinalStateEvent(_Event):
    tables: list[TableRows]


@dataclass
class RunTrace:
    """What the trace says about one run."""

    steps: list[ToolCallEvent] = field(default_factory=list)
    tables: list[TableRows] | None = None  # None if they could not be read
    complete: bool = False


@dataclass(frozen=True)
class LoadedRun:
    saved: SavedRun
    traces: dict[str, RunTrace]  # by fault id


def save_run(result: ScenarioResult, agent: str, started: datetime, root: Path) -> Path:
    """Write the results and the trace to a new folder and return its path."""
    run_id = f"{started:%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"
    saved = SavedRun(
        format_version=FORMAT_VERSION,
        agenttremor_version=__version__,
        run_id=run_id,
        started_at=started,
        agent=agent,
        scenario=result.scenario,
        runs=result.runs,
        metrics=result.metrics,
        threshold_violations=result.threshold_violations,
        exit_code=result.exit_code,
    )
    folder = root / run_id
    folder.mkdir(parents=True)
    text = json.dumps(saved.model_dump(mode="json"), indent=2) + "\n"
    (folder / RESULTS_FILE).write_text(text, encoding="utf-8")
    write_events(folder / TRACE_FILE, result.trace_events)
    return folder


def load_run(folder: Path) -> LoadedRun:
    """Read a saved run as it is. Nothing is run or judged again."""
    results, trace = folder / RESULTS_FILE, folder / TRACE_FILE
    try:
        saved = _parse_results(results)
        traces = _parse_trace(trace)
    except OSError as error:
        name = error.filename or folder
        raise StorageError(f"cannot read {name}: {error.strerror}") from error
    for run in saved.runs:
        if run.fault_id not in traces or not traces[run.fault_id].complete:
            raise StorageError(f'{trace} is incomplete for the run "{run.fault_id}"')
    return LoadedRun(saved, traces)


def _parse_results(path: Path) -> SavedRun:
    content = path.read_bytes()
    try:
        data = json.loads(content)
        if not isinstance(data, dict):
            raise ValueError("it holds no named fields")
        version = data.get("format_version")
        if version != FORMAT_VERSION:
            raise StorageError(
                f"{path} uses format {version}, but this version of AgentTremor "
                f"reads format {FORMAT_VERSION}. Please run the scenario again"
            )
        saved = SavedRun.model_validate_json(content)
        planned = [fault.id for fault in saved.scenario.faults]
        if [run.fault_id for run in saved.runs] != planned:
            raise ValueError("the runs do not match the faults in the scenario")
    except (ValueError, RecursionError) as error:
        raise StorageError(f"{path} is damaged: {_first_line(error)}") from error
    return saved


def _parse_trace(path: Path) -> dict[str, RunTrace]:
    traces: dict[str, RunTrace] = {}
    lines = path.read_bytes().splitlines()
    number = 1
    try:
        for number, line in enumerate(lines, start=1):  # noqa: B007 (used below)
            # An agent can pass text that UTF-8 cannot hold. JSON can, as \ud800,
            # so replace it here.
            text = json.dumps(json.loads(line), ensure_ascii=False)
            event = json.loads(text.encode(errors="replace"))
            trace = traces.setdefault(event["fault_id"], RunTrace())
            match event["event"]:
                case "tool_call":
                    trace.steps.append(ToolCallEvent.model_validate(event))
                case "final_state":
                    trace.tables = FinalStateEvent.model_validate(event).tables
                case "verdict":
                    trace.complete = True
    except (ValueError, TypeError, KeyError, RecursionError) as error:
        message = f"{path} is damaged on line {number}: {_first_line(error)}"
        raise StorageError(message) from error
    return traces


def _first_line(error: Exception) -> str:
    if isinstance(error, ValidationError):
        detail = error.errors()[0]
        return f"{'.'.join(map(str, detail['loc']))}: {detail['msg']}"
    return str(error).split("\n")[0]
