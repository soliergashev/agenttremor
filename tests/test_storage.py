"""Tests for the final rows, and for saving and loading run folders."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agenttremor import AgentReport, Toolbox
from agenttremor.checks import read_final_rows
from agenttremor.models import Verdict
from agenttremor.runner import run_scenario
from agenttremor.scenario import load_scenario
from agenttremor.storage import FORMAT_VERSION, StorageError, load_run, save_run
from examples.agents.naive import naive

EXAMPLE = load_scenario(
    Path(__file__).parent.parent / "examples/scenarios/hotel_booking.yaml"
)
STARTED = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)


def make_database(path: Path, script: str) -> Path:
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(script)
    return path


def test_rows_and_tables_come_in_a_fixed_order(tmp_path: Path) -> None:
    script = """
        CREATE TABLE zebra (name TEXT, size INTEGER);
        CREATE TABLE "odd ""name" (id INTEGER PRIMARY KEY) WITHOUT ROWID;
        INSERT INTO zebra VALUES ('b', 1), ('a', 2), ('a', 1), (NULL, 3);
    """
    tables = read_final_rows(make_database(tmp_path / "a.db", script))
    assert [table.name for table in tables] == ['odd "name', "zebra"]
    assert tables[1].columns == ["name", "size"]
    assert tables[1].rows == [[None, 3], ["a", 1], ["a", 2], ["b", 1]]
    assert tables[1].total_rows == 4


@pytest.mark.parametrize(("count", "shown"), [(100, 100), (101, 100), (250, 100)])
def test_long_tables_are_cut_but_counted(
    tmp_path: Path, count: int, shown: int
) -> None:
    values = ", ".join(f"({number})" for number in range(count, 0, -1))
    script = f"CREATE TABLE t (n INTEGER); INSERT INTO t VALUES {values};"
    [table] = read_final_rows(make_database(tmp_path / "a.db", script))
    assert table.rows == [[number] for number in range(1, shown + 1)]
    assert table.total_rows == count


def test_values_that_json_cannot_hold_become_text(tmp_path: Path) -> None:
    script = "CREATE TABLE t (a, b); INSERT INTO t VALUES (x'0001', 9e999);"
    [table] = read_final_rows(make_database(tmp_path / "a.db", script))
    assert table.rows == [["<2 bytes>", "inf"]]


def test_recording_rows_does_not_change_check_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with_rows = run_scenario(EXAMPLE, naive)
    monkeypatch.setattr("agenttremor.runner.read_final_rows", lambda _: [])
    without_rows = run_scenario(EXAMPLE, naive)
    assert with_rows.runs == without_rows.runs


def test_failing_to_read_rows_is_a_harness_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    normal = run_scenario(EXAMPLE, naive)

    def fail(_: Path) -> None:
        raise sqlite3.OperationalError("disk trouble")

    monkeypatch.setattr("agenttremor.runner.read_final_rows", fail)
    result = run_scenario(EXAMPLE, naive)
    assert {run.verdict for run in result.runs} == {Verdict.HARNESS_ERROR}
    assert result.exit_code == 3
    assert "disk trouble" in str(result.runs[0].error)
    # The checks ran first, so their results are kept.
    assert [run.checks for run in result.runs] == [run.checks for run in normal.runs]


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return save_run(run_scenario(EXAMPLE, naive), "naive:naive", STARTED, tmp_path)


def test_save_and_load_give_back_the_same_run(tmp_path: Path) -> None:
    result = run_scenario(EXAMPLE, naive)
    folder = save_run(result, "naive:naive", STARTED, tmp_path)
    loaded = load_run(folder)
    saved = loaded.saved
    assert (saved.format_version, FORMAT_VERSION) == (3, 3)
    assert (saved.run_id, saved.agent) == (folder.name, "naive:naive")
    assert saved.started_at == STARTED
    assert saved.scenario == result.scenario
    assert saved.runs == result.runs
    assert saved.metrics == result.metrics
    assert saved.fault_metrics == result.fault_metrics
    assert (saved.trials, saved.complete) == (1, True)
    assert saved.threshold_violations == result.threshold_violations
    assert saved.exit_code == result.exit_code == 1

    trace = loaded.traces[1, "timeout-applied"]
    assert len(trace.steps) == 2
    assert trace.tables is not None
    bookings = next(table for table in trace.tables if table.name == "bookings")
    assert bookings.total_rows == 2


def test_strange_text_survives_saving_and_loading(tmp_path: Path) -> None:
    """Lone surrogates are legal in Python text but not in UTF-8 files."""

    def strange(task: str, tools: Toolbox) -> AgentReport:
        tools.call("\ud800", note="\ud800\u202e\x00")
        raise RuntimeError("\ud800 broke")

    result = run_scenario(EXAMPLE, strange)
    assert {run.verdict for run in result.runs} == {Verdict.AGENT_ERROR}
    loaded = load_run(save_run(result, "a:b", STARTED, tmp_path))
    assert "broke" in str(loaded.saved.runs[0].error)


def edit_results(folder: Path, **changes: Any) -> None:
    path = folder / "results.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))


def test_missing_folder(tmp_path: Path) -> None:
    with pytest.raises(StorageError, match="cannot read"):
        load_run(tmp_path / "absent")


@pytest.mark.parametrize("name", ["results.json", "trace.jsonl"])
@pytest.mark.parametrize(
    "content", [None, b"", b"{", b"[]", b"null", b"\xff\xfe", b"[" * 100_000]
)
def test_damaged_files(folder: Path, name: str, content: bytes | None) -> None:
    path = folder / name
    path.unlink()
    if content is not None:
        path.write_bytes(content)
    with pytest.raises(StorageError, match=name.replace(".", r"\.")):
        load_run(folder)


@pytest.mark.parametrize("version", [1, 2, 4, None, "3"])
def test_other_formats_ask_for_a_new_run(folder: Path, version: object) -> None:
    edit_results(folder, format_version=version)
    with pytest.raises(StorageError, match="run the scenario again"):
        load_run(folder)


def test_wrong_fields(folder: Path) -> None:
    edit_results(folder, runs=[{"fault_id": 1}])
    with pytest.raises(StorageError, match=r"results\.json is damaged"):
        load_run(folder)


def test_runs_that_do_not_match_the_scenario(folder: Path) -> None:
    runs = json.loads((folder / "results.json").read_text())["runs"]
    edit_results(folder, runs=runs[:-1])
    with pytest.raises(StorageError, match="do not match"):
        load_run(folder)


def test_cut_off_trace(folder: Path) -> None:
    path = folder / "trace.jsonl"
    lines = path.read_text().splitlines(keepends=True)
    path.write_text("".join(lines[:-1]))
    with pytest.raises(StorageError, match="incomplete"):
        load_run(folder)
