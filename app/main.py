"""String Analysis API — FastAPI application.

Structure of this module:
- request/response models (the public JSON contract)
- ``create_app`` factory: builds the app with explicit config wiring, which
  keeps every behaviour testable (tests construct apps with small settings)
- route handlers, the input-size guard, and the error-envelope handlers

Run locally:  uvicorn app.main:app --reload
Run in prod:  uvicorn app.main:app --host 0.0.0.0 --port 8000  (see Dockerfile)
"""

import logging
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.analysis import ANALYSIS_DESCRIPTIONS, build_analyses
from app.config import Settings, get_settings
from app.errors import ApiError, ErrorCode, error_response

VERSION = "1.0.0"
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

logger = logging.getLogger("string_analysis")


# ---------------------------------------------------------------------------
# Public JSON contract
# ---------------------------------------------------------------------------


class AnalyzeRequest(BaseModel):
    """POST body: the string to analyse."""

    text: str = Field(..., description="The string to analyse.")


class ResponseMeta(BaseModel):
    processing_ms: float = Field(description="Server-side analysis time in milliseconds.")
    input_chars: int = Field(description="Length of the accepted input, in characters.")


class AnalyzeResponse(BaseModel):
    analyses: list[str] = Field(description="Analyses that were run, in request order.")
    results: dict[str, Any] = Field(description="Results keyed by analysis name.")
    meta: ResponseMeta


class HealthResponse(BaseModel):
    status: str
    version: str
    max_input_chars: int
    analyses: list[str]


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: Any = None


class ErrorResponse(BaseModel):
    """The single error shape (documented so /docs shows it too)."""

    error: ErrorDetail


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI app. Config is injected, never read globally, so
    tests can run the same code with e.g. a 50-character limit."""
    settings = settings or get_settings()
    analyses = build_analyses(settings)
    available = sorted(ANALYSIS_DESCRIPTIONS)

    _configure_logging(settings.log_level)

    app = FastAPI(
        title="String Analysis API",
        version=VERSION,
        description=(
            "Analyses a submitted string and returns the selected analyses as JSON. "
            f"Maximum input size: {settings.max_input_chars} characters (HTTP 413 when exceeded)."
        ),
    )

    _register_error_handlers(app)
    _register_size_guard(app, settings)

    @app.post(
        "/analyze",
        response_model=AnalyzeResponse,
        responses={
            413: {
                "model": ErrorResponse,
                "description": "Input exceeds the documented maximum size.",
            },
            422: {
                "model": ErrorResponse,
                "description": "Invalid or missing body/query parameters.",
            },
        },
        summary="Analyse a string",
    )
    async def analyze(
        body: AnalyzeRequest,
        analyses_param: str = Query(
            ...,
            alias="analyses",
            description=(
                "Comma-separated list of analyses to run. Valid values: "
                + ", ".join(available)
                + "."
            ),
            examples=["word_count,top_words"],
        ),
    ) -> AnalyzeResponse:
        if len(body.text) > settings.max_input_chars:
            raise ApiError(
                413,
                ErrorCode.INPUT_TOO_LARGE,
                f"input exceeds the maximum of {settings.max_input_chars} characters",
                details={
                    "max_input_chars": settings.max_input_chars,
                    "received_chars": len(body.text),
                },
            )

        requested = _parse_requested_analyses(analyses_param, available)

        started = time.perf_counter()
        results = {name: analyses[name](body.text) for name in requested}
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)

        # Log metadata only — never the user's text (privacy by default).
        logger.info(
            "analyze ok chars=%d analyses=%s processing_ms=%.2f",
            len(body.text),
            ",".join(requested),
            elapsed_ms,
        )
        return AnalyzeResponse(
            analyses=requested,
            results=results,
            meta=ResponseMeta(processing_ms=elapsed_ms, input_chars=len(body.text)),
        )

    @app.get("/health", response_model=HealthResponse, summary="Liveness/readiness probe")
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            version=VERSION,
            max_input_chars=settings.max_input_chars,
            analyses=available,
        )

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        """Serve the single-page UI for non-developer users."""
        return FileResponse(STATIC_DIR / "index.html")

    return app


def _parse_requested_analyses(raw: str, available: list[str]) -> list[str]:
    """Validate the comma-separated ``analyses`` query parameter.

    Rules (all documented in the README): at least one analysis; unknown names
    are rejected with the valid list attached; duplicates are collapsed, order
    preserved; names are case-insensitive.
    """
    names = [part.strip().lower() for part in raw.split(",") if part.strip()]
    if not names:
        raise ApiError(
            422,
            ErrorCode.VALIDATION_ERROR,
            "no analyses requested; provide at least one via the 'analyses' query parameter",
            details={"valid_analyses": available},
        )
    unknown = [name for name in names if name not in available]
    if unknown:
        raise ApiError(
            422,
            ErrorCode.VALIDATION_ERROR,
            f"unknown analyses: {', '.join(unknown)}",
            details={"valid_analyses": available, "unknown": unknown},
        )
    return list(dict.fromkeys(names))


def _register_size_guard(app: FastAPI, settings: Settings) -> None:
    """Cheap first line of defence for the input-size limit.

    Rejects requests whose declared Content-Length exceeds the byte bound
    *before* the body is read or buffered — oversized requests never consume
    server memory. The authoritative character limit is enforced in the route
    (and works even for chunked requests without a Content-Length header).
    """

    @app.middleware("http")
    async def reject_oversized_body(request: Request, call_next):
        length = request.headers.get("content-length")
        if request.method == "POST" and length is not None:
            try:
                declared = int(length)
            except ValueError:
                declared = -1  # nonsense header — let normal handling deal with it
            if declared > settings.max_input_bytes:
                logger.warning("rejected oversize request: content-length=%s", length)
                max_chars = settings.max_input_chars
                return error_response(
                    413,
                    ErrorCode.INPUT_TOO_LARGE,
                    f"request body exceeds the maximum size ({max_chars} characters of text)",
                    details={"max_input_chars": max_chars},
                )
        return await call_next(request)


def _register_error_handlers(app: FastAPI) -> None:
    """One shape for every failure, so clients never parse exceptions."""

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError):
        return error_response(exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        details = [
            {
                "field": ".".join(str(part) for part in err["loc"]),
                "message": err["msg"],
                "type": err["type"],
            }
            for err in exc.errors()
        ]
        return error_response(
            422, ErrorCode.VALIDATION_ERROR, "request failed validation", details=details
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        code = {
            404: ErrorCode.NOT_FOUND,
            405: ErrorCode.METHOD_NOT_ALLOWED,
        }.get(exc.status_code, ErrorCode.HTTP_ERROR)
        return error_response(exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        # Never leak internals to the client; full traceback stays server-side.
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return error_response(500, ErrorCode.INTERNAL_ERROR, "internal server error")


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


# ASGI entry point: uvicorn app.main:app
app = create_app()
