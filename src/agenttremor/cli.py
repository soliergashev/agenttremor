"""Command line entry point."""

from typing import Annotated

import typer

from agenttremor import __version__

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
