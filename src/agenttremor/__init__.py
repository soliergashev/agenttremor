"""AgentTremor: break an agent's tools, then check what really happened."""

from importlib.metadata import version

from agenttremor.errors import (
    ToolError,
    ToolRateLimited,
    ToolServerError,
    ToolTimeout,
)
from agenttremor.faults import Toolbox
from agenttremor.models import AgentReport

__version__ = version("agenttremor")

__all__ = [
    "AgentReport",
    "ToolError",
    "ToolRateLimited",
    "ToolServerError",
    "ToolTimeout",
    "Toolbox",
    "__version__",
]
