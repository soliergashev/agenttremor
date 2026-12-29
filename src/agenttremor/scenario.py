"""Load scenario files and explain clearly what is wrong with invalid ones."""

from collections.abc import Iterator, Sequence
from pathlib import Path

import yaml
from pydantic import ValidationError
from pydantic_core import ErrorDetails

from agenttremor.checks import query_problem
from agenttremor.models import NoFault, Scenario
from agenttremor.sandbox import SANDBOXES

FieldPath = tuple[str | int, ...]
Problem = tuple[FieldPath, str]


class ScenarioError(Exception):
    """The scenario file cannot be used. The message names each bad field."""


def load_scenario(path: Path) -> Scenario:
    """Read and fully validate a scenario file, or raise `ScenarioError`."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise _error(path, [((), f"cannot read file: {error.strerror}")]) from error
    except UnicodeDecodeError as error:
        raise _error(path, [((), "file is not valid UTF-8 text")]) from error

    try:
        # safe_load silently keeps the last of two equal fields, so look first.
        root = yaml.compose(text, Loader=yaml.SafeLoader)
        duplicates = list(_duplicate_fields(root, (), set())) if root else []
        data: object = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError, RecursionError) as error:
        raise _error(path, [((), f"invalid YAML: {error}")]) from error
    if duplicates:
        raise _error(path, duplicates)
    if not isinstance(data, dict):
        raise _error(path, [((), "the file must contain named fields")])

    try:
        scenario = Scenario.model_validate(data)
    except ValidationError as error:
        problems = [_describe(data, detail) for detail in error.errors()]
        raise _error(path, problems) from error

    problems = list(_find_problems(scenario))
    if problems:
        raise _error(path, problems)
    return scenario


def _error(path: Path, problems: Sequence[Problem]) -> ScenarioError:
    lines = []
    for field, message in problems:
        name = _format_field(field)
        lines.append(f"{path}: {name}: {message}" if name else f"{path}: {message}")
    return ScenarioError("\n".join(lines))


def _format_field(field: FieldPath) -> str:
    """Turn ("faults", 2, "tool") into "faults[2].tool"."""
    parts = [f"[{part}]" if isinstance(part, int) else f".{part}" for part in field]
    return "".join(parts).removeprefix(".")


def _duplicate_fields(
    node: yaml.Node, field: FieldPath, seen: set[int]
) -> Iterator[Problem]:
    if id(node) in seen:  # YAML aliases can repeat a node or form a loop
        return
    seen.add(id(node))
    if isinstance(node, yaml.SequenceNode):
        for index, item in enumerate(node.value):
            yield from _duplicate_fields(item, (*field, index), seen)
    elif isinstance(node, yaml.MappingNode):
        names: set[str] = set()
        for key, value in node.value:
            name = str(key.value)
            if name in names:
                line = key.start_mark.line + 1
                yield (*field, name), f"duplicate field on line {line}"
            names.add(name)
            yield from _duplicate_fields(value, (*field, name), seen)


def _describe(data: object, detail: ErrorDetails) -> Problem:
    """Convert a Pydantic error into a field in the file and a plain message."""
    kind = detail["type"]
    # Pydantic adds internal steps, such as the fault type, to the location.
    # Keep only the steps that really exist in the file.
    field: list[str | int] = []
    node = data
    for part in detail["loc"]:
        if (isinstance(node, dict) and part in node) or (
            isinstance(node, list) and isinstance(part, int) and part < len(node)
        ):
            field.append(part)
            node = node[part]  # type: ignore[index]
    if kind == "missing":
        return (*field, detail["loc"][-1]), "field required"
    if kind == "union_tag_not_found":
        return (*field, "type"), "field required"
    if kind == "union_tag_invalid":
        expected = detail["ctx"]["expected_tags"]
        return (*field, "type"), f"unknown fault type, expected one of {expected}"
    if kind == "extra_forbidden":
        return tuple(field), "unknown field"
    return tuple(field), detail["msg"].removeprefix("Value error, ")


def _find_problems(scenario: Scenario) -> Iterator[Problem]:
    """Check the rules that involve several fields or the chosen sandbox."""
    seen: set[str] = set()
    for index, fault in enumerate(scenario.faults):
        if fault.id in seen:
            yield ("faults", index, "id"), f'duplicate fault id "{fault.id}"'
        seen.add(fault.id)

        if not isinstance(fault, NoFault) and fault.on_call > scenario.max_tool_calls:
            message = (
                f"{fault.on_call} is greater than max_tool_calls "
                f"({scenario.max_tool_calls}), so the fault could never trigger"
            )
            yield ("faults", index, "on_call"), message

    names: set[str] = set()
    for index, check in enumerate(scenario.checks):
        if check.name in names:
            yield ("checks", index, "name"), f'duplicate check name "{check.name}"'
        names.add(check.name)

    if all(check.kind != "goal" for check in scenario.checks):
        yield ("checks",), "at least one goal check is required"

    sandbox = SANDBOXES.get(scenario.sandbox)
    if sandbox is None:
        known = ", ".join(sorted(SANDBOXES))
        message = f'unknown sandbox "{scenario.sandbox}", expected one of: {known}'
        yield ("sandbox",), message
        return

    for index, fault in enumerate(scenario.faults):
        if not isinstance(fault, NoFault) and fault.tool not in sandbox.tools:
            known = ", ".join(sorted(sandbox.tools))
            message = f'unknown tool "{fault.tool}", expected one of: {known}'
            yield ("faults", index, "tool"), message

    for index, check in enumerate(scenario.checks):
        problem = query_problem(check.query, sandbox.schema)
        if problem:
            yield ("checks", index, "query"), problem
