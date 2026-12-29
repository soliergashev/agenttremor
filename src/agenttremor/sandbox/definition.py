"""The fixed facts about a sandbox that scenario validation needs."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SandboxDefinition:
    name: str
    schema: str
    tools: frozenset[str]
