"""Setup for all tests."""

import signal
from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def normal_ctrl_c() -> Iterator[None]:
    """Shells make background jobs ignore Ctrl+C, and child programs inherit that.

    The tests should give the same results there.
    """
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, before)
