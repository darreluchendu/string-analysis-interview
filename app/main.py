"""String Analysis API — app factory and routes.

Run locally: ``uvicorn app.main:app --reload``; in prod see the Dockerfile.
"""

import logging
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

from app.analysis import ANALYSIS_DESCRIPTIONS, build_analyses
from app.config import Settings, get_settings
from app.models import (
    AnalyzeRequest,
    AnalyzeResponse,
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

    app = FastAPI(
        title="String Analysis API",
        version=VERSION,
        description=(
            "Analyses a submitted string and returns the selected analyses as JSON. "
            f"Maximum input size: {settings.max_input_chars} characters (HTTP 413 when exceeded)."
        ),
    )

    @app.post(
        "/analyze",
        response_model=AnalyzeResponse,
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
            raise HTTPException(
                status_code=413,
                detail=f"Input exceeds the {settings.max_input_chars}-character limit.",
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

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app


def _parse_requested_analyses(raw: str, available: list[str]) -> list[str]:
    """Validate names; collapse duplicates while preserving order."""
    names = [part.strip().lower() for part in raw.split(",") if part.strip()]
    if not names:
        raise HTTPException(
            status_code=422,
            detail="Select at least one analysis.",
        )
    unknown = [name for name in names if name not in available]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Unknown analyses: {', '.join(unknown)}. Valid analyses: {', '.join(available)}."
            ),
        )
    return list(dict.fromkeys(names))


app = create_app()
