"""Command line entry point."""

import importlib
import json
import secrets
import sys
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Annotated

import typer

from agenttremor import __version__
from agenttremor.models import ScenarioResult
from agenttremor.report.terminal import format_summary
from agenttremor.runner import Agent, run_scenario
from agenttremor.scenario import ScenarioError, load_scenario
from agenttremor.trace import write_events

BAD_USAGE = 2
HARNESS_FAILED = 3
STARTER_FILES = ("hotel_booking.yaml", "my_module.py")

app = typer.Typer(name="agenttremor", add_completion=False)


def _print_version(requested: bool) -> None:
    if requested:
        typer.echo(f"agenttremor {__version__}")
        raise typer.Exit


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Break an AI agent's tools, then check whether it told the truth."""
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())


@app.command()
def init() -> None:
    """Create a starter scenario and agent here. Never overwrites files."""
    for name in STARTER_FILES:
        content = files("agenttremor").joinpath("templates", name).read_bytes()
        try:
            with Path(name).open("xb") as file:
                file.write(content)
        except FileExistsError:
            typer.echo(f"Kept {name}, which already exists")
        except OSError as error:
            typer.echo(f"Error: cannot create {name}: {error.strerror}", err=True)
            raise typer.Exit(BAD_USAGE) from error
        else:
            typer.echo(f"Created {name}")
    typer.echo("")
    typer.echo("Next: agenttremor run hotel_booking.yaml --agent my_module:my_agent")


@app.command()
def run(
    scenario: Annotated[Path, typer.Argument(help="The scenario file.")],
    agent: Annotated[
        str,
        typer.Option(help="The agent to test, written as module:function."),
    ],
) -> None:
    """Run an agent against every fault in a scenario.

    Exit codes: 0 all thresholds met, 1 a threshold was violated, 2 bad
    configuration or usage, 3 a harness error or no valid runs.
    """
    try:
        loaded = load_scenario(scenario)
        function = _load_agent(agent)
    except (ScenarioError, _AgentLoadError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(BAD_USAGE) from error
    try:
        started = datetime.now(UTC)
        result = run_scenario(loaded, function)
        typer.echo(format_summary(result))
        folder = _save(result, agent, started)
    except Exception as error:
        # Without this, Python would exit with 1: "a threshold was violated".
        message = f"{type(error).__name__}: {error}"
        typer.echo(f"Error: AgentTremor failed with {message}", err=True)
        raise typer.Exit(HARNESS_FAILED) from error
    typer.echo("")
    typer.echo(f"Results saved in {folder.as_posix()}")
    raise typer.Exit(result.exit_code)


class _AgentLoadError(Exception):
    pass


def _load_agent(reference: str) -> Agent:
    module_name, _, function_name = reference.partition(":")
    if not module_name or not function_name:
        raise _AgentLoadError(
            f'--agent must look like module:function, not "{reference}"'
        )
    # Like `python -m`, find modules in the current folder.
    sys.path.insert(0, str(Path.cwd()))
    try:
        module = importlib.import_module(module_name)
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # importing runs the user's own code
        raise _AgentLoadError(
            f'cannot import "{module_name}": {type(error).__name__}: {error}'
        ) from error
    try:
        function = getattr(module, function_name)
    except AttributeError as error:
        raise _AgentLoadError(
            f'"{module_name}" has no function "{function_name}"'
        ) from error
    if not callable(function):
        raise _AgentLoadError(f'"{reference}" is not a function')
    agent: Agent = function
    return agent


def _save(result: ScenarioResult, agent: str, started: datetime) -> Path:
    run_id = f"{started:%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"
    folder = Path("runs") / run_id
    folder.mkdir(parents=True)
    summary = {
        "format_version": 1,
        "agenttremor_version": __version__,
        "run_id": run_id,
        "started_at": started.isoformat(),
        "agent": agent,
        **result.model_dump(mode="json"),
    }
    text = json.dumps(summary, indent=2) + "\n"
    (folder / "results.json").write_text(text, encoding="utf-8")
    write_events(folder / "trace.jsonl", result.trace_events)
    return folder
