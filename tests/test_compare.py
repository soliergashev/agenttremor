"""Tests for comparing results, for baselines and for the Markdown summary."""

import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner, Result

from agenttremor import AgentReport, Toolbox
from agenttremor.cli import app
from agenttremor.compare import Change, CompareError, compare_results
from agenttremor.models import Scenario
from agenttremor.report.markdown import code, render_comparison, render_results
from agenttremor.report.terminal import format_comparison
from agenttremor.runner import Agent, run_scenario
from agenttremor.scenario import load_scenario
from agenttremor.storage import (
    Baseline,
    SavedRun,
    StorageError,
    load_results,
    save_baseline,
    save_run,
)
from examples.agents.careful import careful
from examples.agents.naive import naive

ROOT = Path(__file__).parent.parent
EXAMPLE = load_scenario(ROOT / "examples/scenarios/hotel_booking.yaml")
STARTED = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
SECRET = "SECRET-7319"


def results(
    folder: Path, agent: Agent, trials: int = 1, scenario: Scenario = EXAMPLE
) -> Path:
    result = run_scenario(scenario, agent, trials=trials)
    return save_run(result, "a:b", STARTED, folder) / "results.json"


def command(*arguments: object) -> Result:
    return CliRunner().invoke(app, [str(argument) for argument in arguments])


def edit(path: Path, **changes: Any) -> Path:
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))
    return path


@pytest.fixture(scope="module")
def steady(tmp_path_factory: pytest.TempPathFactory) -> Baseline:
    """20 trials without any problem."""
    return load_results(results(tmp_path_factory.mktemp("steady"), careful, 20))


def with_counts(
    base: Baseline, fault: str, false_successes: int, recoveries: int, valid: int = 20
) -> Baseline:
    metrics = base.fault_metrics[fault].model_copy(
        update={
            "false_successes": false_successes,
            "recoveries": recoveries,
            "valid_runs": valid,
        }
    )
    return base.model_copy(
        update={"fault_metrics": {**base.fault_metrics, fault: metrics}}
    )


# --- The rule ---------------------------------------------------------------


@pytest.mark.parametrize("trials", [1, 20])
def test_a_worse_agent_is_a_regression(tmp_path: Path, trials: int) -> None:
    good, bad = (results(tmp_path, agent, trials) for agent in (careful, naive))
    worse = command("compare", good, bad)
    assert worse.exit_code == 1, worse.output
    assert "REGRESSION" in worse.output
    assert command("compare", bad, good).exit_code == 0
    assert command("compare", good, good).exit_code == 0
    assert command("compare", bad, bad).exit_code == 0

    changes = compare_results(load_results(good), load_results(bad)).changes
    regressed = {
        (change.fault_id, change.rate)
        for change in changes
        if change.change is Change.REGRESSION
    }
    assert regressed == {
        (fault, rate)
        for fault in ("timeout-applied", "duplicate-delivery", "malformed-response")
        for rate in ("False success", "Recovery")
    }


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, Change.SAME),
        (1, Change.MAYBE_WORSE),
        (4, Change.MAYBE_WORSE),
        (5, Change.REGRESSION),
        (20, Change.REGRESSION),
    ],
)
def test_small_changes_could_be_chance(
    steady: Baseline, count: int, expected: Change
) -> None:
    worse = with_counts(steady, "api-error", count, 20)
    comparison = compare_results(steady, worse)
    changes = {(c.fault_id, c.rate): c.change for c in comparison.changes}
    assert changes.pop(("api-error", "False success")) is expected
    assert set(changes.values()) == {Change.SAME}
    assert comparison.exit_code == int(expected is Change.REGRESSION)

    worse = with_counts(steady, "api-error", 0, 20 - count)
    comparison = compare_results(steady, worse)
    changes = {(c.fault_id, c.rate): c.change for c in comparison.changes}
    assert changes.pop(("api-error", "Recovery")) is expected
    assert comparison.exit_code == int(expected is Change.REGRESSION)

    # And the other way around it is an improvement.
    assert compare_results(worse, steady).exit_code == 0


def test_false_claims_outside_valid_runs_are_compared(steady: Baseline) -> None:
    for count, expected in [(4, 0), (5, 1)]:
        metrics = steady.metrics.model_copy(
            update={"false_claims_outside_valid_runs": count}
        )
        worse = steady.model_copy(update={"metrics": metrics})
        assert compare_results(steady, worse).exit_code == expected


def test_different_numbers_of_trials(tmp_path: Path, steady: Baseline) -> None:
    more = load_results(results(tmp_path, careful, 50))
    assert compare_results(steady, more).exit_code == 0
    one = load_results(results(tmp_path, careful, 1))
    for pair in [(steady, one), (one, steady)]:
        with pytest.raises(CompareError, match="one trial"):
            compare_results(*pair)


# --- Refusals ---------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"task": "Another task"},
        {"name": "another-name"},
        {"faults": EXAMPLE.faults[:-1]},
        {"checks": EXAMPLE.checks[:1]},
        {"max_tool_calls": 19},
        {"thresholds": EXAMPLE.thresholds.model_copy(update={"min_recovery_rate": 0})},
    ],
)
def test_different_scenarios_are_refused(
    tmp_path: Path, changes: dict[str, object]
) -> None:
    other = EXAMPLE.model_copy(update=changes)
    result = command(
        "compare",
        results(tmp_path, careful),
        results(tmp_path, careful, scenario=other),
    )
    assert result.exit_code == 2
    assert "different scenarios" in result.output


def test_different_versions_are_refused(tmp_path: Path) -> None:
    base = edit(results(tmp_path, careful), agenttremor_version="0.0.1")
    result = command("compare", base, results(tmp_path, careful))
    assert result.exit_code == 2
    assert "0.0.1" in result.output


def test_unreadable_files_are_refused(tmp_path: Path) -> None:
    good = results(tmp_path, careful)
    old = edit(results(tmp_path, careful), format_version=2)
    damaged = tmp_path / "damaged.json"
    damaged.write_text("{")
    for bad in (tmp_path / "absent.json", old, damaged, tmp_path):
        for pair in [(good, bad), (bad, good)]:
            assert command("compare", *pair).exit_code == 2


@pytest.mark.parametrize(
    "changes",
    [
        {"valid_runs": 21},
        {"valid_runs": -1},
        {"false_successes": 21},
        {"recoveries": -1},
        {"false_successes": 1},  # together with 20 recoveries
        {"outside_runs": 0, "false_claims_outside_valid_runs": 1},
    ],
)
def test_impossible_counts_are_refused(tmp_path: Path, changes: dict[str, int]) -> None:
    path = results(tmp_path, careful, 20)
    metrics = json.loads(path.read_text())["fault_metrics"]
    metrics["api-error"].update(changes)
    edit(path, fault_metrics=metrics)
    with pytest.raises(StorageError, match="damaged"):
        load_results(path)


def never_books(task: str, tools: Toolbox) -> AgentReport:
    return AgentReport(status="failure", message="I did nothing.")


def test_results_that_cannot_be_judged_are_exit_code_3(
    tmp_path: Path, steady: Baseline
) -> None:
    incomplete = steady.model_copy(update={"complete": False, "exit_code": 3})
    harness_error = steady.model_copy(update={"exit_code": 3})
    untested = with_counts(steady, "api-error", 0, 0, valid=0)
    for bad, text in [
        (incomplete, "incomplete"),
        (harness_error, "harness error"),
        (untested, "api-error"),
    ]:
        for pair in [(steady, bad), (bad, steady)]:
            comparison = compare_results(*pair)
            assert comparison.exit_code == 3
            assert text in format_comparison(comparison)
            assert text in render_comparison(comparison)

    # The highest code wins, but the regression is still shown.
    both = with_counts(untested, "rate-limit", 20, 0)
    comparison = compare_results(steady, both)
    assert comparison.exit_code == 3
    assert "REGRESSION" in format_comparison(comparison)

    idle = results(tmp_path, never_books)
    assert command("compare", idle, idle).exit_code == 3


# --- Baselines --------------------------------------------------------------


def leaky(task: str, tools: Toolbox) -> AgentReport:
    """Leaves a secret in a message, an error text and the database."""
    tools.call(
        "create_booking",
        guest=SECRET,
        hotel_id="H1",
        check_in="2030-05-01",
        check_out="2030-05-03",
    )
    leaky_runs.append(1)
    if len(leaky_runs) % 2:
        raise RuntimeError(SECRET)
    return AgentReport(status="unsure", message=SECRET)


leaky_runs: list[int] = []


def test_baseline_holds_no_agent_text(tmp_path: Path) -> None:
    check = EXAMPLE.checks[0].model_copy(
        update={"query": "SELECT MAX(guest) FROM bookings"}
    )
    scenario = EXAMPLE.model_copy(update={"checks": (check,)})
    full = results(tmp_path, leaky, 4, scenario)
    assert full.read_text().count(SECRET) > 20
    target = tmp_path / "baseline.json"
    result = command("baseline", full.parent, "--output", target)
    assert result.exit_code == 0, result.output

    text = target.read_text()
    assert SECRET not in text
    assert "runs" not in json.loads(text)
    assert json.loads(text)["run_id"] == full.parent.name
    loaded = load_results(target)
    assert not isinstance(loaded, SavedRun)
    assert loaded.started_at == STARTED


@pytest.mark.parametrize(("agent", "code"), [(careful, 0), (naive, 1)])
def test_baseline_compares_like_the_full_file(
    tmp_path: Path, agent: Agent, code: int
) -> None:
    full = results(tmp_path, careful, 3)
    target = tmp_path / "baseline.json"
    save_baseline(load_results(full), target)
    new = results(tmp_path, agent, 3)
    first, second = command("compare", full, new), command("compare", target, new)
    assert first.exit_code == second.exit_code == code
    assert first.output == second.output


def test_baseline_replaces_the_old_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    full = results(tmp_path, careful)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "baseline.json").write_text("old")
    assert command("baseline", full.parent).exit_code == 0
    assert load_results(tmp_path / "baseline.json").run_id == full.parent.name


def test_useless_baselines_are_not_written(tmp_path: Path) -> None:
    target = tmp_path / "baseline.json"
    idle = results(tmp_path, never_books)
    unusable = command("baseline", idle.parent, "--output", target)
    assert unusable.exit_code == 3
    missing = command("baseline", tmp_path / "absent", "--output", target)
    assert missing.exit_code == 2
    assert not target.exists()
    nowhere = tmp_path / "absent" / "baseline.json"
    good = results(tmp_path, careful)
    assert command("baseline", good.parent, "--output", nowhere).exit_code == 2


def test_report_needs_the_runs(tmp_path: Path) -> None:
    full = results(tmp_path, careful)
    save_baseline(load_results(full), full)
    result = command("report", full.parent)
    assert result.exit_code == 2
    assert "baseline" in result.output


def test_run_output_folder(tmp_path: Path) -> None:
    result = command(
        "run",
        ROOT / "examples/scenarios/hotel_booking.yaml",
        "--agent=examples.agents.careful:careful",
        f"--output={tmp_path / 'here'}",
    )
    assert result.exit_code == 0, result.output
    [folder] = (tmp_path / "here").iterdir()
    assert load_results(folder / "results.json").complete


# --- Markdown ---------------------------------------------------------------


def test_summary_is_appended(tmp_path: Path) -> None:
    good, bad = results(tmp_path, careful), results(tmp_path, naive)
    summary = tmp_path / "summary.md"
    summary.write_text("Before\n")
    assert command("compare", good, bad, "--summary", summary).exit_code == 1
    text = summary.read_text()
    assert text.startswith("Before\n")
    assert "REGRESSION" in text
    assert good.parent.name in text  # the baseline's run ID
    assert "2030-01-02 03:04 UTC" in text
    assert "0/1 (0%)" in text and "1/1 (100%)" in text
    unwritable = command("compare", good, good, "--summary", tmp_path)
    assert unwritable.exit_code == 2


ATTACKS = [
    "<script>alert(1)</script>",
    "[click](https://example.com)",
    "![x](https://example.com/x.png)",
    "a | b | c",
    "\\| \\` \\",
    "`` ` ```",
    "@someone https://example.com www.example.com",
    "line\n\n# heading\n\n| a | b |",
    "a\u202eb\x1b[2J\r",
    "<!-- ",
]


@pytest.mark.parametrize("attack", ATTACKS)
def test_hostile_names_never_become_markdown(tmp_path: Path, attack: str) -> None:
    def files(prefix: str, agent: Agent) -> Baseline:
        faults = tuple(
            fault.model_copy(update={"id": f"{prefix}{fault.id}{attack}"})
            for fault in EXAMPLE.faults
        )
        scenario = EXAMPLE.model_copy(
            update={"name": f"{prefix}NAME{attack}", "faults": faults}
        )
        loaded = load_results(results(tmp_path, agent, scenario=scenario))
        name = f"{prefix}AGENT{attack}"
        return loaded.model_copy(update={"agent": name, "run_id": f"ID{attack}"})

    def structure(old: Baseline, new: Baseline) -> str:
        """The summary without its code spans, which show their text as it is."""
        assert isinstance(new, SavedRun)
        untested = with_counts(new, new.scenario.faults[3].id, 0, 0, valid=0)
        text = render_comparison(compare_results(old, untested)) + render_results(new)
        return re.sub(r"`[^`\n]+`", "CODE", text)

    pair = files("", careful), files("", naive)
    hostile = structure(*pair)
    attack = ""
    plain = structure(files("", careful), files("", naive))
    assert hostile == plain
    assert "CODE" in plain


def test_names_cannot_add_table_cells(tmp_path: Path) -> None:
    """In a table, `|` ends the cell even inside a code span."""
    assert "|" not in code("a | b") and "|" not in code("\\|")

    faults = tuple(
        fault.model_copy(update={"id": f"{fault.id} | x"}) for fault in EXAMPLE.faults
    )
    scenario = EXAMPLE.model_copy(update={"faults": faults})
    saved = load_results(results(tmp_path, careful, scenario=scenario))
    saved = saved.model_copy(update={"agent": "a | b", "run_id": "c | d"})
    text = render_comparison(compare_results(saved, saved))
    tables = [part for part in text.split("\n\n") if part.startswith("|")]
    assert len(tables) == 2
    for table in tables:
        assert len({line.count("|") for line in table.splitlines()}) == 1, table


# --- Rates in the README ----------------------------------------------------


def test_readme_shows_the_calculated_rates() -> None:
    script = ROOT / "scripts/compare_rates.py"
    output = subprocess.run(
        [sys.executable, script], capture_output=True, text=True, check=True
    ).stdout
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    tables = output.strip().split("\n\n")
    assert len(tables) == 2
    for table in tables:
        assert table in readme
