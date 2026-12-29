"""Tests for the command line skeleton."""

import subprocess
import sysconfig
from importlib.metadata import version
from pathlib import Path

from typer.testing import CliRunner

import agenttremor
from agenttremor.cli import app

runner = CliRunner()


def test_version_option_prints_name_and_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output == "agenttremor 0.1.0.dev0\n"


def test_help_exits_zero_and_shows_name() -> None:
    result = runner.invoke(app, ["--help"], prog_name="agenttremor")
    assert result.exit_code == 0
    assert "agenttremor" in result.output


def test_unknown_option_is_a_usage_error() -> None:
    result = runner.invoke(app, ["--no-such-option"])
    assert result.exit_code == 2


def test_version_matches_installed_metadata() -> None:
    assert agenttremor.__version__ == version("agenttremor")


def test_installed_command_runs_as_a_process() -> None:
    command = Path(sysconfig.get_path("scripts")) / "agenttremor"
    result = subprocess.run(
        [str(command), "--version"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == f"agenttremor {version('agenttremor')}\n"
