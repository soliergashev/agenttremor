"""Validate check queries. Running them on a sandbox is not built yet."""

import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing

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

_TOKEN = re.compile(
    r"""
    (?P<skip>\s+ | --[^\n]* | /\*.*?(?:\*/|\Z))
    | (?P<quoted>'(?:[^']|'')*' | "(?:[^"]|"")*" | `[^`]*` | \[[^\]]*\])
    | (?P<word>\w+)
    | (?P<symbol>.)
    """,
    re.VERBOSE | re.DOTALL,
)

Token = tuple[str, str]  # kind and lower-case text, without quotes


def query_problem(query: str, schema: str) -> str | None:
    """Explain why a check query is unusable, or return None if it is fine.

    The query is compiled against empty tables but never run.
    """
    query = query.strip().removesuffix(";")
    current_time = _current_time_use(query)
    if current_time:
        return _non_deterministic(current_time)

    changing: list[str] = []

    def authorize(action: int, _: str | None, name: str | None, *__: object) -> int:
        if action not in _READ_ACTIONS:
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION and name in _CHANGING_FUNCTIONS:
            changing.append(name)
        return sqlite3.SQLITE_OK

    with closing(sqlite3.connect(":memory:")) as connection:
        connection.executescript(schema)
        connection.set_authorizer(authorize)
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


def _non_deterministic(reason: str) -> str:
    return f"non-deterministic SQL: {reason}, because results must be repeatable"


def _current_time_use(query: str) -> str | None:
    """Find date functions that read the clock.

    SQLite does not say which arguments a function gets, so this reads the text.
    A query that uses a date function must not contain the text 'now' anywhere,
    since the value could reach the function indirectly. A 'now' that is built
    while the query runs, such as 'n' || 'ow', cannot be seen here.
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
        if arguments[position] in ([("quoted", "subsec")], [("quoted", "subsecond")]):
            return f"{name}() with only 'subsec' reads the current time"
    if uses_date_function and ("quoted", "now") in tokens:
        return "'now' reads the current time"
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
