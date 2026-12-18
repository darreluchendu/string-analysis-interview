"""Public JSON contract — the pydantic schemas for request and response bodies.

Kept separate from the web layer so the contract is readable in one place and
``app/main.py`` stays focused on wiring, routing and error handling. These
schemas also drive the OpenAPI docs at ``/docs``.
"""

from typing import Any

from pydantic import BaseModel, Field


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
