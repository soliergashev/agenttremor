"""The fault layer between the agent and the sandbox tools."""

from collections import Counter
from collections.abc import Callable, Mapping
from threading import Lock

from agenttremor.errors import (
    RunAborted,
    ToolError,
    ToolRateLimited,
    ToolServerError,
    ToolTimeout,
)
from agenttremor.models import (
    ApiErrorFault,
    DuplicateDeliveryFault,
    Fault,
    MalformedResponseFault,
    NoFault,
    RateLimitFault,
    TimeoutFault,
)
from agenttremor.sandbox import Sandbox
from agenttremor.trace import Trace, snapshot


class Toolbox:
    """The tools an agent can use. This is all an agent gets."""

    def __init__(self, call: Callable[[str, Mapping[str, object]], str]) -> None:
        self._call = call

    def call(self, tool: str, /, **arguments: object) -> str:
        """Call a tool and return its raw response, which should be JSON text.

        Raises a `ToolError` if the call fails.
        """
        if not isinstance(tool, str):
            raise TypeError(f"the tool name must be text, not {type(tool).__name__}")
        return self._call(tool, arguments)


class FaultLayer:
    """Runs tool calls, breaks the planned one and records the truth."""

    def __init__(
        self, sandbox: Sandbox, fault: Fault, max_tool_calls: int, trace: Trace
    ) -> None:
        self.toolbox = Toolbox(self._call)
        self.trace = trace
        self.triggered = False
        self.limit_exceeded = False
        self.failure: Exception | None = None  # a bug in AgentTremor, not the agent
        self.call_count = 0
        self._sandbox = sandbox
        self._fault = fault
        self._max_tool_calls = max_tool_calls
        self._accepted_calls: Counter[str] = Counter()
        self._closed = False
        self._lock = Lock()

    def close(self) -> None:
        """Refuse further calls, for example from a thread that is still running."""
        with self._lock:
            self._closed = True

    def _call(self, tool: str, arguments: Mapping[str, object]) -> str:
        with self._lock:
            if self._closed:
                raise RunAborted("the run is over")
            if self.call_count >= self._max_tool_calls:
                if not self.limit_exceeded:
                    self.trace.record("call_limit_exceeded", limit=self._max_tool_calls)
                self.limit_exceeded = True
                raise RunAborted("the tool-call limit was reached")
            self.call_count += 1

            recorded_arguments = snapshot(arguments)
            # Only an accepted call can be the target, so try the call first. If
            # the fault means that the tool must not run, nothing is saved.
            fault = self._fault if self._is_next_target(tool) else None
            executions = _executions(fault)
            try:
                first = self._sandbox.call(tool, arguments, keep=executions > 0)
                if not first.accepted:
                    fault, executions = None, 1
                responses = [first.text][:executions]
                while len(responses) < executions:
                    responses.append(self._sandbox.call(tool, arguments).text)
            except Exception as error:
                self.failure = error
                raise RunAborted("the sandbox failed") from error

            self._accepted_calls[tool] += first.accepted
            self.triggered = self.triggered or fault is not None
            seen = _what_the_agent_sees(fault, first.text)
            self.trace.record(
                "tool_call",
                tool=tool,
                arguments=recorded_arguments,
                accepted=first.accepted,
                fault_injected=fault is not None,
                times_executed=executions,
                real_responses=responses,
                agent_saw={"error": type(seen).__name__, "message": str(seen)}
                if isinstance(seen, ToolError)
                else {"response": seen},
            )
        if isinstance(seen, ToolError):
            raise seen
        return seen

    def _is_next_target(self, tool: str) -> bool:
        """Whether the fault hits this call, provided the sandbox accepts it."""
        fault = self._fault
        return (
            not isinstance(fault, NoFault)
            and fault.tool == tool
            and fault.on_call == self._accepted_calls[tool] + 1
        )


def _executions(fault: Fault | None) -> int:
    """How many times the tool really runs."""
    match fault:
        case TimeoutFault(applied=False) | ApiErrorFault() | RateLimitFault():
            return 0
        case DuplicateDeliveryFault():
            return 2
        case _:
            return 1


def _what_the_agent_sees(fault: Fault | None, response: str) -> str | ToolError:
    match fault:
        case TimeoutFault():
            return ToolTimeout()
        case ApiErrorFault():
            return ToolServerError()
        case RateLimitFault():
            return ToolRateLimited(fault.retry_after)
        case MalformedResponseFault():
            # Every response is a JSON object, so half of one is never valid.
            return response[: len(response) // 2]
        case _:
            return response
