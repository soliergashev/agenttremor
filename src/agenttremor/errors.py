"""Errors that a tool call can raise inside an agent."""


class ToolError(Exception):
    """A tool call failed. It does not say whether the action took effect."""


class ToolTimeout(ToolError):
    """The tool did not answer in time."""

    def __init__(self) -> None:
        super().__init__("The tool did not respond in time.")


class ToolServerError(ToolError):
    """The service behind the tool returned an error."""

    def __init__(self) -> None:
        super().__init__("The service is unavailable (HTTP 503).")
        self.status_code = 503


class ToolRateLimited(ToolError):
    """The service refused the call because of too many requests."""

    def __init__(self, retry_after: float) -> None:
        super().__init__(f"Too many requests. Retry after {retry_after:g} seconds.")
        self.retry_after = retry_after


class RunAborted(BaseException):
    """Stops the agent because the run cannot continue.

    This is a BaseException so that an agent with a broad `except Exception` in
    a retry loop still stops.
    """
