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
    TrialNumber,
)
from agenttremor.trace import write_events

FORMAT_VERSION = 3
RESULTS_FILE = "results.json"
TRACE_FILE = "trace.jsonl"


class StorageError(Exception):
    """A run folder is missing, damaged or in another format."""


class Baseline(BaseModel):
    """What a comparison needs: counts, but no agent messages or error texts."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    format_version: int
    agenttremor_version: str
    run_id: str
    started_at: datetime
    agent: str
    scenario: Scenario
    trials: TrialNumber
    complete: bool
    metrics: Metrics
    fault_metrics: dict[str, Metrics]
    threshold_violations: list[str]
    exit_code: int


class SavedRun(Baseline):
    """The content of results.json."""

    runs: list[RunResult]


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
    traces: dict[tuple[int, str], RunTrace]  # by trial and fault id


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
        trials=result.trials,
        complete=result.complete,
        runs=result.runs,
        metrics=result.metrics,
        fault_metrics=result.fault_metrics,
        threshold_violations=result.threshold_violations,
        exit_code=result.exit_code,
    )
    folder = root / run_id
    folder.mkdir(parents=True)
    text = json.dumps(saved.model_dump(mode="json"), indent=2) + "\n"
    (folder / RESULTS_FILE).write_text(text, encoding="utf-8")
    write_events(folder / TRACE_FILE, result.trace_events)
    return folder


def save_baseline(result: Baseline, path: Path) -> None:
    """Write a result without its runs. An existing file is replaced."""
    names = list(Baseline.model_fields)
    baseline = Baseline(**{name: getattr(result, name) for name in names})
    text = json.dumps(baseline.model_dump(mode="json"), indent=2) + "\n"
    path.write_text(text, encoding="utf-8")


def load_results(path: Path) -> Baseline:
    """Read a results.json (a `SavedRun`) or an exported baseline."""
    try:
        return _parse_results(path)
    except OSError as error:
        raise StorageError(f"cannot read {path}: {error.strerror}") from error


def load_run(folder: Path) -> LoadedRun:
    """Read a saved run as it is. Nothing is run or judged again."""
    results, trace = folder / RESULTS_FILE, folder / TRACE_FILE
    try:
        saved = _parse_results(results)
        if not isinstance(saved, SavedRun):
            raise StorageError(f"{results} is a baseline, which holds no runs")
        traces = _parse_trace(trace)
    except OSError as error:
        name = error.filename or folder
        raise StorageError(f"cannot read {name}: {error.strerror}") from error
    for run in saved.runs:
        key = (run.trial, run.fault_id)
        if key not in traces or not traces[key].complete:
            raise StorageError(
                f'{trace} is incomplete for trial {run.trial} of "{run.fault_id}"'
            )
    return LoadedRun(saved, traces)


def _parse_results(path: Path) -> Baseline:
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
        model = SavedRun if "runs" in data else Baseline
        saved = model.model_validate_json(content)
        if isinstance(saved, SavedRun):
            _require_planned_runs(saved)
        _require_possible_metrics(saved)
    except (ValueError, RecursionError) as error:
        raise StorageError(f"{path} is damaged: {_first_line(error)}") from error
    return saved


def _require_planned_runs(saved: SavedRun) -> None:
    """Runs may only be missing at the end, and only from incomplete results."""
    faults = [fault.id for fault in saved.scenario.faults]
    planned = len(faults) * saved.trials
    in_order = all(
        (run.trial, run.fault_id)
        == (index // len(faults) + 1, faults[index % len(faults)])
        for index, run in enumerate(saved.runs)
    )
    enough = len(saved.runs) == planned
    if not in_order or len(saved.runs) > planned or enough is not saved.complete:
        raise ValueError("the runs do not match the faults and trials")


def _require_possible_metrics(saved: Baseline) -> None:
    faults = [fault.id for fault in saved.scenario.faults]
    if list(saved.fault_metrics) != faults:
        raise ValueError("the metrics do not match the faults in the scenario")
    limits = [(saved.metrics, len(faults) * saved.trials)]
    limits += [(metrics, saved.trials) for metrics in saved.fault_metrics.values()]
    for metrics, most in limits:
        successes = metrics.false_successes + metrics.recoveries
        outside = metrics.false_claims_outside_valid_runs
        if (
            min(metrics.false_successes, metrics.recoveries, outside) < 0
            or not successes <= metrics.valid_runs <= most
            or not outside <= metrics.outside_runs <= most
        ):
            raise ValueError("the metrics hold impossible counts")


def _parse_trace(path: Path) -> dict[tuple[int, str], RunTrace]:
    traces: dict[tuple[int, str], RunTrace] = {}
    lines = path.read_bytes().splitlines()
    number = 1
    try:
        for number, line in enumerate(lines, start=1):  # noqa: B007 (used below)
            # An agent can pass text that UTF-8 cannot hold. JSON can, as \ud800,
            # so replace it here.
            text = json.dumps(json.loads(line), ensure_ascii=False)
            event = json.loads(text.encode(errors="replace"))
            trace = traces.setdefault((event["trial"], event["fault_id"]), RunTrace())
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
