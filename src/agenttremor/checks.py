"""Validate check queries, and run them on a finished sandbox, read-only."""

import re
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from pathlib import Path

from agenttremor.models import Check, CheckResult

_READ_ACTIONS = frozenset(
    {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    }
)

# SQLite reports these by name, however they are written in the query.
_CHANGING_FUNCTIONS = frozenset(
    {"random", "randomblob", "current_date", "current_time", "current_timestamp"}
)

# Date functions, with the position of their first time value. Without a time
# value, SQLite uses the current time.
_TIME_VALUE_POSITION = {
    "date": 0,
    "time": 0,
    "datetime": 0,
    "julianday": 0,
    "unixepoch": 0,
    "strftime": 1,
    "timediff": 0,
}

_TIME_ZONE_WORDS = ("localtime", "utc")
_SUBSECOND_WORDS = ("subsec", "subsecond")

# Stops queries that never end. It counts work, not time, so the outcome is the
# same on every computer.
_STEPS_PER_TICK = 100_000
_MAX_TICKS = 300

_TOKEN = re.compile(
    r"""
    (?P<skip>\s+ | --[^\n]* | /\*.*?(?:\*/|\Z))
    | (?P<quoted>'(?:[^']|'')*' | "(?:[^"]|"")*" | `[^`]*` | \[[^\]]*\])
    | (?P<word>\w+)
    | (?P<symbol>.)
    """,
    re.VERBOSE | re.DOTALL,
)

SqlValue = int | float | str | bytes | None
Token = tuple[str, str]  # kind and lower-case text, without quotes


def query_problem(query: str, schema: str) -> str | None:
    """Explain why a check query is unusable, or return None if it is fine.

    The query is compiled against empty tables but never run.
    """
    query = query.strip().removesuffix(";")
    clock_use = _clock_use(query)
    if clock_use:
        return _non_deterministic(clock_use)

    changing: list[str] = []
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.executescript(schema)
        connection.set_authorizer(_read_only_authorizer(changing))
        try:
            # The query must be one complete statement by itself...
            connection.execute(f"EXPLAIN {query}")
            # ...and a plain SELECT. LIMIT 0 gives the columns without any work.
            cursor = connection.execute(f"SELECT * FROM (\n{query}\n) LIMIT 0")
        except (sqlite3.Error, sqlite3.Warning, ValueError) as error:
            return f"invalid read-only SQL query: {error}"
        columns = len(cursor.description)
    if changing:
        return _non_deterministic(f"{changing[0]} is not allowed")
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

    with closing(sqlite3.connect(":memory:")) as clean:
        for name in _TIME_VALUE_POSITION:
            count = 2 if name == "timediff" else -1
            guarded = _guarded_date_function(name, clean, reasons)
            connection.create_function(name, count, guarded)
        changing: list[str] = []
        connection.set_authorizer(_read_only_authorizer(changing))
        connection.set_progress_handler(count_work, _STEPS_PER_TICK)
        try:
            cursor = connection.execute(query)
            rows = cursor.fetchmany(2)
        except (sqlite3.Error, sqlite3.Warning, ValueError) as error:
            raise _UnusableQuery(reasons[0] if reasons else str(error)) from error
    if changing:
        raise _UnusableQuery(_non_deterministic(f"{changing[0]} is not allowed"))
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


def _guarded_date_function(
    name: str, clean: sqlite3.Connection, reasons: list[str]
) -> Callable[..., SqlValue]:
    """Wrap a SQLite date function so that it cannot read the clock.

    This sees the real arguments, so it also stops a 'now' that was built while
    the query runs.
    """
    position = _TIME_VALUE_POSITION[name]

    def call(*arguments: SqlValue) -> SqlValue:
        words = [
            argument.decode(errors="replace").lower()
            if isinstance(argument, bytes)
            else str(argument).lower()
            for argument in arguments
        ]
        reason = None
        if (
            "now" in words
            or len(words) <= position
            or (len(words) == position + 1 and words[position] in _SUBSECOND_WORDS)
        ):
            reason = f"{name}() reads the current time"
        elif any(word in _TIME_ZONE_WORDS for word in words):
            reason = f"{name}() depends on the time zone of the computer"
        if reason:
            reasons.append(_non_deterministic(reason))
            raise ValueError(reason)
        marks = ", ".join("?" * len(arguments))
        row = clean.execute(f"SELECT {name}({marks})", arguments).fetchone()
        value: SqlValue = row[0]
        return value

    return call


def _read_only_authorizer(changing: list[str]) -> Callable[..., int]:
    """Allow only reading, and note functions whose result changes."""

    def authorize(action: int, _: str | None, name: str | None, *__: object) -> int:
        if action not in _READ_ACTIONS:
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION and name in _CHANGING_FUNCTIONS:
            changing.append(name)
        return sqlite3.SQLITE_OK

    return authorize


def _non_deterministic(reason: str) -> str:
    return f"non-deterministic SQL: {reason}, because results must be repeatable"


def _clock_use(query: str) -> str | None:
    """Find date functions that depend on the clock or the time zone.

    SQLite does not say which arguments a function gets, so this reads the text.
    A query that uses a date function must not contain the text 'now' anywhere,
    since the value could reach the function indirectly. A 'now' that is built
    while the query runs, such as 'n' || 'ow', is stopped by `run_checks`.
    """
    tokens = list(_tokens(query))
    uses_date_function = False
    for index, (kind, name) in enumerate(tokens[:-1]):
        if kind == "symbol" or name not in _TIME_VALUE_POSITION:
            continue
        if tokens[index + 1] != ("symbol", "("):
            continue
        uses_date_function = True
        arguments = _arguments(tokens, index + 2)
        position = _TIME_VALUE_POSITION[name]
        if len(arguments) <= position:
            return f"{name}() without a time value reads the current time"
        if arguments[position] in [[("quoted", word)] for word in _SUBSECOND_WORDS]:
            return f"{name}() with only 'subsec' reads the current time"
    if uses_date_function and ("quoted", "now") in tokens:
        return "'now' reads the current time"
    for word in _TIME_ZONE_WORDS:
        if uses_date_function and ("quoted", word) in tokens:
            return f"'{word}' depends on the time zone of the computer"
    return None


def _tokens(query: str) -> Iterator[Token]:
    for match in _TOKEN.finditer(query):
        kind = match.lastgroup
        if kind == "quoted":
            yield kind, match.group()[1:-1].lower()
        elif kind is not None and kind != "skip":
            yield kind, match.group().lower()


def _arguments(tokens: list[Token], start: int) -> list[list[Token]]:
    """Split the tokens after an opening bracket into function arguments."""
    arguments: list[list[Token]] = [[]]
    depth = 0
    for token in tokens[start:]:
        if token == ("symbol", ")"):
            if depth == 0:
                break
            depth -= 1
        elif token == ("symbol", "("):
            depth += 1
        elif token == ("symbol", ",") and depth == 0:
            arguments.append([])
            continue
        arguments[-1].append(token)
    return arguments if arguments != [[]] else []
