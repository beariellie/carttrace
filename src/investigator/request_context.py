"""One request's deadline and ID, visible to every adapter the request reaches.

Spec §8 gives a request 57 seconds for external work. The warehouse already reads that
deadline from its QueryBudget; the model, embedding and database calls had fixed limits of
their own, so a cold model load, a slow vector search and two decisions could together run
past it. Each adapter now asks `cap()` for its timeout: the smaller of its own limit and
the time this request has left, minus what later stages need.

The request ID travels the same way, so every log line of one request can be found together.
Context variables are per thread and per task, so concurrent requests never share them.
"""

import json
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_remaining: ContextVar[Callable[[], float] | None] = ContextVar("remaining", default=None)
_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

# What a later stage needs once an earlier one finishes. The overview is one dry run and one
# query (3-5 s measured live); a breakdown is the same again.
OVERVIEW_RESERVE_S = 10.0
BREAKDOWN_RESERVE_S = 8.0


@contextmanager
def request_scope(request_id: str, remaining: Callable[[], float]) -> Iterator[None]:
    """Bind the deadline (seconds left) and the request ID for the code inside the block."""
    tokens = (_remaining.set(remaining), _request_id.set(request_id))
    try:
        yield
    finally:
        _remaining.reset(tokens[0])
        _request_id.reset(tokens[1])


def remaining_s() -> float | None:
    """Seconds this request has left, or None outside a request (scripts, tests)."""
    remaining = _remaining.get()
    return None if remaining is None else remaining()


def cap(timeout_s: float, reserve_s: float = 0.0) -> float:
    """The timeout an external call may use. Zero or less means: do not start it."""
    left = remaining_s()
    return timeout_s if left is None else min(timeout_s, left - reserve_s)


def current_request_id() -> str | None:
    return _request_id.get()


# Standard LogRecord attributes; anything else on a record came from `extra=`.
_STANDARD = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime", "request_id"}


class JsonFormatter(logging.Formatter):
    """One JSON object per line, with the request ID and every `extra=` field."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None) or current_request_id(),
        }
        entry |= {key: value for key, value in record.__dict__.items() if key not in _STANDARD}
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def configure_logging(level: int = logging.INFO) -> None:
    """Send the app's logs to stderr as JSON lines, once. Request text is never logged."""
    logger = logging.getLogger("investigator")
    if any(isinstance(handler.formatter, JsonFormatter) for handler in logger.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(level)
