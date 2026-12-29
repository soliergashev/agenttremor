"""Command line entry point."""

import importlib
import sys
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Annotated

import typer

from agenttremor import __version__
from agenttremor.report.html import render_report
from agenttremor.report.terminal import format_summary
from agenttremor.runner import Agent, run_scenario
from agenttremor.scenario import ScenarioError, load_scenario
from agenttremor.storage import StorageError, load_run, save_run

BAD_USAGE = 2
HARNESS_FAILED = 3
NOTHING_SAVED = "Stopped before any run finished, so nothing was saved"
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
    trials: Annotated[
        int, typer.Option(min=1, help="How often to run every fault.")
    ] = 1,
) -> None:
    """Run an agent against every fault in a scenario.

    Ctrl+C stops early and saves the finished runs.

    Exit codes: 0 all thresholds met, 1 a threshold was violated, 2 bad
    configuration or usage, 3 a harness error, no valid runs or stopped early.
    """

    def show_progress(trial: int) -> None:
        if trials > 1:
            typer.echo(f"Trial {trial} of {trials}", err=True)

    try:
        loaded = load_scenario(scenario)
        function = _load_agent(agent)
    except (ScenarioError, _AgentLoadError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(BAD_USAGE) from error
    except KeyboardInterrupt as error:
        raise _stopped(NOTHING_SAVED) from error
    try:
        started = datetime.now(UTC)
        result = run_scenario(loaded, function, trials=trials, on_trial=show_progress)
    except Exception as error:
        raise _harness_failure(error) from error
    if not result.runs:
        raise _stopped(NOTHING_SAVED)
    try:
        typer.echo(format_summary(result))
        folder = save_run(result, agent, started, Path("runs"))
    except KeyboardInterrupt as error:
        raise _stopped("Stopped, so the results were not saved completely") from error
    except Exception as error:
        raise _harness_failure(error) from error
    typer.echo("")
    typer.echo(f"Results saved in {folder.as_posix()}")
    typer.echo(f"To see every step: agenttremor report {folder.as_posix()}")
    raise typer.Exit(result.exit_code)


@app.command()
def report(
    folder: Annotated[
        Path, typer.Argument(help="A folder with saved results, runs/<run_id>.")
    ],
) -> None:
    """Create a web page, report.html, from saved results.

    It only reads the saved files, and replaces an earlier report.html.
    """
    try:
        loaded = load_run(folder)
    except StorageError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(BAD_USAGE) from error
    target = folder / "report.html"
    try:
        target.write_text(render_report(loaded), encoding="utf-8")
    except Exception as error:
        raise _harness_failure(error) from error
    typer.echo(f"Report saved as {target.as_posix()}")


def _harness_failure(error: Exception) -> typer.Exit:
    """Explain a crash. Python would exit with 1: "a threshold was violated"."""
    message = f"{type(error).__name__}: {error}"
    typer.echo(f"Error: AgentTremor failed with {message}", err=True)
    return typer.Exit(HARNESS_FAILED)


def _stopped(message: str) -> typer.Exit:
    """Explain Ctrl+C. Without this, the exit code would have another meaning."""
    typer.echo(message, err=True)
    return typer.Exit(HARNESS_FAILED)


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
