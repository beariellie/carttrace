"""HTTP entry point (spec §7). Run with `uvicorn --factory investigator.api:create_app`."""

import logging
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from investigator import __version__
from investigator.config import Settings, build_investigator
from investigator.contracts import (
    ErrorBody,
    ErrorResponse,
    InvestigationRequest,
    InvestigationResponse,
)
from investigator.graph import Investigator

MAX_BODY_BYTES = 8 * 1024
HTTP_ERROR_CODES = {
    404: "not_found",
    405: "method_not_allowed",
    413: "body_too_large",
}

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


async def _unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error", extra={"request_id": str(request_id_of(request))})
    return _error(request, 500, "internal_error", "Unexpected server error.")


def create_app(investigator: Investigator | None = None) -> FastAPI:
    investigator = investigator or build_investigator(Settings.from_env())
    app = FastAPI(title="carttrace", version=__version__)
    app.add_middleware(BodySizeLimit, max_bytes=MAX_BODY_BYTES)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(Exception, _unexpected_error)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        """Liveness only. Never starts a query job or a model call."""
        return {"status": "ok"}

    @app.post("/v1/investigations")
    def investigate(body: InvestigationRequest, request: Request) -> InvestigationResponse:
        return investigator.investigate(body, request_id_of(request))

    return app
