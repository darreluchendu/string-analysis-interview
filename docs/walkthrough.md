# String Analysis API — Code Walkthrough

Section-by-section tour of every file: what it does, why it is shaped that way, and
what to point at in a live review. Companion documents: `README.md` (user-facing),
`DECISIONS.md` (the "why" behind every choice, with options and trade-offs).

State at the final commit: **72 tests passing (68 API + 4 browser e2e), ruff clean,
Docker image builds and runs healthy as a non-root user, CI runs lint + tests +
e2e + an image smoke on every push.** The solution went through a critical review
after implementation; the two substantive bugs it found (escaped-unicode
false-rejection, ASCII-only `top_words`) are fixed here with regression tests — the
story is in `DECISIONS.md` → "Post-review fixes".

> **Where these docs live:** readable copies of this walkthrough, `DECISIONS.md` and
> the generated HTML pages ship in the repo under `docs/`; the editable sources and
> the HTML build script live in `../string-analysis-notes/`.

## 0. The big picture

> **In plain words:** the app counts things in text. You send it a string, it counts
> words, characters, sentences… and sends the answers back. Everything else — config,
> error shapes, Docker, tests — exists to make that one job safe,
> observable, and shippable.

### Layers

| File | Role | Depends on |
|---|---|---|
| `app/config.py` | settings from environment variables | pydantic-settings only |
| `app/models.py` | the public JSON contract (pydantic schemas) | pydantic only |
| `app/errors.py` | error envelope + `ApiError` exception | fastapi.responses |
| `app/analysis.py` | pure analysis functions + registry | config (for wiring only) |
| `app/main.py` | web layer: factory, routes, middleware, handlers | everything above |
| `static/index.html` | single-page UI for non-developers | the HTTP API only |
| `tests/` | 72 tests: unit + integration + browser e2e | the `app` package |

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

Every request — whatever the outcome — leaves exactly one log line behind
(accepted: INFO, rejected: WARNING); user text is never logged (see §6).

## 1. The toolbox — every tool in this project

> **In plain words:** a project is never just its code — it's the collection of
> machines and tools that keep the code running, checked, and shipped. This section
> names every one of them, explains what it actually *does*, and points at the exact
> place it lives in this codebase. Everything after this section assumes you've read
> it.

### The shape of everything, on one screen

```
 browser ──HTTP──▶ uvicorn ──ASGI──▶ FastAPI app (create_app)
   UI          ┃     (socket +      ┃   ├ size-guard middleware (too big? 413)
              ┃     HTTP parser)    ┃   ├ route table (@app.get/post → function)
              ┃                     ┃   ├ pydantic validates the JSON body / query
              ┃                     ┃   └ analysis functions (pure Python)
              ┗━━━━━━━━━━━━━━━━━━━━━┛        │
       one JSON envelope back                  ▼
       (success or error)              stdout log line
```

Read it left to right: a request arrives over the network, gets parsed by uvicorn,
is handed to FastAPI as an *ASGI message*, passes through the size guard, lands in a
route function, is validated by pydantic, is computed by `analysis.py`, and leaves
as one JSON envelope — with exactly one log line written along the way. Every file
in this project sits somewhere on that line; the sections below walk it in order.

### Python (the runtime)

**What it is:** the language the whole app is written in. The version floor is set in
`pyproject.toml` (`requires-python = ">=3.12"`); CI installs exactly 3.12.

**Where it shows up:** literally everywhere — every `.py` file.

**Why it's needed / if removed:** without a runtime there is no program. Python was
chosen for its readability and because the entire web/data ecosystem (FastAPI,
pydantic, pytest, Playwright) has first-class support here. The standard library
does real work in this project too: `logging`, `statistics`, `time`, `re`,
`functools`, `collections`, `os`, `json`.

### uv (dependencies + virtual environments + test runner glue)

**What it is:** one fast tool that replaces pip + pip-tools + virtualenv. It owns
three files: `pyproject.toml` (the *manifest* — what you asked for), `uv.lock` (the
*lockfile* — the exact resolved versions of every package, down to hashes), and
`.venv/` (the *virtual environment* — an isolated folder where packages are
installed so they can't collide with anything else on the machine).

**Where it shows up:** `uv sync` (Dockerfile, CI), `uv run pytest` / `uv run uvicorn`
(everywhere — locally, in docs, in CI). The lockfile is committed to git.

**Why it's needed / if removed:** without a lockfile, "works on my machine" becomes
a certainty — today's install of a dependency could differ from tomorrow's. `uv sync`
installs *exactly* what `uv.lock` pins; `uv run` guarantees a command executes
against that exact environment. If removed: you'd be back to `pip install -r` with
no reproducibility, and CI couldn't prove the image matches local.

### pydantic + pydantic-settings (validation at the boundary)

**What it is:** pydantic is a library where you describe data as Python classes with
*type annotations*, and it turns those annotations into runtime rules. When data
arrives (from an HTTP request, an env var, a file), pydantic checks it against the
rules and either produces a clean typed object or raises a precise error.
pydantic-settings is its configuration sibling: same idea, but reads from environment
variables instead of JSON.

**Where it shows up:** `app/models.py` (every request/response shape — `AnalyzeRequest`,
`AnalyzeResponse`, `ErrorResponse`), `app/config.py` (`Settings`).

**Why it's needed / if removed:** FastAPI *uses* pydantic underneath — if removed,
FastAPI loses its input validation, its OpenAPI schema (the `/docs` page is literally
generated from these classes), and its automatic 422 error shape. Without validation,
every route function would need to hand-check types, which is where real projects
grow subtle bugs. If removed: the API silently accepts garbage.

### FastAPI + Starlette (the web framework)

**What it is:** two layers. **Starlette** is the low-level ASGI toolkit — it owns the
routing table, request/response objects, middleware, and static file serving.
**FastAPI** sits on top: path-operation decorators (`@app.get`), automatic
validation via pydantic, dependency injection, and auto-generated docs. You'll see
both names: FastAPI's `ExceptionHandlers`, `Request`, `Response` all originate in
Starlette; FastAPI re-exports them.

**Where it shows up:** `app/main.py` (`create_app()` factory, routes, handlers),
`app/errors.py` (the handler signatures take Starlette types).

**Why it's needed / if removed:** this is the part that speaks HTTP. If removed you'd
hand-write socket parsing, routing, JSON handling, and docs generation — weeks of
plumbing with more bugs than a framework would ever have had. FastAPI was chosen
because it's the current default for new Python APIs: async-native, type-driven, and
its OpenAPI generation gives you an interactive API page (`/docs`) for free.

### uvicorn (the server that owns the socket)

**What it is:** an ASGI server. A web framework like FastAPI is a *library* — it
can't listen on a network port by itself. Uvicorn is the program that binds the TCP
port, parses raw HTTP into ASGI messages, calls your FastAPI app, and writes the
response back out.

**Where it shows up:** the run command `uv run uvicorn app.main:app --reload`
(module path + `:` + the variable name of the app object), in the Dockerfile `CMD`,
and in every dev instruction. `--reload` watches `.py` files and restarts the worker
on change.

**Why it's needed / if removed:** without a server, nothing can be reached over the
network — `import app.main` would work but no browser could ever connect.

### the `logging` module (stdlib)

**What it is:** Python's built-in structured logging. You emit *records* (message +
severity level); *handlers* decide where they go (stdout, a file, ...); *formatters*
decide how each line looks. One `logging.Formatter` subclass swaps text for JSON
(`JsonLogFormatter`, in `app/main.py`).

**Where it shows up:** `app/main.py` (`_configure_logging`, the per-request log
line). Configuration comes from env vars — `STRINGANALYSIS_LOG_LEVEL`,
`STRINGANALYSIS_LOG_FORMAT`.

**Why it's needed / if removed:** without logs, a production incident is a blank
page — you can't see what was requested, how long it took, or why something failed.
Logs go to stdout only (the twelve-factor convention: the runtime, not the app,
decides where output is stored). The README's *Logs* section says exactly where to
find them in every deployment shape.

### pytest (+ TestClient, fixtures, markers)

**What it is:** Python's testing framework. Three pieces do the heavy lifting here:

- **TestClient** (`tests/conftest.py`) — sends real HTTP-shaped requests directly
  into the ASGI app *in-process*. No network socket, no server process: it calls
  uvicorn's counterpart from the inside, so tests run in milliseconds.
- **Fixtures** (`settings`, `app`, `client`) — reusable setup functions that pytest
  injects into any test by name. A test asking for `client` gets a fresh TestClient
  wired to the app automatically.
- **Markers** (`@pytest.mark.e2e`) — labels on tests so they can be selected or
  excluded. `pyproject.toml` sets `addopts = ["-m", "not e2e"]`, so plain
  `uv run pytest` skips browser tests; `uv run pytest -m e2e` runs only those.

**Where it shows up:** all of `tests/`.

**Why it's needed / if removed:** without a test suite, every "fix" is a guess and
every refactor is a gamble. The 61 API tests are the safety net that let the code be
changed aggressively; the marker split keeps them fast by default and still runnable
on demand.

### Playwright (a real browser, driven by code)

**What it is:** a browser-automation tool — it launches a real Chromium (the same
engine as Chrome) and lets test code click, type, and read the page exactly as a
human would.

**Where it shows up:** `tests/test_ui_e2e.py` (4 tests: page loads, analyze flow,
HTML injection stays inert, empty-state handling) and `.github/workflows/ci.yml`
(installs Chromium on the runner, then runs the e2e job).

**Why it's needed / if removed:** API tests prove the *service*; they can't prove the
*page*. A JS typo that breaks every button is invisible to pytest but obvious to a
browser. Playwright closes exactly that gap — it's why this project can claim
"tested end to end" honestly.

### ruff (linter + formatter)

**What it is:** one tool that both *lints* (finds bugs and style problems: unused
imports, undefined names, risky patterns) and *formats* (rewrites code to a single
canonical style — like a spell-checker for indentation).

**Where it shows up:** `ruff.toml` at the repo root (line length, rules), and CI
runs `ruff check .` + `ruff format --check .` on every push.

**Why it's needed / if removed:** without a formatter, every code review argues about
style instead of logic; without a linter, dead code and subtle bugs accumulate.
Ruff was chosen because it replaces flake8 + isort + black with one fast tool.

### Docker + docker-compose (packaging and running)

**What it is:** Docker builds the app into an *image* — a frozen filesystem snapshot
plus a command to run — so it behaves identically anywhere. A `Dockerfile` is the
recipe; `docker-compose.yml` is the "run it with these settings" file.

**Where it shows up:** `Dockerfile` (multi-stage: install deps → copy app → run as
non-root), `docker-compose.yml` (port mapping, env vars, healthcheck, restart
policy), and the CI `docker` job (builds the image and smoke-tests `/health`).

**Why it's needed / if removed:** "works on my machine" again — and worse, no safe
default deployment. The Dockerfile encodes production hygiene: pinned Python,
non-root user, healthcheck. If removed: reviewers can't verify the production
story, and the README's container instructions become fiction.

### GitHub Actions (CI — the robot reviewer)

**What it is:** GitHub's automation: every push to `main` and every PR spins up a
fresh virtual machine ("runner"), checks out the code, and executes the workflow
file step by step. If any step fails, the push is marked red.

**Where it shows up:** `.github/workflows/ci.yml` — two jobs in parallel: `test`
(uv sync → ruff → 61 API tests → Chromium install → 4 e2e tests) and `docker`
(image build + `/health` smoke from inside the container).

**Why it's needed / if removed:** tests that only run locally are tests that rot.
CI makes "the suite is green" an *enforceable* claim on every single commit — and
it's free for public repos.

### Git (version control)

**What it is:** the system that records every change as a snapshot ("commit") with
an author, a message, and a timestamp, so any state can be returned to and every
change can be attributed. GitHub hosts the repo's copy off-machine.

**Where it shows up:** the whole repo (this file's directory is deliberately *not* a
git repo — the AI-workshop docs stay outside the project, per DECISIONS #17).

**Why it's needed / if removed:** no history, no collaboration, no CI trigger, no
rollback. The commit history itself is part of the deliverable: it shows the work
arriving in reviewable stages rather than one unexplained dump.

### The browser stack (what the UI is made of)

**What it is:** three plain web technologies, no framework: **HTML** (the page's
structure — a tree of elements), **CSS** (how the tree looks), and **JavaScript**
(the behaviour — reacting to clicks). Two JS APIs do the real work here:

- `fetch()` — the browser's HTTP client; `await fetch("/analyze", {...})` sends the
  request and resolves with a `Response` whose `.json()` parses the body.
- DOM building — `document.createElement`, `element.textContent`, `appendChild`.
  Note `textContent`, never `innerHTML`: textContent *inserts text*, so a pasted
  `<script>` tag stays an inert string. innerHTML would *parse* it — that's the XSS
  hole the e2e test proves closed.

**Where it shows up:** `static/index.html` (the whole page).

**Why it's needed / if removed:** without a UI the API is still complete, but the
brief asked for something non-developers can use — this is that surface, and it's
why the Playwright tests have something to drive.

## 2. `app/config.py` — settings as environment

> **In plain words:** every knob (input limit, reading speed, log level/format) lives
> in an environment variable, like settings on the back of an appliance. The code
> never hardcodes them; changing the environment changes the behaviour.

Full file:

```python
"""Application settings: ``STRINGANALYSIS_*`` environment variables, a local
``.env``, and optional profile files from ``config/`` (12-factor)."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    SettingsConfigDict,
)

PROFILES = ("dev", "prod", "test")
_PROFILE_DIR = Path(__file__).resolve().parent.parent / "config"


class Settings(BaseSettings):
    """Runtime settings, overridable via environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="STRINGANALYSIS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # gt=0 so nonsense values fail loudly at startup, not at runtime.
    max_input_chars: int = Field(10_000, gt=0)
    reading_wpm: int = Field(220, gt=0)
    log_level: str = "INFO"
    log_format: Literal["text", "json"] = "text"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        """Layer order: init kwargs > real env vars > profile file > .env > defaults.

        ``STRINGANALYSIS_PROFILE`` selects ``config/<profile>.env``; an unknown or
        missing profile fails loudly at startup, like any bad value.
        """
        sources = [init_settings, env_settings]
        profile = os.environ.get("STRINGANALYSIS_PROFILE", "").strip().lower()
        if profile:
            if profile not in PROFILES:
                raise ValueError(
                    f"STRINGANALYSIS_PROFILE must be one of {', '.join(PROFILES)}, got {profile!r}"
                )
            path = _PROFILE_DIR / f"{profile}.env"
            if not path.is_file():
                raise ValueError(f"missing profile file: {path}")
            sources.append(DotEnvSettingsSource(settings_cls, env_file=path))
        sources.extend([dotenv_settings, file_secret_settings])
        return tuple(sources)

    @property
    def max_input_bytes(self) -> int:
        r"""Worst-case request body size: 12 bytes per character (the cost of
        ``\uXXXX``-escaping non-ASCII) plus envelope headroom. The route's
        character check stays authoritative; this bound only rejects bodies
        that could never contain valid input, before reading them."""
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
- **`log_format` is a `Literal`**: only `"text"` or `"json"` are accepted — a typo
  fails at startup like every other bad setting, not silently at 3am.

### How the tools show up in this file: pydantic-settings, mechanically

At construction, `Settings()` reads every `STRINGANALYSIS_*` variable out of
`os.environ` — pydantic-settings maps `env_prefix = "STRINGANALYSIS_"` plus each
field name to a variable name (`MAX_INPUT_CHARS` → `STRINGANALYSIS_MAX_INPUT_CHARS`).
The `Field` constraints (`gt=0`) and the `Literal` choices are enforced at
that moment: a bad value raises `ValidationError` *before a single route can serve
traffic* — that's why the tests assert on startup failure rather than request-time
behaviour. `get_settings()` wraps the whole thing in `@lru_cache`, so the environment
is read exactly once per process — and tests get one obvious thing to clear between
cases. **The tool's job in one line:** turn untyped strings from the OS into typed,
validated Python objects, or fail loudly at boot.

### Config profiles: dev / prod / test

`STRINGANALYSIS_PROFILE=dev|prod|test` makes `Settings` also read
`config/<profile>.env` — three committed examples of the same code running under
different environments (`dev.env`: DEBUG logs; `prod.env`: INFO + JSON logs;
`test.env`: 50-char limit, quiet logs). The wiring is pydantic-settings'
`settings_customise_sources` hook: it prepends a `DotEnvSettingsSource` for the
profile file *between* real env vars and `.env`, giving the layer order
**init kwargs > env vars > profile file > `.env` > defaults**. An unknown profile
name raises `ValueError` at construction — the same fail-loudly-at-boot rule as
every other bad setting. `docker-compose.yml` ships with `STRINGANALYSIS_PROFILE=prod`
so the container runs the production profile out of the box; real env vars still win,
which is how CI and ad-hoc runs override anything. `tests/test_config.py` pins all
seven of these behaviours.

## 3. `app/models.py` — the public JSON contract

> **In plain words:** these schemas are the shape of the conversation — what may be
> asked for and what will always be answered. Both sides code against them, and the
> same definitions generate the interactive `/docs` page.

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

### How the tools show up in this file: pydantic, mechanically

Each class is a set of *annotations* (`text: str`, `processing_ms: float`) that
pydantic turns into runtime rules at call time. Incoming: FastAPI validates the body
against `AnalyzeRequest` — a missing or wrong-typed `text` produces a field-precise
`ValidationError`, which the app's handler turns into the 422 envelope (the `analyses`
query parameter is checked separately against the registry). Outgoing:
`AnalyzeResponse` and `ResponseMeta` shape the response JSON and pin its types and
key order. The same annotations also generate the OpenAPI schema, so `/docs` is
*built from these classes* — the documentation cannot drift from the code. **The tool's
job in one line:** one declaration that validates input, shapes output, and documents
the API.

## 4. `app/errors.py` — one shape for every failure

> **In plain words:** no matter how something breaks, the answer looks the same — a
> small JSON `error` object with a code and a human message. Clients never have to
> guess what failed or parse exceptions.

```python
class ErrorCode:
    """Stable machine-readable error codes (part of the public contract)."""

    VALIDATION_ERROR = "validation_error"
    INPUT_TOO_LARGE = "input_too_large"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    INTERNAL_ERROR = "internal_error"
    # Fallback for Starlette statuses not individually mapped (e.g. 400).
    HTTP_ERROR = "http_error"


class ApiError(Exception):
    """Expected, client-facing failure, rendered by the handler in app/main.py."""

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

### How the tools show up in this file: FastAPI's exception dispatch, mechanically

When *anything* escapes a route function, FastAPI consults a handler table keyed by
exception class. `_register_error_handlers` populates that table with four entries:
`ApiError` (its own status + envelope), `RequestValidationError` (pydantic's 422),
`StarletteHTTPException` (framework-generated 404/405/…), and a catch-all
`Exception` (500, with the real message replaced by a fixed string). Each handler is
a plain async function taking `(request, exc)` and returning a JSON `Response` —
which is why *every* failure leaves through the same door wearing the same envelope.
**The tool's job in one line:** guarantee that no exception can ever escape as a raw
stack trace or an inconsistent error shape.

## 5. `app/analysis.py` — the pure domain

> **In plain words:** the counting brain. Pure arithmetic on strings — no web, no
> files, no state — so it can be tested like arithmetic and reused anywhere.

Every analysis is a side-effect-free function of the text. Full file:

```python
"""Pure string-analysis functions: text in, JSON-serialisable result out.

Side-effect free and web-layer free, so they unit-test in isolation. Adding an
analysis = one function here + one ``ANALYSIS_DESCRIPTIONS`` entry."""

import re
from collections import Counter
from collections.abc import Callable
from functools import partial
from typing import Any

from app.config import Settings

# "word" for top_words: unicode letters/digits, apostrophes inside ("don't" =
# one token), underscores excluded.
_WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)*")

# sentence end: .!? followed by whitespace/end — the lookahead keeps "3.14"
# from counting as a full stop.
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
    """Sentences by terminating punctuation; non-empty text without one counts
    as a single sentence."""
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
    """The ``n`` most frequent words, case-insensitive; ties broken by first
    appearance (``Counter.most_common`` behaviour)."""
    counts = Counter(_WORD_RE.findall(text.lower()))
    return [{"word": word, "count": count} for word, count in counts.most_common(n)]


# source of truth for valid analysis names (error details + OpenAPI docs)
ANALYSIS_DESCRIPTIONS: dict[str, str] = {
    "word_count": "Number of words in the text.",
    "char_count": "Total and non-whitespace character counts.",
    "sentence_count": "Number of sentences (punctuation-based approximation).",
    "reading_time": "Estimated reading time in minutes.",
    "top_words": "The most frequent words, with counts.",
}


def build_analyses(settings: Settings) -> dict[str, Callable[[str], Any]]:
    """Bind config-dependent analyses (reading speed) to callables — config is
    injected here, never read globally, so the functions stay pure."""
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

### How the tools show up in this file: the stdlib, mechanically

`re` compiles regex patterns *once at module level* (`_WORD_RE`, sentence splitter) —
compilation is the expensive part, so hoisting it to import time amortises it across
every request. `collections.Counter` is a dict that counts hashables: `Counter(words)`
plus `.most_common(n)` is a frequency ranking with no loops written by hand.
`functools.partial` freezes extra arguments into a new callable, so the registry can
expose a uniform `fn(text) -> value` signature even though the underlying functions
take different arguments. Every function here is *pure* — same input, same output,
no I/O, no globals — which is exactly why the unit tests call them directly and why
the 500 test can monkeypatch one of them. **The tool's job in one line:** compute
answers with the smallest possible machinery.

## 6. `app/main.py` — the web layer

> **In plain words:** the receptionist. Requests come in at the door, the size guard
> turns away oversized ones, the brain does the counting, and every answer — success
> or failure — leaves through the same exit, and every one of them leaves a
> log line behind.

Structure, top to bottom: module docstring (how to run it) → imports (including the
five schemas from `app/models.py`) → `VERSION`, `STATIC_DIR`, logger →
`create_app()` factory → routes → middleware registration → error handlers →
`app = create_app()`.

### The factory

```python
def create_app(settings: Settings | None = None) -> FastAPI:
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

`_configure_logging(level, fmt)` runs inside the factory, before any request, so the
configured level and format apply from the very first line logged — and it guards on
the root logger so repeated factory calls (tests) don't fight over handlers.

### What gets logged (and what never does)

```python
logger.info(
    "analyze ok chars=%d analyses=%s processing_ms=%.2f",
    len(body.text),
    ",".join(requested),
    elapsed_ms,
)
```

Analysis names, character count, duration — never the text itself. The same for error
paths: a failure logs status/code/limit but not content. That is both a privacy and a
log-volume decision (DECISIONS #12).

### Structured JSON logs

`STRINGANALYSIS_LOG_FORMAT=json` swaps the root logger's formatter for
`JsonLogFormatter`: one JSON object per line (`ts`, `level`, `logger`, `message`,
plus `request_id` and `exception` when present) — machine-greppable output a log
shipper can ingest directly. The default stays `text` so a developer's terminal
remains human-readable. The choice is validated at startup like every other setting.

### How the tools show up in this file: FastAPI's machinery, mechanically

`create_app()` builds a *fresh* `FastAPI` instance per call — the factory pattern
means tests construct an app with test settings without touching module globals.
The `@app.post` / `@app.get` decorators register each function in Starlette's routing
table (path + HTTP method → handler). For a matched request, FastAPI inspects the
handler's signature: a pydantic-typed parameter means *validate the JSON body*,
`Query(...)` defaults mean *parse and coerce query parameters*, and `Depends` would
mean *inject a shared dependency* (unused here — deliberately kept simple).
`app.add_middleware` wraps the ASGI call chain: each middleware receives the request
plus a `call_next` callable, so the size guard can run *before* any route sees the
body — rejecting early is the entire point. `FileResponse` streams `index.html` off
disk; `JSONResponse` serialises envelopes. **The tool's job in one line:** own the
HTTP surface — routing, validation wiring, middleware ordering — so every route
function stays a few lines of pure logic.

## 7. `static/index.html` — the UI for non-developers

> **In plain words:** a single page a non-developer can use — type text, pick
> counts, press a button. No build step, no framework, works offline once served.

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

### How the tools show up in this file: the browser's APIs, mechanically

`fetch()` is promise-based: `await fetch("/analyze", { method, headers, body })`
resolves when the response headers arrive, and `.json()` parses the body — so the
whole call reads as sequential code even though it's asynchronous. The page builds
every result row with `document.createElement` + `element.textContent` +
`appendChild`: textContent inserts a *text node*, so a pasted `<script>` tag stays
an inert string forever — innerHTML would *parse* markup, which is the XSS hole the
e2e test proves closed. "Copy JSON" is `JSON.stringify(lastResponse, null, 2)` plus
the Clipboard API. The error branch reads `data.detail.message`, so UI failures show
exactly the envelope the API produced. **The tool's job in one line:** give
non-developers a surface, built from three plain web technologies with no framework
to audit.

## 8. `tests/` — what the 72 tests prove

> **In plain words:** a safety net — 68 fast tests that need no server, plus 4 that
> drive a real browser against the real page. Default runs skip the browser ones.

Three files. `tests/test_analysis.py` and `tests/test_api.py` run with plain
`uv run pytest tests -q` (no running server; the e2e marker is deselected by
default).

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
- **JSON logs**: `JsonLogFormatter` emits one parseable object per line with
  `request_id`/`exception` fields; a bad `LOG_FORMAT` value fails validation.

`tests/test_ui_e2e.py` — the browser tests (Playwright, marked `e2e`):

- A fixture starts a real uvicorn on a free port with `STRINGANALYSIS_MAX_INPUT_CHARS=50`
  and polls `/health` until it answers — the page under test is the real one.
- Bootstrap: the analysis checkboxes are built from `/health`'s catalogue (five of
  them) and the live counter shows the configured limit.
- Happy path: submitting text shows the results card with one labelled row per
  selected analysis and the "N chars analysed" meta line.
- XSS: `<img src=x onerror=window.__pwned=1>` renders as inert text — no dialog, no
  `window.__pwned`. This is the assertion that used to rest on code inspection.
- Limit UX: over-limit input turns the counter red and disables the button; deleting
  back under the limit re-enables it.

They run with `uv run pytest -m e2e -q` (needs `uv run playwright install chromium`
once) and in the main CI job alongside lint + API tests.

What is *not* covered (and why): real chunked-transfer abuse (needs a live socket —
documented honestly in the README) and load/performance (single-user app; uvicorn
default worker is adequate).

### How the tools show up in this file: pytest and Playwright, mechanically

`TestClient(app)` speaks the ASGI protocol *in-process* — no socket, no port,
milliseconds per test; the `client` fixture wires it to an app built from test
settings (`max_input_chars=50`). Fixtures are injected by parameter name, so a test
asking for `client` gets one without constructing anything. Markers select:
`pyproject.toml`'s `addopts = ["-m", "not e2e"]` skips browser tests by default;
`uv run pytest -m e2e` runs only those. `monkeypatch.setattr` swaps
`app.analysis.word_count` for a raiser mid-test — proving the 500 handler fires
without taking the server down. In the e2e file, Playwright launches a real Chromium:
`page.goto` / `page.fill` / `page.click` drive it like a user, and locators
(`get_by_role`, `get_by_text`) find elements the way a person would — assertions read
the live DOM, so they catch JS breakage that API tests structurally cannot see.
**The tools' job in one line:** prove the *service* works (pytest) and prove the
*page* works (Playwright), without either needing the other.

## 9. `Dockerfile` + `docker-compose.yml` — production packaging

```dockerfile
# syntax=docker/dockerfile:1

FROM python:3.13-slim AS build
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-install-project   # dependency layer (cached)
COPY . .
RUN uv sync --frozen --no-dev --no-editable # install app + deps (non-editable)

FROM python:3.13-slim AS runtime
WORKDIR /app
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
COPY --from=build /opt/venv /opt/venv
COPY app ./app
COPY static ./static
COPY config ./config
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

### How the tools show up in this file: Docker's machinery, mechanically

Every Dockerfile instruction produces a *layer* — a cached filesystem delta — and
layers are reused until their inputs change. That's why `COPY pyproject.toml
uv.lock ./` + `uv sync --frozen` come *before* `COPY . .`: editing app code never
re-installs dependencies. It's a two-stage build: the `build` stage installs the
virtualenv, the `runtime` stage copies only what a running service needs (app +
venv) — smaller image, smaller attack surface. `USER appuser` drops privileges so a
compromised container can't write as root. `HEALTHCHECK` makes Docker itself poll
`/health` every 30s with a tiny Python probe; `docker-compose.yml` adds the port
mapping, env passthrough, and `restart: unless-stopped`. The CI `docker` job builds
this image and smoke-tests it from inside. **The tools' job in one line:** make "runs
in production" a reproducible artifact instead of a promise.

## 10. Running it

```bash
# local dev
uv sync
uv run uvicorn app.main:app --reload

# tests / lint
uv run pytest tests -q          # 68 fast tests; e2e deselected by default
uv run pytest -m e2e -q         # browser tests (needs: uv run playwright install chromium)
uv run ruff check .

# production-shaped
docker compose up --build
# → http://localhost:8000        (UI)
# → http://localhost:8000/docs   (interactive API docs)
# → http://localhost:8000/health (status, version, limit, catalogue)
```

### How the tools show up in this section: uv and uvicorn, mechanically

`uv run uvicorn app.main:app --reload` does three things in order: uv checks `.venv`
against `uv.lock` (installing anything missing or out of date), then execs uvicorn
*inside that environment*. Uvicorn binds the TCP port, parses raw HTTP into ASGI
messages, and calls the app object — `app.main:app` means "module `app.main`,
attribute `app`". `--reload` watches `.py` files and restarts the worker on change:
a dev convenience the Dockerfile `CMD` deliberately omits. For the container path,
`docker compose up --build` rebuilds the image from scratch and runs it with the
compose settings; `docker compose logs -f string-analysis` streams the same stdout
log lines the local console shows. **The tools' job in one line:** get the exact
locked environment running the exact app object, in dev or in production.

## 11. Known limits and next steps

Of the original next-steps list, browser tests (Playwright e2e) and structured
logging are done, and the CI pipeline arrived with them; a `/metrics` endpoint was
built and then removed at the owner's request — logs-to-stdout is the observability
story. What remains is an honest list —
also in the README's Known limits — because knowing your own limits *is* part of the
senior signal:

1. **Chunked-transfer body-size cap** — needs reverse-proxy/ASGI-server config; the
   app-side limit is still enforced, just after buffering (see §6 caveat).
2. **Auth/rate limiting** — single-user app by scope; would be the first addition for
   any real audience.
3. **Digest pinning** for full reproducibility (see §9).
4. **Product features from user feedback**: CSV export, saved analyses/history,
   multi-language reading-speed assumptions, copy-per-result.
