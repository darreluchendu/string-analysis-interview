"""Consistent JSON error envelope.

Every failure — validation, oversize input, routing, or an unexpected bug —
leaves the API in exactly one shape, so clients (including the web UI) never
have to guess::

    {"error": {"code": "input_too_large", "message": "...", "details": {...}}}

``details`` is optional and carries machine-readable extras (for example the
list of valid analyses when an unknown one was requested).
"""

from typing import Any

from fastapi.responses import JSONResponse


class ErrorCode:
    """Stable machine-readable error codes (part of the public contract)."""

    VALIDATION_ERROR = "validation_error"
    INPUT_TOO_LARGE = "input_too_large"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    INTERNAL_ERROR = "internal_error"
    # Fallback for Starlette statuses not individually mapped (e.g. 400 from
    # malformed chunked encoding).
    HTTP_ERROR = "http_error"


class ApiError(Exception):
    """Raised inside route code for expected, client-facing failures.

    A single exception handler in app/main.py turns this into the envelope
    above with the given status code.
    """

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: Any = None,
) -> JSONResponse:
    """Build the single error shape every endpoint failure uses."""
    body: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        body["details"] = details
    return JSONResponse(status_code=status_code, content={"error": body})
