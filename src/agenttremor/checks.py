"""Validate check queries, and run them on a finished sandbox, read-only."""

import math
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from pathlib import Path

from agenttremor.models import Check, CheckResult, TableRows

_READ_ACTIONS = frozenset(
    {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    }
)

# Their results depend on chance, the clock or the time zone. SQLite reports them
# by name, however they are written, so no argument needs to be judged.
_RANDOM_FUNCTIONS = frozenset({"random", "randomblob"})
_TIME_FUNCTIONS = frozenset(
    {
        "current_date",
        "current_time",
        "current_timestamp",
        "date",
        "datetime",
        "julianday",
        "strftime",
        "time",
        "timediff",
        "unixepoch",
    }
)

# Stops queries that never end. It counts work, not time, so the outcome is the
# same on every computer.
_STEPS_PER_TICK = 100_000
_MAX_TICKS = 300

# How many final rows of each table to record.
_MAX_ROWS = 100


def query_problem(query: str, schema: str) -> str | None:
    """Explain why a check query is unusable, or return None if it is fine.

    The query is compiled against empty tables but never run.
    """
    query = query.strip().removesuffix(";")
    reasons: list[str] = []
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.executescript(schema)
        connection.set_authorizer(_repeatable_reads_only(reasons))
        try:
            # The query must be one complete statement by itself...
            connection.execute(f"EXPLAIN {query}")
            # ...and a plain SELECT. LIMIT 0 gives the columns without any work.
            cursor = connection.execute(f"SELECT * FROM (\n{query}\n) LIMIT 0")
        except (sqlite3.Error, sqlite3.Warning, ValueError) as error:
            return reasons[0] if reasons else f"invalid read-only SQL query: {error}"
        columns = len(cursor.description)
    if columns != 1:
        return f"the query must return exactly one column, not {columns}"
    return None


def open_read_only(database: Path) -> sqlite3.Connection:
    """Open an existing database so that SQLite itself refuses every write."""
    return sqlite3.connect(f"{database.absolute().as_uri()}?mode=ro", uri=True)


def run_checks(
    database: Path, checks: Sequence[Check]
) -> tuple[list[CheckResult], list[str]]:
    """Run every check and return the results and the problems.

    A problem means that a query gave no usable answer, for example because it
    returned no row. It is neither a pass nor a fail.
    """
    results = []
    problems = []
    for check in checks:
        with closing(open_read_only(database)) as connection:
            try:
                actual = _single_value(connection, check.query)
            except _UnusableQuery as error:
                problems.append(f'check "{check.name}": {error}')
                continue
        results.append(
            CheckResult(
                name=check.name,
                kind=check.kind,
                passed=actual == check.expect,
                expected=check.expect,
                actual=actual,
            )
        )
    return results, problems


def read_final_rows(database: Path) -> list[TableRows]:
    """Read every table for the record. The same data always gives the same rows."""
    with closing(open_read_only(database)) as connection:
        names = connection.execute(
            "SELECT name FROM sqlite_master"
            " WHERE type = 'table' AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'"
            " ORDER BY name"
        ).fetchall()
        return [_read_table(connection, name) for (name,) in names]


def _read_table(connection: sqlite3.Connection, name: str) -> TableRows:
    table = '"' + name.replace('"', '""') + '"'
    (total,) = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    description = connection.execute(f"SELECT * FROM {table} LIMIT 0").description
    # Sort by every column, so the order never depends on how SQLite stores rows.
    order = ", ".join(str(number + 1) for number in range(len(description)))
    rows = connection.execute(
        f"SELECT * FROM {table} ORDER BY {order} LIMIT {_MAX_ROWS}"
    )
    return TableRows(
        name=name,
        columns=[column[0] for column in description],
        rows=[[_json_value(value) for value in row] for row in rows],
        total_rows=total,
    )


def _json_value(
    value: int | float | str | bytes | None,
) -> int | float | str | None:
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


class _UnusableQuery(Exception):
    pass


def _single_value(
    connection: sqlite3.Connection, query: str
) -> int | float | str | None:
    reasons: list[str] = []  # why a query was stopped from inside SQLite
    ticks = 0

    def count_work() -> bool:
        nonlocal ticks
        ticks += 1
        if ticks > _MAX_TICKS:
            reasons.append("the query needs too much work and may never end")
        return ticks > _MAX_TICKS

    connection.set_authorizer(_repeatable_reads_only(reasons))
    connection.set_progress_handler(count_work, _STEPS_PER_TICK)
    try:
        rows = connection.execute(query).fetchmany(2)
    except (sqlite3.Error, sqlite3.Warning, ValueError) as error:
        raise _UnusableQuery(reasons[0] if reasons else str(error)) from error
    if not rows:
        raise _UnusableQuery("the query returned no rows, expected exactly one")
    if len(rows) > 1:
        raise _UnusableQuery("the query returned more than one row")
    if len(rows[0]) != 1:
        raise _UnusableQuery("the query must return exactly one column")
    value = rows[0][0]
    if value is None or isinstance(value, int | float | str):
        return value
    raise _UnusableQuery("the query returned binary data")


def _repeatable_reads_only(reasons: list[str]) -> Callable[..., int]:
    """Allow only reading, without functions whose result can change.

    When it refuses a function, it adds an explanation to `reasons`.
    """

    def authorize(action: int, _: str | None, name: str | None, *__: object) -> int:
        if action not in _READ_ACTIONS:
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION:
            if name in _RANDOM_FUNCTIONS:
                reasons.append(f"non-deterministic SQL: {name}() is not allowed")
                return sqlite3.SQLITE_DENY
            if name in _TIME_FUNCTIONS:
                shown = name.upper() if name.startswith("current") else f"{name}()"
                reasons.append(
                    f"non-deterministic SQL: {shown} is not allowed, because date "
                    "and time functions can depend on the clock or the time zone. "
                    "Compare dates as text instead, such as check_in >= '2030-05-01'"
                )
                return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    return authorize
