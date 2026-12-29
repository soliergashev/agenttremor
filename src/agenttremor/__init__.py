"""AgentTremor: break an agent's tools, then check what really happened."""

from importlib.metadata import version

from agenttremor.models import AgentReport

__version__ = version("agenttremor")

__all__ = ["AgentReport", "__version__"]
