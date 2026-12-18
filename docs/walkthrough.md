# String Analysis API — Code Walkthrough

Section-by-section tour of every file: what it does, why it is shaped that way, and
what to point at in a live review. Companion documents: `README.md` (user-facing),
`DECISIONS.md` (the "why" behind every choice, with options and trade-offs).

State at the final commit: **58 tests passing, ruff clean, Docker image builds and
runs healthy as a non-root user.** The solution went through a critical review after
implementation; the two substantive bugs it found (escaped-unicode false-rejection,
ASCII-only `top_words`) are fixed here with regression tests — the story is in
`DECISIONS.md` → "Post-review fixes".

## 0. The big picture

### Layers

| File | Role | Depends on |
|---|---|---|
| `app/config.py` | settings from environment variables | pydantic-settings only |
| `app/models.py` | the public JSON contract (pydantic schemas) | pydantic only |
| `app/errors.py` | error envelope + `ApiError` exception | fastapi.responses |
| `app/analysis.py` | pure analysis functions + registry | config (for wiring only) |
| `app/main.py` | web layer: factory, routes, middleware, handlers | everything above |
| `static/index.html` | single-page UI for non-developers | the HTTP API only |
| `tests/` | 58 tests: unit + integration | the `app` package |

The dependency arrows point one way: **web → domain → config**. The analysis functions
never import FastAPI, so they are testable without an app and reusable anywhere.
Config is injected through a factory rather than read globally — that is what lets
tests run the identical code with a 50-character limit.

### Request lifecycle

1. Browser opens `/` → `index.html` is served (`FileResponse`).
2. The UI calls `GET /health` → it learns the character limit and the analysis
   catalogue. Single source of truth: nothing about the contract is hardcoded in the UI.
3. User submits → `POST /analyze?analyses=word_count,...` with JSON body `{"text": ...}`.
4. **Size-guard middleware**: if the declared `Content-Length` exceeds the byte bound
   (`chars × 12 + 4 KiB`, sized for worst-case JSON escaping), the request is rejected
   with `413` *before the body is read or buffered*.
5. Routing → pydantic parses the body (`AnalyzeRequest`): missing/wrong-typed field →
   `422` envelope with sanitised per-field details.
6. Route handler: the **authoritative** character check (`len(text) > max_input_chars`
   → `413` envelope). This also covers chunked requests that carry no Content-Length.
7. `_parse_requested_analyses`: case-insensitive, whitespace-tolerant, duplicates
   collapsed order-preserving, at least one required; unknown name → `422` with the
   valid list attached so the client can self-correct.
8. Each selected analysis runs over the text — pure functions, no side effects.
9. Response: `{analyses, results, meta}`. Any failure at any layer leaves the **same**
   error envelope; an unexpected bug becomes a generic `500` while the full traceback
   is logged server-side only.

## 1. `app/config.py` — settings as environment

Full file:

```python
"""Application configuration.

Every setting comes from an environment variable (prefix ``STRINGANALYSIS_``)
with a sensible default, following the 12-factor principle: identical code in
dev, test and production; only the environment changes. A local ``.env`` file
can supply values; in production the orchestrator injects real env vars.
"""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings, overridable via environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="STRINGANALYSIS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Maximum accepted input length, in characters. Enforced with HTTP 413
    # (see app/main.py: content-length pre-check + route char check).
    # gt=0 so a nonsense value fails loudly at startup, not at runtime.
    max_input_chars: int = Field(10_000, gt=0)

    # Words-per-minute assumption used by the reading_time analysis.
    reading_wpm: int = Field(220, gt=0)

    # Python logging level name (DEBUG/INFO/WARNING/ERROR).
    log_level: str = "INFO"

    @property
    def max_input_bytes(self) -> int:
        r"""Upper bound for the raw request body, in bytes.

        Must accommodate the worst case of JSON escaping: clients that escape
        non-ASCII (Python's ``json.dumps`` default) expand each character to
        ``\uXXXX`` (6 bytes) or a surrogate pair (12 bytes). Hence 12 bytes
        per character plus headroom for the envelope. The route's character
        check remains the authoritative limit; this pre-check only rejects
        bodies that could never contain acceptable text, before reading them.
        """
        return self.max_input_chars * 12 + 4096


@lru_cache
def get_settings() -> Settings:
    """Cached settings instance — environment parsed once per process."""
    return Settings()
```

What to say about it:

- **12-factor**: env vars with a `STRINGANALYSIS_` prefix; bumping the limit in
  production is an env change + restart, no rebuild. `.env` works locally;
  `extra="ignore"` means unknown vars don't break boot.
- **Fails loudly at startup**: `Field(gt=0)` constraints mean `max_input_chars=0` or
  a negative `reading_wpm` raises a validation error at process start — never a
  nonsense 413-on-every-request at 3am. (A review found this was claimed but not
  enforced; now it is, with a test.)
- **`max_input_bytes` is derived, not duplicated**: one property computes the byte
  bound from the char limit, so the two can never drift. The `× 12` factor is the
  worst case of JSON escaping — `\uXXXX` is 6 bytes for BMP characters, surrogate
  pairs 12 — which is why valid escaped input at exactly the limit is never
  false-rejected (regression test in `test_api.py`).
- **`lru_cache` on `get_settings()`**: environment parsed once per process;
  `create_app` can still take an explicit `Settings` for tests, so the cache never
  interferes with testability.

## 2. `app/models.py` — the public JSON contract

The pydantic schemas live in their own file so the contract is readable in one place
and `main.py` stays focused on wiring. They also drive the OpenAPI docs at `/docs`.

```python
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
```

Design points: `text: str` makes pydantic enforce "a string, present" at the boundary
— the route never sees a non-string. `results` is an open `dict` keyed by analysis
name so adding an analysis never breaks the response schema. `ErrorResponse` exists
mainly so `/docs` *shows* the error shape, not just describes it in prose.

## 3. `app/errors.py` — one shape for every failure

```python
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
    """Raised inside route code for expected, client-facing failures."""

    def __init__(self, status_code, code, message, details=None): ...


def error_response(status_code, code, message, details=None) -> JSONResponse:
    """Build the single error shape every endpoint failure uses."""
    body = {"code": code, "message": message}
    if details is not None:
        body["details"] = details
    return JSONResponse(status_code=status_code, content={"error": body})
```

- **Codes are constants, not strings scattered in handlers** — clients can branch on
  `code` without parsing message text. They are the public contract, documented in
  the README table.
- **`ApiError` for expected failures**: route code raises it; one handler converts it
  to the envelope. Business logic never constructs HTTP responses.
- **One factory** means every error path — validation, oversize, routing, bugs —
  produces the identical structure. The UI can render any error uniformly.
- `details` is optional machine-readable extras (e.g. the valid analyses list on a
  422, or `received_chars` on a 413).

## 4. `app/analysis.py` — the pure domain

Every analysis is a side-effect-free function of the text. Full file:

```python
import re
from collections import Counter
from collections.abc import Callable
from functools import partial
from typing import Any

from app.config import Settings

# A "word" for top_words: runs of unicode letters/digits optionally joined by
# apostrophes (so "don't" survives as one token); underscores excluded.
_WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)*")

# A sentence end: one or more of . ! ? followed by whitespace or end-of-string.
# The lookahead means "3.14" does not count as a sentence end.
_SENTENCE_END_RE = re.compile(r"[.!?]+(?=\s|$)")


def word_count(text: str) -> int:
    """Number of whitespace-separated tokens."""
    return len(text.split())


def char_count(text: str) -> dict[str, int]:
    """Total character count and the count excluding whitespace."""
    return {
        "total": len(text),
        "excluding_whitespace": sum(1 for c in text if not c.isspace()),
    }


def sentence_count(text: str) -> int:
    """Number of sentences, by terminating punctuation (. ! ?)."""
    count = len(_SENTENCE_END_RE.findall(text))
    if count == 0 and text.strip():
        return 1
    return count


def reading_time(text: str, wpm: int = 220) -> dict[str, Any]:
    """Estimated reading time in minutes at the given words-per-minute rate."""
    words = len(text.split())
    minutes = round(words / wpm, 1) if wpm > 0 else 0.0
    return {"minutes": minutes, "words": words, "wpm": wpm}


def top_words(text: str, n: int = 5) -> list[dict[str, Any]]:
    """The ``n`` most frequent words, case-insensitive, punctuation stripped."""
    counts = Counter(_WORD_RE.findall(text.lower()))
    return [{"word": word, "count": count} for word, count in counts.most_common(n)]


ANALYSIS_DESCRIPTIONS: dict[str, str] = {
    "word_count": "Number of words in the text.",
    "char_count": "Total and non-whitespace character counts.",
    "sentence_count": "Number of sentences (punctuation-based approximation).",
    "reading_time": "Estimated reading time in minutes.",
    "top_words": "The most frequent words, with counts.",
}


def build_analyses(settings: Settings) -> dict[str, Callable[[str], Any]]:
    """Bind config-dependent analyses to concrete callables."""
    return {
        "word_count": word_count,
        "char_count": char_count,
        "sentence_count": sentence_count,
        "reading_time": partial(reading_time, wpm=settings.reading_wpm),
        "top_words": top_words,
    }
```

Edge-case semantics (all asserted in `tests/test_analysis.py`):

| Function | Edge case | Behaviour |
|---|---|---|
| `word_count` | `""`, whitespace-only | `0` — split-based, "hello," is one token |
| `char_count` | unicode | counts characters, not bytes; `str.isspace()` covers tabs/newlines/unicode spaces |
| `sentence_count` | `"3.14"` | not a sentence end (lookahead requires whitespace/end after `.`) |
| `sentence_count` | no terminator, non-empty | `1` — a run of words is one thought; even punctuation-only counts as 1 |
| `reading_time` | empty text | `{"minutes": 0.0, "words": 0, ...}`; `wpm` guard prevents ZeroDivisionError |
| `top_words` | `"don't"` | one token — the regex allows internal apostrophes |
| `top_words` | `"café"` | counted whole — unicode-aware pattern (a review found the original ASCII-only regex truncated it to "caf") |
| `top_words` | ties | broken by first appearance (`Counter.most_common` documented behaviour, asserted so it can't drift) |

The two regexes are the only "clever" parts and both are one-liners with a comment
explaining the why. `ANALYSIS_DESCRIPTIONS` is the **registry**: its keys are the
source of truth for valid query-param values (main.py validates against them, and a
test asserts the registry and the function map never drift apart). `build_analyses`
bakes config in via `partial` — functions stay pure, wiring stays explicit, and tests
can inject a fake settings object.

## 5. `app/main.py` — the web layer

Structure, top to bottom: module docstring (layering + error contract) → imports
(including the five schemas from `app/models.py`) → `VERSION`, `STATIC_DIR`, logger →
`create_app()` factory → route helpers → middleware → handlers → `app = create_app()`.

### The factory

```python
def create_app(settings: Settings | None = None) -> FastAPI:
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

    @app.post("/analyze", ...)
    async def analyze(...): ...

    @app.get("/health", ...)
    async def health(): ...

    @app.get("/", include_in_schema=False)
    async def index(): ...

    return app


app = create_app()  # module-level instance used by uvicorn and tests
```

- **Factory, not global**: `create_app(settings)` builds an app bound to explicit
  config; the module-level `app = create_app()` is what uvicorn imports. Tests build
  their own app with `max_input_chars=50` and assert the limit logic on the *identical*
  code path — including that the error body reports `50`.
- **`async def` handlers with zero awaits**: routes are declared `async def` (the
  size-guard middleware must be async in starlette, and the routes follow suit) but
  nothing inside blocks — the analyses are synchronous pure functions running in
  ~1ms. If the work were ever heavy, it would move to a task queue rather than block
  the event loop (DECISIONS #1).

### The `/analyze` route, step by step

```python
@app.post("/analyze", response_model=AnalyzeResponse, responses={413: ..., 422: ...})
async def analyze(
    body: AnalyzeRequest,
    analyses_param: str = Query(..., alias="analyses", description=...),
) -> AnalyzeResponse:
    # Authoritative limit: covers chunked bodies (no Content-Length) and
    # unicode escapes alike.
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
```

Ordering is deliberate: size check before any work; parse/validate the query param
before running analyses; time only the analysis execution (not parsing) so the metric
means what it says. `responses={413: ..., 422: ...}` documents both error shapes in
the OpenAPI UI.

### Query-param parsing (`_parse_requested_analyses`)

```python
def _parse_requested_analyses(raw: str, available: list[str]) -> list[str]:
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
    return list(dict.fromkeys(names))  # dedupe, order preserved
```

Case-insensitive, whitespace-tolerant; **all** unknown names are reported at once
(not one per request); duplicates collapsed order-preserving via `dict.fromkeys`. A
*missing* `analyses` param never reaches this function — FastAPI's required-query
validation catches it and lands in the same 422 envelope. Repeated `?analyses=` query
params follow starlette's built-in rule: **last value wins** (a deliberate framework
default, documented — DECISIONS "Minor defaults").

### The size-guard middleware

```python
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
```

Two-layer enforcement, and an honest caveat (README states it too):

1. This middleware reads only the **declared** `Content-Length` (on POSTs) and rejects
   before any body is read or buffered — a 1 GB upload *declaring* its size never
   touches memory.
2. A client can omit or lie about Content-Length (chunked transfer). For those, the
   route's `len(body.text)` check is authoritative — but starlette has already
   buffered the whole body by then. A production hardening step: cap the body at a
   reverse proxy/ASGI server for chunked clients. Not done here because it needs
   deployment-specific config, and the 10k-char API limit is the product decision
   anyway.

The route re-checks (defence in depth): if middleware ordering ever changes, the limit
still holds. A malformed (non-numeric) Content-Length header is deliberately *not*
second-guessed: the guard sets `declared = -1` and lets normal handling deal with it,
so such requests still leave the standard error path rather than a bespoke one.

### Error handlers — four, all producing one envelope

| Handler | Catches | Status | Notes |
|---|---|---|---|
| `api_error_handler` | `ApiError` raised in route code | its own | the expected-failure path |
| `validation_exception_handler` | `RequestValidationError` (pydantic at the boundary) | 422 | details is a list of `{field, message, type}` — pydantic's `input` (the submitted value) is dropped, so error bodies can't echo user content back |
| `http_exception_handler` | `StarletteHTTPException` (404, 405…) | its own | 404 → `not_found`, 405 → `method_not_allowed`, anything else → `http_error`; message is starlette's detail text |
| `unhandled_error_handler` | anything unexpected | 500 | **traceback logged server-side; client gets a generic message** — internal paths and stack frames never cross the wire (asserted by `test_500_uses_envelope_without_leaking_internals`) |

`_configure_logging(settings.log_level)` runs inside the factory, before any request,
so the configured level and format apply from the very first line logged. Uvicorn's
own access log stays at its default; the app adds one metadata line per successful
analysis.

### What gets logged (and what never does)

```python
logger.info("analyze ok chars=%d analyses=%s processing_ms=%.2f", len(body.text), ",".join(requested), elapsed_ms)
```

Analysis names, character count, duration — never the text itself. The same for error
paths: a failure logs status/code/limit but not content. That is both a privacy and a
log-volume decision (DECISIONS #12).

## 6. `static/index.html` — the UI for non-developers

One file, no build step, no framework, no external requests (works offline once
served). Served by FastAPI itself at `/`, so "docker compose up" is the whole
deployment story.

**Bootstrapping** — `loadMeta()` fetches `/health` and builds the analysis checkboxes
from `meta.analyses`, and takes `max_input_chars` for the live counter:

```javascript
for (const name of meta.analyses) {
  const label = document.createElement("label");
  const input = document.createElement("input");
  input.type = "checkbox"; input.name = "analysis"; input.value = name;
  if (name === "word_count") input.checked = true;   // sensible default
  label.append(input, document.createTextNode(" " + name.replace(/_/g, " ")));
  analysesEl.append(label);
}
```

Adding an analysis server-side makes it appear in the UI with zero UI changes — the
contract flows outward from the registry, never inward.

**Live feedback**: the counter updates on every keystroke (`0 / 10,000 characters`),
turns red past the limit, and the Analyse button is disabled while the text is empty,
over-limit, or nothing is selected — the user cannot submit a doomed request.

**Rendering** — `renderValue(value)` handles every result shape generically:
numbers as strings, `top_words` arrays as styled chips (`word ×count`), objects (like
`char_count`) as `key: value · key: value` pairs. The important security property:
**everything goes through `textContent` / `createTextNode`, never `innerHTML` with
data** — pasted text containing `<script>` or markup renders as inert text. The
`renderResults` loop builds rows with DOM APIs for the same reason.

**Errors in the UI**: the fetch handler checks `res.ok`; on failure it reads the
envelope and shows `err.message` (plus the valid-analyses list when present) in a
`role="alert"` banner. The user never sees a raw status code or stack trace.

**"Copy JSON"** copies the last raw response (`JSON.stringify(lastResponse, null, 2)`)
to the clipboard — for developers who use the UI but still want the machine-readable
form. The result row shows `meta` too: `123 chars analysed in 0.4 ms`.

## 7. `tests/` — what the 58 tests prove

Two files, both runnable with plain `uv run pytest tests -q` (no running server).

`tests/test_analysis.py` — unit level, no HTTP:

- Every analysis function's happy path plus its edge cases (empty string, whitespace,
  `"3.14"`, apostrophes, unicode words, tie-breaking).
- `build_analyses` wiring: reading_time honours an injected `reading_wpm`.
- Registry consistency: `ANALYSIS_DESCRIPTIONS` keys == function map keys.
- `TestConfigValidation`: `max_input_chars=0` and `reading_wpm=-10` both raise
  `ValidationError` (the `gt=0` constraints).

`tests/test_api.py` — integration, `TestClient` against `create_app`:

- 200 with all analyses; subset selection honoured in request order.
- Case-insensitivity (`WORD_COUNT`), whitespace tolerance, duplicate collapsing.
- Missing or empty param → 422 `validation_error`; unknown name → 422 with
  `valid_analyses` **and** the `unknown` list in details; malformed JSON body → 422.
- **Limit enforcement**: app built with `max_input_chars=50` — 51 chars → 413,
  50 chars → 200, and the error body reports `max_input_chars: 50` (proves
  config injection works end to end).
- **Oversized Content-Length pre-check**: against the 50-char-limit app (byte bound
  50×12+4096 = 4,696), a 5,000-byte body → 413 from the middleware — the route never
  runs.
- **Escaped-unicode regression** (post-review): 10,000 CJK characters — exactly at
  the default limit — JSON-dumped with `ensure_ascii=True`, so the wire body exceeds
  40 KB → **200, not 413**, with `meta.input_chars == 10_000`. This pins the `×12`
  byte bound against the false-rejection bug.
- 404 unknown path, 405 wrong method, both in envelope shape.
- **500 no-leak**: the test monkeypatches `app.analysis.word_count` to raise
  `RuntimeError("secret internal detail")` *before* `create_app` (so `build_analyses`
  binds the broken function) and runs with `raise_server_exceptions=False` → 500
  envelope, and the string "secret" appears nowhere in the response.
- Health shape and metadata correctness.

What is *not* covered (and why): browser behaviour (Playwright is the agreed next
step), real chunked-transfer abuse (needs a live socket — documented honestly in the
README), and load/performance (single-user app; uvicorn default worker is adequate).

## 8. `Dockerfile` + `docker-compose.yml` — production packaging

```dockerfile
# syntax=docker/dockerfile:1

########## Build stage: install dependencies into a virtualenv ##########
FROM python:3.13-slim AS build
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-install-project   # dependency layer (cached)
COPY . .
RUN uv sync --frozen --no-dev --no-editable # install app + deps (non-editable)

########## Runtime stage: small image, non-root, healthcheck ##########
FROM python:3.13-slim AS runtime
WORKDIR /app
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
COPY --from=build /opt/venv /opt/venv
COPY app ./app
COPY static ./static
RUN useradd --create-home --uid 10001 appuser
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["/opt/venv/bin/python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"]
CMD ["/opt/venv/bin/python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

Point-by-point:

- **Multi-stage**: build tooling (uv, the resolver, dev dependencies) never reaches
  the runtime image; only the venv and source do.
- **Dependency layer first** (`--frozen --no-install-project`): code changes re-copy
  files but never re-resolve or re-download dependencies — fast rebuilds, and
  `--frozen` guarantees the image matches the committed lockfile exactly.
- **Pinned tooling version** (`uv:0.9`) but a floating base tag (`3.13-slim`) — an
  accepted trade-off: patch updates flow in automatically, minor-version changes need
  a deliberate bump. Honest limitation, recorded in DECISIONS #8. For full
  reproducibility: digest-pinning both images.
- **Non-root** (`uid 10001`): a container escape should not be root. `--create-home`
  matters because uvicorn needs a writable HOME for some caches.
- **HEALTHCHECK without curl**: the slim image has no curl/wget; the check uses
  Python's stdlib urllib against `/health`. Docker/orchestrators get restart-on-unhealthy
  semantics for free.
- `PYTHONUNBUFFERED=1` so logs stream immediately; `PYTHONDONTWRITEBYTECODE=1` so the
  read-only-ish container never tries to write `.pyc` files.

Compose is deliberately minimal: build from the Dockerfile, publish `8000:8000`, show
the env-override pattern (`STRINGANALYSIS_*`), `restart: unless-stopped`. Scaling out
is a runbook concern (DECISIONS #11): `docker compose up --scale string-analysis=N`
behind a load balancer — the app is stateless by construction, so nothing else changes.

## 9. Running it

```bash
# local dev
uv sync
uv run uvicorn app.main:app --reload

# tests / lint
uv run pytest tests -q
uv run ruff check .

# production-shaped
docker compose up --build
# → http://localhost:8000        (UI)
# → http://localhost:8000/docs   (interactive API docs)
# → http://localhost:8000/health (status, version, limit, catalogue)
```

## 10. Known limits and next steps

The honest list — every item below is also in the README's out-of-scope section and in
`DECISIONS.md`, because knowing your own limits *is* part of the senior signal:

1. **Chunked-transfer body-size cap** — needs reverse-proxy/ASGI-server config; the
   app-side limit is still enforced, just after buffering (see §5 caveat).
2. **Playwright browser tests** — the UI's XSS-safety and flow are asserted by
   reasoning + code inspection today, not by an automated browser.
3. **Auth/rate limiting** — single-user app by scope; would be the first addition for
   any real audience.
4. **Structured logging (JSON) + metrics** — currently human-readable logs; a
   `/metrics` endpoint with request counts/latency histograms is the natural next ops
   step.
5. **CI pipeline** — tests + ruff + docker build on every push.
6. **Digest pinning** for full reproducibility (see §8).
7. **Product features from user feedback**: CSV export, saved analyses/history,
   multi-language reading-speed assumptions, copy-per-result.
