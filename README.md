# String Analysis API

A REST API + small web UI for analysing text strings. Built as a production-minded
assessment solution: Python 3.12+, FastAPI, no frontend build step, containerised.

## Who this is for (assumptions)

The brief deliberately left the audience open. Assumptions made:

- **UI users:** non-technical team members (support, ops, content) who paste text —
  tickets, drafts, reviews — and want quick insights without touching code.
- **API consumers:** developers and automation that need results programmatically
  (hence REST + JSON + OpenAPI docs at `/docs`).
- One stateless service: a single container serves both API and UI (same origin, no CORS).
- Nothing is stored; every request is independent. For privacy, user text is never logged.

## Quick start

### Local development (uv)

```bash
uv sync
uv run uvicorn app.main:app --reload    # http://127.0.0.1:8000
uv run pytest                            # 55 tests
```

Open <http://127.0.0.1:8000> for the UI, <http://127.0.0.1:8000/docs> for interactive API docs.

### Docker

```bash
docker compose up --build                # http://localhost:8000
```

## API

### `POST /analyze?analyses=<names>`

- **Body:** `{"text": "..."}` — maximum **10,000 characters** (HTTP `413` when exceeded).
- **Query:** `analyses` = comma-separated list, at least one, from the catalogue below.
  Case-insensitive; duplicates collapsed; order preserved. Repeating the parameter
  itself (`?analyses=a&analyses=b`) is malformed input — the last occurrence wins.

```bash
curl -s -X POST "http://127.0.0.1:8000/analyze?analyses=word_count,top_words" \
  -H "Content-Type: application/json" \
  -d '{"text": "The cat sat on the mat. The cat slept."}'
```

```json
{
  "analyses": ["word_count", "top_words"],
  "results": {
    "word_count": 9,
    "top_words": [{"word": "the", "count": 3}, {"word": "cat", "count": 2}]
  },
  "meta": {"processing_ms": 0.12, "input_chars": 38}
}
```

Every failure returns the **same envelope** (clients never parse exceptions):

```json
{"error": {"code": "input_too_large", "message": "...", "details": {...}}}
```

| Status | Code | When |
|---|---|---|
| 404 | `not_found` | unknown route |
| 405 | `method_not_allowed` | wrong verb |
| 413 | `input_too_large` | input exceeds the documented limit |
| 422 | `validation_error` | bad/missing body or query params (details list valid analyses) |
| 500 | `internal_error` | unexpected bug — internals logged server-side, never returned |
| other | `http_error` | catch-all for Starlette statuses not individually mapped |

### `GET /health`

`{"status": "ok", "version": "1.0.0", "max_input_chars": 10000, "analyses": [...]}`

Used by the Docker `HEALTHCHECK` and by the UI at load time — the single source of
truth for the limit and the analysis catalogue (the UI's pre-bootstrap placeholder is
cosmetic; real values come from here).

### `GET /`

Serves the web UI.

## Analysis catalogue

| Name | Result | Notes |
|---|---|---|
| `word_count` | int | whitespace-separated tokens |
| `char_count` | `{total, excluding_whitespace}` | |
| `sentence_count` | int | punctuation-based approximation: `3.14` is not a sentence end; non-empty text without a terminator counts as 1 (even punctuation-only) |
| `reading_time` | `{minutes, words, wpm}` | default 220 wpm, configurable |
| `top_words` | `[{word, count}]` | top 5, case-insensitive, unicode-aware, ties broken by first appearance |

## Input size limit — documented and enforced in two layers

1. **Content-Length pre-check (middleware):** requests declaring a body over the byte
   bound (`chars × 12 + 4 KiB` — worst-case JSON escaping is 12 bytes/char) are
   rejected *before the body is read or buffered*.
2. **Character check (route):** the authoritative limit, applied to the parsed text;
   also covers chunked requests that carry no Content-Length header. Those bypass the
   pre-check and are buffered up to this point — capping them at the edge (a proxy
   body-size limit) is a named next step.

The bound is escape-safe: valid input at exactly the limit is never false-rejected,
even when the client JSON-escapes non-ASCII (`\uXXXX`).

Both return `413` in the standard error envelope. The limit itself is config
(`STRINGANALYSIS_MAX_INPUT_CHARS`) and appears in `/docs`, `/health`, and the README.

## Configuration (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `STRINGANALYSIS_MAX_INPUT_CHARS` | `10000` | input cap, in characters |
| `STRINGANALYSIS_READING_WPM` | `220` | reading-speed assumption |
| `STRINGANALYSIS_LOG_LEVEL` | `INFO` | logging level |

A local `.env` file works; in production the orchestrator injects env vars (12-factor).
Bad values fail loudly at startup, not silently at runtime.

## Project structure

```
app/
  main.py        — FastAPI app factory, routes, size guard, error handlers
  analysis.py    — pure analysis functions + registry (no web dependencies)
  config.py      — env-var settings (pydantic-settings)
  errors.py      — error envelope + ApiError exception
  models.py      — pydantic schemas (the public JSON contract)
static/
  index.html     — single-page UI (vanilla JS, no build step)
tests/
  test_analysis.py — unit tests: edge cases per function (empty, unicode, punctuation)
  test_api.py      — integration tests via TestClient: validation, limits, envelope
Dockerfile         — multi-stage, non-root, HEALTHCHECK
docker-compose.yml
```

`create_app(settings)` injects configuration, so tests run the real app with, e.g.,
a 50-character limit — no monkeypatching of internals.

## Testing & quality gates

```bash
uv run pytest                          # 55 tests
uv run ruff check .                    # lint
uv run ruff format --check .           # formatting
```

Coverage: happy paths, empty/whitespace-only/unicode input, punctuation traps,
query-param validation (unknown, empty, missing, duplicates, case), both size-limit
layers, envelope shape on every error class, and proof that 500s don't leak internals.

## Production considerations — in scope vs next steps

**In scope here:** input validation, consistent error responses, documented + enforced
limits, health check, env-var config, privacy-preserving logging (metadata only),
hardened multi-stage Docker image (pinned lockfile, non-root user, HEALTHCHECK),
CI-ready test suite.

**Out of scope / what I'd do next with user feedback:** authentication (API keys),
rate limiting, request tracing (correlation IDs), structured JSON logs, metrics
(Prometheus), Playwright browser e2e, async/streaming parsing for much larger inputs,
horizontal-scaling runbook (the service is stateless → scale replicas behind a load
balancer), CI pipeline definition, API versioning strategy if a breaking change lands.

## Design decisions

See [DECISIONS.md](DECISIONS.md) — every choice, the options considered, the trade-off
accepted, and what would make it revisited. An HTML version lives in `docs/`.
