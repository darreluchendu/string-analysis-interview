# Decision log

Every architectural/design choice behind this solution, in interview-defence format:
**decision → options considered → what I chose → why → trade-off accepted → revisit trigger.**
An HTML version (with the same content, styled for reading) lives in `docs/decisions.html`.

---

## 1. Web framework

- **Options:** FastAPI · Flask · stdlib `http.server`
- **Chose:** FastAPI
- **Why:** auto-generated OpenAPI docs at `/docs` (directly serves "limits clearly
  documented" and makes the meeting demo trivial); pydantic validation is declarative;
  `TestClient` gives real HTTP integration tests without running a server; it is the
  standard production-shaped Python stack in 2026.
- **Trade-off accepted:** third-party dependency, and some "magic" (dependency
  injection, response models) I must be able to explain. Mitigation: the analysis
  layer is plain synchronous pure functions; route handlers are `async def` (the
  middleware must be) but contain no awaits and never block — nothing to reason about
  at event-loop level.
- **Revisit if:** the team standardises on Flask/Django, or a hard dependency-minimal
  requirement appears (then stdlib/Flask, at the cost of hand-rolled validation+docs).

## 2. Users and assumptions (README)

- **Options:** non-technical team members as UI users · developers as primary users · both
- **Chose:** non-technical team members (support/ops/content) for the UI; developers/
  automation for the API.
- **Why:** the user story says "give people who aren't developers a simple way to use
  it". The UI is therefore a paste-box + checkboxes with zero jargon; the API keeps full
  REST purity for programmatic consumers.
- **Trade-off accepted:** a generic persona can blur specifics; mitigated by stating the
  assumption explicitly in the README (as the brief asks) and keeping the UI forgiving
  (live char counter, plain-language errors, sensible defaults).
- **Revisit if:** user feedback names a concrete power-user segment (e.g. analysts who
  want CSV export or saved histories) — that changes the UI roadmap, not the API.

## 3. Analysis set

- **Options considered:** the 5 shipped + `avg_word_length`, `unique_word_ratio`,
  sentiment, language detection
- **Chose:** `word_count`, `char_count`, `sentence_count`, `reading_time`, `top_words`
- **Why:** shows range without bloat — counting, regex (`sentence_count`, `top_words`),
  a config-driven estimate (`reading_time`). Every analysis is a pure function of the
  text → trivially unit-testable and safe to reuse. Adding one is a single registry
  entry; the API validates query params against that registry, so there is no second
  list to keep in sync.
- **Trade-off accepted:** no "wow" analysis (sentiment would need a model/dependency —
  wrong for 2.5h and for a stateless service).
- **Revisit if:** users ask for a specific insight (sentiment, language, PII detection) —
  the registry pattern means each addition is ~10 lines + tests.

## 4. Input size limit

- **Options:** 10,000 characters · 100 KB bytes · 1 MB
- **Chose:** 10,000 characters, enforced in **two layers**:
  1. middleware pre-check on `Content-Length` (byte bound = chars×12 + 4 KiB, sized for
     worst-case JSON escaping) — rejects oversized bodies *before reading/buffering them*;
  2. authoritative character check in the route — also covers chunked requests with no
     Content-Length header.
- **Why:** characters are the unit users understand ("several pages of text"); the bound
  keeps parse time and memory predictable; the two layers show defence-in-depth thinking
  (cheap rejection first, correctness second) and both return 413 in the error envelope.
- **Trade-off accepted:** char-based limits mean byte size varies with unicode (a
  10,000-char CJK text is ~40 KB raw, ~60 KB with `ensure_ascii` escaping); documented,
  and the byte bound accounts for the escaped worst case (12 bytes/char) so valid input
  is never false-rejected. The middleware only guards the Content-Length case by design
  — chunked bodies are buffered until the authoritative route check; an edge body-size
  cap is a named next step.
- **Revisit if:** abuse patterns show memory pressure from many concurrent medium-sized
  requests → move to a byte-based cap enforced while streaming the body.

## 5. Query-parameter style

- **Options:** `?analyses=word_count,top_words` (CSV) · per-analysis flags
  (`?word_count=true&...`)
- **Chose:** CSV list in one `analyses` parameter.
- **Why:** one documented parameter, easy to validate (unknown names rejected with the
  valid list attached), compact for the UI, and extensible without changing the URL
  shape. RESTfully, selection is a view concern — query params are right for it.
- **Trade-off accepted:** less self-documenting per-flag in OpenAPI; mitigated with a
  full description + example on the parameter.
- **Revisit if:** analyses need per-analysis options (e.g. `top_words` with custom *n*) —
  then either structured syntax (`analyses=top_words:10`) or typed query models.

## 6. Error handling

- **Options:** one consistent JSON envelope · framework-default errors
- **Chose:** envelope everywhere: `{"error": {"code", "message", "details?"}}` with
  stable machine-readable codes (`validation_error`, `input_too_large`, `not_found`,
  `method_not_allowed`, `internal_error`, plus an `http_error` fallback) and correct
  HTTP statuses.
- **Why:** clients (including the UI) never have to guess or parse exception text;
  every failure path is assertable in tests; 500s log the full traceback server-side
  and return a generic message — internals never leak (there is a test proving it).
- **Trade-off accepted:** a thin mapping layer from framework exceptions (Starlette
  HTTPException, RequestValidationError) into the envelope; `details` is loosely typed.
- **Revisit if:** the API grows many consumers → RFC 9457 (problem+json) instead of a
  bespoke envelope, for standards-based interoperability.

## 7. UI approach

- **Options:** single static HTML + vanilla JS served by the same app · separate
  React/Vite SPA · server-rendered Jinja form POST
- **Chose:** one `static/index.html`, no build step, served at `/` by the same FastAPI
  app. Features: live char counter against the limit, analysis checkboxes, results
  table, plain-language error banner, copy-JSON button.
- **Why:** the brief says don't over-invest in styling; a buildless page is one file to
  explain, one container to run, and zero frontend tooling risk during a live
  presentation. Key design point: the UI bootstraps from `GET /health` — limit and
  analysis list come from the server at load time (the pre-bootstrap placeholder in the
  HTML is cosmetic), so the UI can never drift from the API contract.
- **Trade-off accepted:** no component model/state management — irrelevant at this size.
- **Revisit if:** the UI grows (histories, saved analyses, multi-user) → a real frontend
  framework, still consuming the same REST API. The API/UI split means no rework below
  the HTTP boundary.

## 8. Project structure

- **Options:** flat `app/` package · src-layout packaging · single `app.py`
- **Chose:** flat package with explicit seams: `main.py` (web layer), `analysis.py`
  (pure domain), `config.py` (settings), `errors.py` (envelope), `models.py`
  (JSON contract), plus `tests/`, `static/`, Docker files at root.
- **Why:** the layering is the story: domain functions are pure and web-free; config is
  injected through a `create_app(settings)` factory instead of read globally, so tests
  run the real app with a 50-char limit (no mocking of internals). Small, walkable,
  no packaging ceremony.
- **Trade-off accepted:** not importable as a library without more packaging work —
  it's a service, not a library.
- **Revisit if:** the analyses become a shared library across services → src-layout +
  proper packaging.

## 9. Testing strategy

- **Options:** pytest unit + integration · integration only · add Playwright e2e
- **Chose:** pytest, both layers — 55 tests at the time *(suite later grew to
  68 API + 4 e2e — see #15, #20)*. Unit: every analysis function against
  edge inputs (empty, whitespace-only, unicode, punctuation traps like `3.14`, tie
  ordering). Integration via `TestClient`: routing, query-param rules (unknown/empty/
  missing/duplicates/case), both size-limit layers, envelope shape on every error
  class, health, UI serving, and no-internal-leak on 500.
- **Why:** unit tests pin the *semantics* of each analysis cheaply; integration tests
  prove the *HTTP contract* users actually see. Together they cover the brief's
  "happy paths, edge cases, validation, size limits" with no gaps I'd be asked about.
- **Trade-off accepted (superseded same day — see #15):** no true browser e2e in this
  repo — named as a next step; since built (4 Playwright tests, run in CI).
- **Revisit if:** UI interactions grow past a single form post → Playwright smoke test
  in CI (the natural "what I'd do next" answer). *(Landed in session 2 — see #15.)*

## 10. Containerisation

- **Options:** hardened multi-stage single image · simple Dockerfile · none
- **Chose:** multi-stage Dockerfile: build stage resolves deps with `uv sync --frozen`
  from the committed lockfile (dependency layer cached; code changes don't re-resolve);
  runtime stage on `python:3.13-slim`, non-root user (uid 10001), `HEALTHCHECK` hitting
  `/health`, `PYTHONUNBUFFERED` for log visibility, `.dockerignore`, compose with a
  `restart: unless-stopped` policy.
- **Why:** the brief says "consider containerisation… due consideration as production".
  This is the boring, standard production shape: small image, reproducible builds,
  least privilege, self-healing health signals.
- **Trade-off accepted:** a few more Dockerfile lines to explain (each one has a
  one-sentence justification above); no gunicorn/multi-worker tuning — uvicorn's single
  process is fine at this scale and I/O-bound workload; scaling = replicas.
- **Revisit if:** deployment targets demand distroless/scratch images, multi-arch
  builds, or orchestration-specific hardening (k8s probes instead of Docker
  HEALTHCHECK — note `/health` already serves that role).

## 11. Config and logging

- **Options:** env vars (pydantic-settings) · config file · hardcoded constants
- **Chose:** env vars with `STRINGANALYSIS_` prefix and safe defaults
  (`MAX_INPUT_CHARS`, `READING_WPM`, `LOG_LEVEL`); `.env` supported locally; stdlib
  logging with configurable level.
- **Why:** 12-factor — identical code in dev/test/prod, config changes without a
  rebuild (the answer to "how do you bump the limit in production?"). Pydantic
  validates/coerces at startup, so a bad value fails loudly at boot, not at 3am.
  Logging discipline: request metadata only (char count, analyses, ms) — **user text is
  never logged** (privacy by default); unexpected errors log full tracebacks
  server-side while clients get the generic envelope.
- **Trade-off accepted:** env vars are strings needing coercion; slightly less
  discoverable than a config file — mitigated by the README table.
- **Revisit if:** settings become numerous/interdependent or need per-env secrets →
  proper config system + secrets manager (Vault/cloud), possibly with file fallback.

## 12. Dependency tooling

- **Options:** uv (pyproject + uv.lock) · pip + requirements.txt
- **Chose:** uv, with `uv.lock` committed; ruff for lint+format; Python ≥3.12
  (developed on 3.13).
- **Why:** the lockfile makes Docker builds reproducible (`--frozen`) and fast
  (`--no-install-project` dependency-layer caching); one tool for deps, run, lint,
  format. `pyproject.toml` remains fully standard, so anyone can read it.
- **Trade-off accepted:** interviewers may not know uv — mitigated by showing plain
  `pyproject.toml`/`uv.lock` and the one-liner `uv sync`.
- **Revisit if:** organisational standard is pip/poetry — the pyproject stays valid.

---

## Minor defaults applied (obvious best practice — vetoable)

- New git repo with small, staged commits (process visibility).
- Endpoints: `POST /analyze`, `GET /health`, `GET /` (UI), auto OpenAPI at `/docs`.
- **No API version prefix yet** (single consumer, pre-1.0): version exposed via
  `/health` + OpenAPI. Revisit trigger: first breaking change → `/v1` or header
  versioning.
- No auth, no rate limiting, no CORS config (same-origin UI). All named as next steps
  with reasoning (auth before exposing beyond the team; rate limiting at the edge/LB).
- Results keyed by analysis name; `meta.processing_ms` + `meta.input_chars` for
  observability without storing anything.
- `top_words` fixed at n=5; ties broken by first appearance (asserted in a test so the
  behaviour is documented, not accidental).
- `sentence_count` is explicitly a punctuation-based approximation (docstring + README).
- Docker base `python:3.13-slim` (minor tag); uv pinned to a minor tag (`0.9`) —
  digest-pinning both images is the next step for full build reproducibility.

---

## Post-review fixes (critical review stage, pre-interview)

*(Numbering: this list has its own 1–5; the running log resumes at 13 in Session 2,
continuing from decision 12.)*

A read-only critical review of the finished solution (fresh eyes on code + docs against
the brief) found real issues; all were fixed, with tests added where behaviour changed:

1. **Size guard false-rejected valid escaped-unicode input (HIGH).** The byte bound
   assumed raw UTF-8 (4 bytes/char), but JSON-escaping clients (Python `json.dumps`
   default) expand non-ASCII to 6–12 bytes/char — a valid 10,000-char CJK text was
   413'd. Fixed: bound is now `chars×12 + 4 KiB` (escape-safe worst case); the route's
   char check remains authoritative. Regression test added (escaped CJK at exactly the
   limit → 200).
2. **`top_words` mangled non-ASCII words (MED).** The word regex was ASCII-only
   (`[a-z0-9']+`), so "café" counted as "caf". Fixed: unicode-aware pattern
   (`[^\W_]+(?:'[^\W_]+)*` — letters/digits incl. accents, apostrophes kept, no
   underscores). Regression test added. Exactly the failure mode review is for: 55
   tests passed because none covered unicode in *that* function.
3. **README example response was wrong** (`input_chars: 44`, actual 38) — an
   interviewer running the README's own curl would catch it.
4. **Config accepted nonsense** (`max_input_chars=0`) despite the "fails loudly" claim
   → `Field(gt=0)` on both numeric settings; tests added.
5. **Doc overclaims corrected:** "never consume server memory" (chunked bodies are
   buffered until the route check — honest caveat + next step now stated); "UI never
   hardcodes" (pre-bootstrap placeholder is cosmetic); "uv pinned" (minor tag, not
   digest). Undocumented edges now documented: repeated `analyses` param (last wins),
   punctuation-only sentence counts as 1, `http_error` fallback code added to the
   contract.

**Lesson:** both substantive bugs survived a green test suite — the fix was code *and*
the missing test class. Review isn't optional.

## Session 2 (2026-12-18): ops + testing round

13. **Structured logging via env switch.** `STRINGANALYSIS_LOG_FORMAT=json` swaps the
    root formatter for a JSON-lines one (`ts`, `level`, `logger`, `message`,
    `request_id`, `exception`); default stays `text` so terminals stay readable.
    Validated as a `Literal` at startup. No structlog dependency — stdlib logging
    covers both formats for this scale.
14. **Hand-rolled Prometheus text on `/metrics`.** *(Superseded same day — see #20.)*
    ~80 lines (`app/metrics.py`)
    instead of `prometheus-client`: one counter + one duration histogram per route,
    buckets 5ms–5s, `_count`/`_sum` lines. Middleware registered last (outermost) so
    the size guard's 413s are counted. Labels never carry user data — unknown paths
    normalise to `route="other"`. Accepted limits: in-process (resets on restart, no
    cross-replica aggregation); a multiprocess client is the step-up if deployment
    shape changes.
15. **E2E via pytest-playwright, opt-in by marker.** Browser tests (`tests/test_ui_e2e.py`,
    4 tests: bootstrap-from-/health, happy path, XSS inertness, limit UX) drive a real
    uvicorn fixture. Marked `e2e` and deselected by default (`addopts = -m "not e2e"`)
    so `pytest` stays server-free; CI runs them in the main `test` job (user
    decision 2026-12-18 — one job, not a dedicated e2e job). Dev-dependency cost:
    Playwright + ~150MB browser cache, not shipped in the image (dev group excluded).
16. **CI pipeline (GitHub Actions, 2 jobs).** `test`: uv sync --frozen, ruff
    check + format --check, pytest, then chromium install + `pytest -m e2e`.
    `docker`: build, run, poll /health, POST /analyze, assert JSON result, stop.
    ubuntu-latest; no secrets needed.
17. **Docs live in-repo under `docs/` (reversed 2026-12-18).** DECISIONS.md,
    walkthrough.md and the interview Q&A are committed to `docs/` in the repo; the
    editable sources and HTML rebuilds stay in `../string-analysis-notes/`. The
    README deliberately carries no links to them — it stays the standalone front
    door (assumptions, structure, known limits), while `docs/` carries the "why"
    journal. Earlier the same day the docs lived outside the repo entirely; the
    author then chose to ship them alongside the code without README changes.
18. **Comment minimisation.** Comments kept only where they carry non-obvious why
    (regression rationale in tests, the two analysis regexes, factory ordering).
    Dockerfile/compose/README trimmed to match.
19. **Tradeoff decisions confirmed (2026-12-18, user).** E2E kept and merged into
    the main CI job. `LOG_FORMAT` default stays `text`. `/metrics` kept — not
    required for logging (they're independent signals) but worth having as an ops
    view; stays unauthenticated at single-container scope. The 4 regression-rationale
    test comments stay. Docs stay out of the repo. Dockerfile stays 2-stage.
    *(The `/metrics` clause was overridden later the same day — see #20. The
    "Docs stay out of the repo" clause was reversed the same day — see #17.)*
20. **`/metrics` removed; logs-to-stdout is the observability story (2026-12-18,
    user).** The metrics endpoint and collector (`app/metrics.py`, the middleware,
    the `/metrics` route, `TestMetrics`) were built in session 2 and then deleted at
    the owner's request: for a single-container service, one structured log line per
    request (accepted → INFO, rejected → WARNING, user text never logged) plus
    `LOG_FORMAT=json` for machine parsing is the whole observability surface. The
    README gained a **Logs** section saying exactly where logs live in each deployment
    shape (uvicorn console / `docker compose logs -f string-analysis` / json format).
    Trade-off accepted: no latency histogram or request counters until real
    multi-replica ops demand them; re-adding a prometheus client is a known, bounded
    step-up. Test suite: 68 API + 4 e2e = 72.

### 21 Config profiles: dev / prod / test (2026-12-18)

**Decision:** `STRINGANALYSIS_PROFILE=dev|prod|test` selects a committed env file
from `config/` (`dev.env`: DEBUG; `prod.env`: INFO + JSON; `test.env`: 50-char
limit, quiet logs). Wired via pydantic-settings' `settings_customise_sources`,
inserted between real env vars and `.env`: precedence is
**init kwargs > env vars > profile file > `.env` > defaults**. An unknown profile
raises `ValueError` at construction — fail loudly at boot, the same rule as every
other bad setting. `docker-compose.yml` ships `STRINGANALYSIS_PROFILE=prod` as a
literal (compose interpolates no `.env` here, and it is not a secret).
`max_input_chars` was already env-driven (`STRINGANALYSIS_MAX_INPUT_CHARS`,
default 10k); the profiles make per-environment values explicit and visible, and
the UI bootstraps its character counter from `/health`, so whatever limit a
deployment picks surfaces in the UI without a code change.
**Options considered:** separate settings classes per environment (rejected:
duplication and drift); a uvicorn `--profile` flag (rejected: settings must load
identically for tests, scripts, and any ASGI server — an env var works everywhere);
envsubst in compose (rejected: adds tooling for one value).
**Verification:** `tests/test_config.py` — 7 tests pin defaults, each profile file,
the precedence order, and unknown-profile rejection. Full suite 68 API tests green;
container verified end-to-end emitting prod-profile JSON log lines.

### 22 README: Logs section folded into Configuration (2026-12-18, revised same day)

**Decision:** user call — the standalone `## Logs` section was removed; **Configuration**
keeps a single paragraph (logs go to stdout only; user text is never logged). The full
logging story stays in the walkthrough (§6).
**Correction:** an earlier draft of this entry told readers to set
`STRINGANALYSIS_LOG_FORMAT=pretty` to flip JSON logs for local viewing — that value
never landed; the accepted values are `text` and `json` (`app/config.py`).
**Trade-off:** log-shape details per deployment are one hop away instead of a dedicated
README section; accepted for brevity.

## How each decision maps to code and tools

Cross-reference for the walkthrough (section numbers refer to `walkthrough.md`):

| Decision | Tool involved | Where it lives in code | Walkthrough |
|---|---|---|---|
| 1 FastAPI | FastAPI/Starlette — routing, ASGI | `app/main.py` factory + routes | §6 |
| 2 README assumptions | git/GitHub hosting | `README.md` | §0 |
| 3 Analysis set | pure stdlib (`re`, `collections.Counter`) | `app/analysis.py` registry | §5 |
| 4 Size limit | pydantic-settings (`MAX_INPUT_CHARS`) | `app/config.py`, size-guard middleware | §2, §6 |
| 5 Query style | CSV param validated against the analysis registry (422 lists valid names) | `app/main.py` `_parse_requested_analyses` + `ANALYSIS_DESCRIPTIONS` | §5, §6 |
| 6 Error handling | FastAPI exception-handler table | `app/errors.py`, `_register_error_handlers` | §4, §6 |
| 7 UI approach | browser DOM/fetch (no framework) | `static/index.html` | §7 |
| 8 Structure | layered web → domain → config | `app/` package layout | §0 |
| 9 Testing | pytest fixtures/markers + Playwright | `tests/` | §8 |
| 10 Containerisation | Docker layers, multi-stage, HEALTHCHECK | `Dockerfile`, `docker-compose.yml` | §9 |
| 11 Config/logging | pydantic-settings + stdlib logging | `app/config.py`, `app/main.py` | §2, §6 |
| 12 Dependency tooling | uv lockfile (`uv sync --frozen`) | `uv.lock`, `pyproject.toml` | §1 |
| 13 JSON logs | `logging.Formatter` subclass | `JsonLogFormatter` in `app/main.py` | §6 |
| 14→20 Metrics removed | (was stdlib-only Prometheus text) | deleted; logs are the story | §6, §11 |
| 15 E2E marker | pytest markers + Playwright chromium | `tests/test_ui_e2e.py`, `pyproject.toml` addopts | §8 |
| 16 CI | GitHub Actions runners/jobs | `.github/workflows/ci.yml` | §1 |
| 17 Docs location | git repo structure | `docs/` in-repo; sources in notes dir | — |
| 18 Comment minimisation | ruff format (style enforced by tool) | repo-wide | §1 |
| 21 Config profiles | pydantic-settings `settings_customise_sources` + `config/*.env` files | `app/config.py`, `config/`, `docker-compose.yml`, `tests/test_config.py` | §2 |
| 22 README Logs removal | doc structure (author preference) | `README.md` Configuration section | §0 |
