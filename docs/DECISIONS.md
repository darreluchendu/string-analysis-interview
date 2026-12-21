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
  layer is plain synchronous pure functions; route handlers are `async def` but contain
  no awaits and do not perform I/O.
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
- **Chose:** 10,000 characters, enforced by the route's decoded-string length check.
  The check also covers chunked requests with no `Content-Length` header.
- **Why:** characters are the unit users understand ("several pages of text"); the bound
  keeps parse time and memory predictable; the route returns 413 for over-limit text.
- **Trade-off accepted:** char-based limits do not directly cap wire bytes. Requests
  are assembled before the route check; a reverse proxy or streaming ASGI guard is
  still needed for strict pre-read abuse protection.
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
- **Chose:** FastAPI/Starlette's standard HTTP behavior and `detail` field.
- **Why:** the project needs no custom error module for its small contract. 413
  represents an over-limit text; Pydantic and malformed JSON use 422.
- **Trade-off accepted:** clients receive framework-shaped validation details rather
  than custom machine-readable codes.
- **Revisit if:** the API grows many consumers → add RFC 9457 or a bespoke typed
  envelope with stable codes.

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
  (pure domain), `config.py` (settings), `models.py`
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
- **Chose:** pytest, both layers — 58 default tests plus 5 Playwright e2e tests.
  Unit: every analysis function against
  edge inputs (empty, whitespace-only, unicode, punctuation traps like `3.14`, tie
  ordering). Integration via `TestClient`: routing, query-param rules (unknown/empty/
  missing/duplicates/case), exact-size and over-limit behavior, health, and UI serving.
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
  (`MAX_INPUT_CHARS`, `READING_WPM`); `.env` is supported locally; stdlib logging
  records route metadata.
- **Why:** 12-factor — identical code in dev/test/prod, config changes without a
  rebuild (the answer to "how do you bump the limit in production?"). Pydantic
  validates/coerces at startup, so a bad value fails loudly at boot, not at 3am.
  Logging discipline: request metadata only (char count, analyses, ms) — **user text is
  never logged** (privacy by default).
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

1. **Escaped-Unicode limit coverage (MED).** A JSON-escaped CJK string decodes before
   the route character check. A 10,000-character text is accepted and its
   `meta.input_chars` is 10,000. The API has no separate pre-read byte guard.
2. **`top_words` mangled non-ASCII words (MED).** The word regex was ASCII-only
   (`[a-z0-9']+`), so "café" counted as "caf". Fixed: unicode-aware pattern
   (`[^\W_]+(?:'[^\W_]+)*` — letters/digits incl. accents, apostrophes kept, no
   underscores). Regression test added. Exactly the failure mode review is for: 55
   tests passed because none covered unicode in *that* function.
3. **README example response was wrong** (`input_chars: 44`, actual 38) — an
   interviewer running the README's own curl would catch it.
4. **Config accepted nonsense** (`max_input_chars=0`) despite the "fails loudly" claim
   → `Field(gt=0)` on both numeric settings; tests added.
5. **Doc claims should match the implementation:** the route owns the character limit,
   the UI bootstraps from `/health`, punctuation-only text follows the heuristic, and
   Docker/uv tags remain as declared in the repository files.

**Lesson:** both substantive bugs survived a green test suite — the fix was code *and*
the missing test class. Review isn't optional.

## Session 2 (2026-12-18): ops + testing round

13. **Standard logging.** The current app uses Python's `logging` module for route
    metadata; submitted text is not logged. No structured-log environment switch or
    JSON formatter is implemented in the current code.
14. **No metrics endpoint.** The current app does not expose `/metrics` or collect
    Prometheus-style counters. Operational telemetry is limited to logs and
    `/health` until a concrete deployment collector requires more.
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
19. **Test/CI scope.** Playwright remains opt-in by the `e2e` marker; the default
    pytest suite is server-free. CI runs both browser and Docker smoke coverage.
20. **Current observability scope.** The app logs processing metadata, exposes
    `/health`, and does not maintain Prometheus metrics or JSON-log formatting.
    Those capabilities are possible future additions, not implied current features.

### 21 Config profiles: dev / prod / test (2026-12-18)

**Decision:** `STRINGANALYSIS_PROFILE=dev|prod|test` selects a committed env file
from `config/` (`dev.env`: DEBUG; `prod.env`: 10,000-char limit; `test.env`: 50-char limit). Wired via pydantic-settings' `settings_customise_sources`,
inserted between real env vars and `.env`: precedence is
**init kwargs > env vars > profile file > `.env` > defaults**. An unknown profile
raises `ValueError` at construction — fail loudly at boot, the same rule as every
other bad setting. `docker-compose.yml` ships `STRINGANALYSIS_PROFILE=dev` as a literal.
`max_input_chars` was already env-driven (`STRINGANALYSIS_MAX_INPUT_CHARS`,
default 10k); the profiles make per-environment values explicit and visible, and
the UI bootstraps its character counter from `/health`, so whatever limit a
deployment picks surfaces in the UI without a code change.
**Options considered:** separate settings classes per environment (rejected:
duplication and drift); a uvicorn `--profile` flag (rejected: settings must load
identically for tests, scripts, and any ASGI server — an env var works everywhere);
envsubst in compose (rejected: adds tooling for one value).
**Verification:** `tests/test_config.py` pins defaults, profiles, precedence, and
unknown-profile rejection.

### 22 README: Logs section folded into Configuration (2026-12-18, revised same day)

**Decision:** user call — the standalone `## Logs` section was removed; **Configuration**
keeps a single paragraph (logs go to stdout only; user text is never logged). The full
logging story stays in the walkthrough (§6).
**Correction:** no `STRINGANALYSIS_LOG_FORMAT` setting is implemented in the current
code. Only the numeric input and reading-speed settings are environment fields.
**Trade-off:** log-shape details per deployment are one hop away instead of a dedicated
README section; accepted for brevity.

## How each decision maps to code and tools

Cross-reference for the walkthrough (section numbers refer to `walkthrough.md`):

| Decision | Tool involved | Where it lives in code | Walkthrough |
|---|---|---|---|
| 1 FastAPI | FastAPI/Starlette — routing, ASGI | `app/main.py` factory + routes | §6 |
| 2 README assumptions | git/GitHub hosting | `README.md` | §0 |
| 3 Analysis set | pure stdlib (`re`, `collections.Counter`) | `app/analysis.py` registry | §5 |
| 4 Size limit | pydantic-settings (`MAX_INPUT_CHARS`) | `app/config.py`, route character check | §2, §6 |
| 5 Query style | CSV param validated against the analysis registry (422 lists valid names) | `app/main.py` `_parse_requested_analyses` + `ANALYSIS_DESCRIPTIONS` | §5, §6 |
| 6 Error handling | FastAPI/Starlette HTTP exceptions | `app/main.py` | §4, §6 |
| 7 UI approach | browser DOM/fetch (no framework) | `static/index.html` | §7 |
| 8 Structure | layered web → domain → config | `app/` package layout | §0 |
| 9 Testing | pytest fixtures/markers + Playwright | `tests/` | §8 |
| 10 Containerisation | Docker layers, multi-stage, HEALTHCHECK | `Dockerfile`, `docker-compose.yml` | §9 |
| 11 Config/logging | pydantic-settings + stdlib logging | `app/config.py`, `app/main.py` | §2, §6 |
| 12 Dependency tooling | uv lockfile (`uv sync --frozen`) | `uv.lock`, `pyproject.toml` | §1 |
| 13 Standard logs | stdlib `logging` | `app/main.py` | §6 |
| 14 Metrics scope | none implemented | `/health` only | §6, §11 |
| 15 E2E marker | pytest markers + Playwright chromium | `tests/test_ui_e2e.py`, `pyproject.toml` addopts | §8 |
| 16 CI | GitHub Actions runners/jobs | `.github/workflows/ci.yml` | §1 |
| 17 Docs location | git repo structure | `docs/` in-repo; sources in notes dir | — |
| 18 Comment minimisation | ruff format (style enforced by tool) | repo-wide | §1 |
| 21 Config profiles | pydantic-settings `settings_customise_sources` + `config/*.env` files | `app/config.py`, `config/`, `docker-compose.yml`, `tests/test_config.py` | §2 |
| 22 README Logs removal | doc structure (author preference) | `README.md` Configuration section | §0 |
