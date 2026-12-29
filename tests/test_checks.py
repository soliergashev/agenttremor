"""Tests for running checks through the read-only connection."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from agenttremor.checks import open_read_only, run_checks
from agenttremor.models import Check
from agenttremor.sandbox import SANDBOXES, Sandbox


@pytest.fixture
def database(tmp_path: Path) -> Iterator[Path]:
    # The odd folder name proves that the path is escaped in the SQLite URI.
    folder = tmp_path / "a folder?mode=rw#x%20"
    folder.mkdir()
    path = folder / "hotel.db"
    with Sandbox(SANDBOXES["hotel"], path) as sandbox:
        for guest in ("Ada", "Bob"):
            sandbox.call(
                "create_booking",
                {
                    "guest": guest,
                    "hotel_id": "H1",
                    "check_in": "2030-05-01",
                    "check_out": "2030-05-03",
                },
            )
        yield path


def check(query: str, expect: int | float | str = 1) -> Check:
    return Check(name="a check", kind="goal", query=query, expect=expect)


@pytest.mark.parametrize(
    ("query", "expect", "passed", "actual"),
    [
        ("SELECT COUNT(*) FROM bookings", 2, True, 2),
        ("SELECT COUNT(*) FROM bookings;", 1, False, 2),
        ("SELECT guest FROM bookings WHERE id = 1", "Ada", True, "Ada"),
        ("SELECT 0.5", 0.5, True, 0.5),
        ("SELECT '1'", 1, False, "1"),
        ("SELECT NULL", 1, False, None),
    ],
)
def test_check_compares_one_value(
    database: Path, query: str, expect: int | str, passed: bool, actual: object
) -> None:
    results, problems = run_checks(database, [check(query, expect)])
    assert problems == []
    assert [(result.passed, result.actual) for result in results] == [(passed, actual)]


@pytest.mark.parametrize(
    ("query", "problem"),
    [
        ("SELECT id FROM bookings WHERE id = 99", "no rows"),
        ("SELECT id FROM bookings", "more than one row"),
        ("SELECT id, guest FROM bookings WHERE id = 1", "one column"),
        ("SELECT x'00'", "binary"),
        ("SELECT nope", "no such column"),
        ("SELECT random()", "random"),
        ("SELECT CURRENT_DATE", "CURRENT_DATE is not allowed"),
        ("SELECT date('n' || 'ow')", "date() is not allowed"),
        ("SELECT date('2030-05-01')", "date() is not allowed"),
        ("SELECT time(0)", "time() is not allowed"),
        ("SELECT datetime(0)", "datetime() is not allowed"),
        ("SELECT julianday(0)", "julianday() is not allowed"),
        ("SELECT unixepoch(0)", "unixepoch() is not allowed"),
        ("SELECT strftime('%Y', 0)", "strftime() is not allowed"),
        ("SELECT timediff(0, 0)", "timediff() is not allowed"),
        (
            "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) "
            "SELECT COUNT(*) FROM r",
            "too much work",
        ),
    ],
)
def test_unusable_query_is_a_problem_and_never_a_result(
    database: Path, query: str, problem: str
) -> None:
    results, problems = run_checks(database, [check(query)])
    assert results == []
    assert len(problems) == 1
    assert problems[0].startswith('check "a check": ')
    assert problem in problems[0]


def test_other_checks_still_run_after_a_problem(database: Path) -> None:
    results, problems = run_checks(database, [check("SELECT nope"), check("SELECT 1")])
    assert len(results) == len(problems) == 1


WRITES = [
    "DELETE FROM bookings",
    "UPDATE bookings SET status = 'cancelled'",
    "INSERT INTO hotels VALUES ('H9', 'x', 'y')",
    "DROP TABLE bookings",
]


@pytest.mark.parametrize("query", WRITES)
def test_check_that_tries_to_write_is_rejected(database: Path, query: str) -> None:
    results, problems = run_checks(database, [check(query)])
    assert results == [] and len(problems) == 1
    after, _ = run_checks(
        database, [check("SELECT COUNT(*) FROM bookings WHERE status = 'confirmed'", 2)]
    )
    assert after[0].passed


@pytest.mark.parametrize("query", WRITES)
def test_the_connection_itself_cannot_write(database: Path, query: str) -> None:
    with (
        closing(open_read_only(database)) as connection,
        pytest.raises(sqlite3.OperationalError, match="readonly"),
    ):
        connection.execute(query)


def test_missing_database_is_not_created(tmp_path: Path) -> None:
    with pytest.raises(sqlite3.OperationalError):
        run_checks(tmp_path / "absent.db", [check("SELECT 1")])
    assert list(tmp_path.iterdir()) == []
