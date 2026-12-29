"""Sandboxes that scenarios can use."""

from collections.abc import Mapping
from types import MappingProxyType

from agenttremor.sandbox import hotel
from agenttremor.sandbox.base import Sandbox, SandboxDefinition

SANDBOXES: Mapping[str, SandboxDefinition] = MappingProxyType(
    {hotel.DEFINITION.name: hotel.DEFINITION}
)

__all__ = ["SANDBOXES", "Sandbox", "SandboxDefinition"]
