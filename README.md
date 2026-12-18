# String Analysis API

A REST API and a small web UI for analysing text strings. Python 3.12+, FastAPI,
no frontend build step, containerised.

## Assumptions

The brief left the audience open, so:

- **UI users:** non-technical staff (support, ops, content) pasting text — tickets,
  drafts, reviews — wanting quick insight without code.
- **API consumers:** developers and automation needing results programmatically.
- One stateless service: a single container serves API and UI (same origin, no CORS).
  Nothing is stored; every request is independent. User text is never logged.

## Quick start

```bash
uv sync
uv run uvicorn app.main:app --reload   # UI: http://127.0.0.1:8000 · API docs: /docs
uv run pytest                          # 61 API tests
```

```bash
docker compose up --build              # http://localhost:8000
```

Browser tests (need `uv run playwright install chromium` once):

```bash
uv run pytest -m e2e                   # 4 Playwright tests against the live UI
```

## API

### `POST /analyze?analyses=<names>`

Body `{"text": "..."}`, max **10,000 characters** (`413` beyond that). `analyses` is a
comma-separated list from the catalogue below — at least one, case-insensitive,
duplicates collapsed, order preserved.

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

Every failure returns the same envelope, so clients never parse exceptions:

```json
{"error": {"code": "input_too_large", "message": "...", "details": {}}}
```

| Status | Code | When |
|---|---|---|
| 404 | `not_found` | unknown route |
| 405 | `method_not_allowed` | wrong verb |
| 413 | `input_too_large` | input over the limit |
| 422 | `validation_error` | bad body/query (details list valid analyses) |
| 500 | `internal_error` | unexpected bug — internals stay server-side |
| other | `http_error` | Starlette statuses not individually mapped |

### Other endpoints

- `GET /health` — liveness + the limit and analysis catalogue (the UI bootstraps
  from this; it hardcodes neither).
- `GET /` — the web UI. `GET /docs` — OpenAPI.

## Analysis catalogue

| Name | Result | Notes |
|---|---|---|
| `word_count` | int | whitespace-separated tokens |
| `char_count` | `{total, excluding_whitespace}` | |
| `sentence_count` | int | punctuation-based approximation: `3.14` is not a sentence end; non-empty text without a terminator counts as 1 |
| `reading_time` | `{minutes, words, wpm}` | default 220 wpm, configurable |
| `top_words` | `[{word, count}]` | top 5, case-insensitive, unicode-aware, ties broken by first appearance |

## Input size limit

Enforced in two layers, both `413` in the standard envelope:

1. A middleware rejects requests whose declared `Content-Length` exceeds a
   worst-case-escaped byte bound **before** the body is read or buffered.
2. The route applies the authoritative character check to the parsed text — this
   also covers chunked requests that carry no `Content-Length` header.

The bound is escape-safe: valid input at exactly the limit is never false-rejected,
even with `\uXXXX` escaping.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `STRINGANALYSIS_MAX_INPUT_CHARS` | `10000` | input cap, in characters |
| `STRINGANALYSIS_READING_WPM` | `220` | reading-speed assumption |
| `STRINGANALYSIS_LOG_LEVEL` | `INFO` | logging level |
| `STRINGANALYSIS_LOG_FORMAT` | `text` | `text` or `json` (one JSON object per line) |

Any `STRINGANALYSIS_*` setting can be set via environment or a local `.env`; bad
values fail loudly at startup.

## Logs

Logs go to **stdout/stderr only** (the 12-factor convention — no log files to manage;
whatever runs the container captures them):

- **Local dev**: the uvicorn console where you ran `uv run uvicorn ...`.
- **Docker**: `docker compose logs -f string-analysis` (or your orchestrator's log view).
- **Machine-readable**: set `STRINGANALYSIS_LOG_FORMAT=json` for one JSON object per
  line, ready for a log shipper.

Each accepted request logs one INFO line (char count, analyses, processing time,
request id); each rejection logs one WARNING. User text is never logged.

## Project structure

```
app/
  main.py        — app factory, routes, size guard, error handlers
  analysis.py    — pure analysis functions + registry (no web dependencies)
  config.py      — env-var settings (pydantic-settings)
  errors.py      — error envelope + ApiError exception
  models.py      — pydantic schemas (the public JSON contract)
static/
  index.html     — single-page UI (vanilla JS, no build step)
tests/
  test_analysis.py — unit tests per function (empty, unicode, punctuation)
  test_api.py      — integration tests via TestClient (validation, limits, envelope)
  test_ui_e2e.py   — Playwright browser tests (marked e2e, opt-in)
.github/workflows/ci.yml — lint + tests + browser e2e + docker image smoke
Dockerfile         — multi-stage, non-root, HEALTHCHECK
docker-compose.yml
```

`create_app(settings)` injects configuration, so tests run the real app with, e.g.,
a 50-character limit — no monkeypatching of internals.

## Known limits

- Chunked requests bypass the Content-Length pre-check; cap them at the edge
  (reverse-proxy body-size limit) if you deploy behind one.
- No authentication or rate limiting yet — add at the edge (or middleware) before
  exposing the service publicly.
- `sentence_count` is a punctuation heuristic, by design.