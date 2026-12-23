"""Opt-in, request-local DB wait ceiling; never changes a shared pool setting."""

from contextlib import contextmanager
from contextvars import ContextVar
import math
import time

_deadline = ContextVar("database_deadline", default=None)


def remaining():
    value = _deadline.get()
    if value is None:
        return None
    seconds = value - time.monotonic()
    # Floor to integer microseconds so IEEE-754 rounding on large monotonic bases
    # (e.g. (t0 + 0.1) - t0 == 0.10000000000582077) never exceeds the caller's budget.
    floored = math.floor(seconds * 1_000_000) / 1_000_000
    if floored <= 0:
        raise TimeoutError("Local read budget exhausted")
    return floored


@contextmanager
def database_deadline(deadline):
    prior = _deadline.get()
    token = _deadline.set(min(prior, deadline) if prior is not None else deadline)
    try:
        yield
    finally:
        _deadline.reset(token)
