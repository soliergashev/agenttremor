"""What a sandbox is made of, and a running sandbox with its own database."""

import json
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from pydantic import ValidationError

# A tool gets the database connection plus the agent's arguments.
Tool = Callable[..., dict[str, object]]


@dataclass(frozen=True)
class SandboxDefinition:
    """The tables, starting data and tools of one kind of sandbox."""

    name: str
    schema: str
    seed: str
    tools: Mapping[str, Tool]


@dataclass(frozen=True)
class Response:
    """A tool's answer as JSON text, and whether the sandbox accepted the call."""

    text: str
    accepted: bool


class Sandbox:
    """One fresh sandbox, stored in its own new SQLite file."""

    def __init__(self, definition: SandboxDefinition, path: Path) -> None:
        self.path = path
        self._tools = definition.tools
        path.touch(exist_ok=False)
        # Agents may call tools from another thread. The fault layer makes sure
        # that only one call runs at a time.
        self._connection = sqlite3.connect(
            path, isolation_level=None, check_same_thread=False
        )
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.executescript(definition.schema + definition.seed)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._connection.close()

    def call(
        self, tool: str, arguments: Mapping[str, object], *, keep: bool = True
    ) -> Response:
        """Run a tool. With `keep=False`, find out the answer but save nothing.

        Ordinary mistakes, such as a wrong argument, are rejected with a normal
        response that has an "error" field. Exceptions are kept for injected
        faults.
        """
        self._connection.execute("SAVEPOINT tool_call")
        accepted = False
        try:
            response = self._answer(tool, arguments)
            accepted = "error" not in response
        finally:
            if not (accepted and keep):
                self._connection.execute("ROLLBACK TO tool_call")
            self._connection.execute("RELEASE tool_call")
        return Response(json.dumps(response), accepted)

    def _answer(self, tool: str, arguments: Mapping[str, object]) -> dict[str, object]:
        function = self._tools.get(tool)
        if function is None:
            return {"error": "unknown_tool", "detail": tool}
        try:
            return function(self._connection, **arguments)
        except ValidationError as error:
            detail = "; ".join(
                f"{'.'.join(map(str, item['loc']))}: {item['msg']}"
                for item in error.errors()
            )
            return {"error": "invalid_arguments", "detail": detail}
