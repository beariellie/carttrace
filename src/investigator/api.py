"""HTTP entry point (spec §7). Run with `uvicorn --factory investigator.api:create_app`."""

import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from investigator import __version__
from investigator.analytics.contracts import (
    QueryBudgetError,
    QueryFailedError,
    QueryTimeoutError,
    ResultShapeError,
    WarehouseError,
)
from investigator.catalog import build_catalog
from investigator.config import Settings, build_investigator
from investigator.contracts import (
    Catalog,
    ErrorBody,
    ErrorResponse,
    InvestigationRequest,
    InvestigationResponse,
)
from investigator.graph import Investigator
from investigator.planner import PlannerUnavailableError
from investigator.request_context import configure_logging

MAX_BODY_BYTES = 8 * 1024
# Spec §8: per-process admission limits for the single-worker local app.
MAX_CONCURRENT_INVESTIGATIONS = 2
MAX_STARTS_PER_MINUTE = 6
RATE_WINDOW_S = 60.0
HTTP_ERROR_CODES = {
    404: "not_found",
    405: "method_not_allowed",
    413: "body_too_large",
    429: "rate_limited",
}
# Warehouse failures that block the primary evidence (spec §7). Secondary failures become
# `partial` answers inside the graph and never reach this table.
WAREHOUSE_ERRORS: list[tuple[type[WarehouseError], int, str, str]] = [
    (QueryBudgetError, 503, "budget_exhausted", "The query budget does not allow this request."),
    (QueryTimeoutError, 504, "deadline_exceeded", "The analysis did not finish in time."),
    (QueryFailedError, 503, "warehouse_unavailable", "The data warehouse is unavailable."),
    (ResultShapeError, 503, "warehouse_unavailable", "The data warehouse is unavailable."),
]

logger = logging.getLogger(__name__)


class BodySizeLimit:
    """Rejects a request body once it grows past the limit, before it is parsed."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > self.max_bytes:
                raise HTTPException(413, f"Request body is larger than {self.max_bytes} bytes.")
            return message

        await self.app(scope, limited_receive, send)


class RequestGate:
    """Admits at most N concurrent investigations and M starts per minute, else 429."""

    def __init__(
        self,
        max_concurrent: int = MAX_CONCURRENT_INVESTIGATIONS,
        max_starts_per_minute: int = MAX_STARTS_PER_MINUTE,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_concurrent = max_concurrent
        self._max_starts = max_starts_per_minute
        self._clock = clock
        self._lock = threading.Lock()
        self._active = 0
        self._starts: deque[float] = deque()

    @contextmanager
    def admit(self) -> Iterator[None]:
        with self._lock:
            now = self._clock()
            while self._starts and now - self._starts[0] >= RATE_WINDOW_S:
                self._starts.popleft()
            if self._active >= self._max_concurrent:
                raise HTTPException(429, "Too many investigations are running. Try again shortly.")
            if len(self._starts) >= self._max_starts:
                raise HTTPException(
                    429, "The investigation rate limit was reached. Try again soon."
                )
            self._active += 1
            self._starts.append(now)
        try:
            yield
        finally:
            with self._lock:
                self._active -= 1


def request_id_of(request: Request) -> UUID:
    if not hasattr(request.state, "request_id"):
        request.state.request_id = uuid4()
    return request.state.request_id


def _error(request: Request, status_code: int, code: str, message: str) -> JSONResponse:
    body = ErrorResponse(
        error=ErrorBody(code=code, message=message, request_id=request_id_of(request))
    )
    return JSONResponse(body.model_dump(mode="json"), status_code=status_code)


async def _invalid_request(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    first = exc.errors()[0]
    location = ".".join(str(part) for part in first["loc"])
    return _error(request, 422, "invalid_request", f"{location}: {first['msg']}")


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = HTTP_ERROR_CODES.get(exc.status_code, "http_error")
    return _error(request, exc.status_code, code, str(exc.detail))


async def _warehouse_error(request: Request, exc: Exception) -> JSONResponse:
    logger.warning(
        "warehouse error", extra={"request_id": str(request_id_of(request)), "error": repr(exc)}
    )
    for kind, status_code, code, message in WAREHOUSE_ERRORS:
        if isinstance(exc, kind):
            return _error(request, status_code, code, message)
    return await _unexpected_error(request, exc)


async def _planner_unavailable(request: Request, exc: Exception) -> JSONResponse:
    logger.warning(
        "planner unavailable", extra={"request_id": str(request_id_of(request)), "error": repr(exc)}
    )
    return _error(request, 503, "planner_unavailable", "The planning model is unavailable.")


async def _unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error", extra={"request_id": str(request_id_of(request))})
    return _error(request, 500, "internal_error", "Unexpected server error.")


def create_app(
    investigator: Investigator | None = None, gate: RequestGate | None = None
) -> FastAPI:
    configure_logging()
    investigator = investigator or build_investigator(Settings.from_env())
    gate = gate or RequestGate()
    app = FastAPI(title="carttrace", version=__version__)
    app.add_middleware(BodySizeLimit, max_bytes=MAX_BODY_BYTES)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(WarehouseError, _warehouse_error)
    app.add_exception_handler(PlannerUnavailableError, _planner_unavailable)
    app.add_exception_handler(Exception, _unexpected_error)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        """Liveness only. Never starts a query job or a model call."""
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz() -> dict[str, str]:
        """The configured mode and which backend serves planning and retrieval.

        Says what is configured, so an operator knows what will serve the first answer. It
        never starts a query job, a model call or a database connection.
        """
        return {"status": "ready", "mode": investigator.mode.value, **investigator.backends}

    @app.get("/v1/catalog")
    def catalog() -> Catalog:
        return build_catalog(investigator.mode)

    @app.post("/v1/investigations")
    def investigate(body: InvestigationRequest, request: Request) -> InvestigationResponse:
        with gate.admit():
            return investigator.investigate(body, request_id_of(request))

    return app
