"""String Analysis API — app factory, routes, size guard, metrics, error handlers.

Run locally: ``uvicorn app.main:app --reload``; in prod see the Dockerfile.
"""

import json
import logging
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.analysis import ANALYSIS_DESCRIPTIONS, build_analyses
from app.config import Settings, get_settings
from app.errors import ApiError, ErrorCode, error_response
from app.metrics import MetricsCollector
from app.models import (
    AnalyzeRequest,
    AnalyzeResponse,
    ErrorResponse,
    HealthResponse,
    ResponseMeta,
)

VERSION = "1.0.0"
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

logger = logging.getLogger("string_analysis")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app. Config is injected, never read globally, so tests can
    run the same code with e.g. a 50-character limit."""
    settings = settings or get_settings()
    analyses = build_analyses(settings)
    available = sorted(ANALYSIS_DESCRIPTIONS)

    _configure_logging(settings.log_level, settings.log_format)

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
    metrics = MetricsCollector()
    # registered last → outermost, so the size guard's 413s are counted too
    _register_metrics(app, metrics)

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

        # metadata only — user text is never logged (privacy by default)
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

    @app.get("/metrics", include_in_schema=False)
    def get_metrics() -> Response:
        """Operational metrics in Prometheus text format (not public API)."""
        return Response(
            content=metrics.render(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app


def _parse_requested_analyses(raw: str, available: list[str]) -> list[str]:
    """Validate the ``analyses`` query parameter: at least one name, unknown
    names rejected with the valid list attached, duplicates collapsed with
    order preserved, case-insensitive."""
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
    """Reject bodies whose declared Content-Length exceeds the byte bound
    *before* they are read or buffered. The route's character check remains
    authoritative (and also covers chunked requests without that header)."""

    @app.middleware("http")
    async def reject_oversized_body(request: Request, call_next):
        length = request.headers.get("content-length")
        if request.method == "POST" and length is not None:
            try:
                declared = int(length)
            except ValueError:
                declared = -1  # malformed header — fall through to normal handling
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


def _register_metrics(app: FastAPI, metrics: MetricsCollector) -> None:
    """Record every request's method/route/status and duration for /metrics.

    Labels carry no user data — paths are normalised in app/metrics.py.
    """

    @app.middleware("http")
    async def record_metrics(request: Request, call_next):
        started = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - started) * 1000
        metrics.observe(request.method, request.url.path, response.status_code, elapsed_ms)
        return response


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
        # never leak internals; the full traceback stays server-side
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return error_response(500, ErrorCode.INTERNAL_ERROR, "internal server error")


class JsonLogFormatter(logging.Formatter):
    """One JSON object per line — machine-parseable logs (LOG_FORMAT=json)."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


def _configure_logging(level: str, fmt: str) -> None:
    """Configure root logging once per process (first call wins)."""
    root = logging.getLogger()
    if root.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(
        JsonLogFormatter()
        if fmt == "json"
        else logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))


app = create_app()
