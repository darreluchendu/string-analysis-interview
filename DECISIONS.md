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
  `method_not_allowed`, `internal_error`) and correct HTTP statuses.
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
- **Chose:** pytest, both layers — 55 tests. Unit: every analysis function against
  edge inputs (empty, whitespace-only, unicode, punctuation traps like `3.14`, tie
  ordering). Integration via `TestClient`: routing, query-param rules (unknown/empty/
  missing/duplicates/case), both size-limit layers, envelope shape on every error
  class, health, UI serving, and no-internal-leak on 500.
- **Why:** unit tests pin the *semantics* of each analysis cheaply; integration tests
  prove the *HTTP contract* users actually see. Together they cover the brief's
  "happy paths, edge cases, validation, size limits" with no gaps I'd be asked about.
- **Trade-off accepted:** no true browser e2e in this repo — named as a next step.
- **Revisit if:** UI interactions grow past a single form post → Playwright smoke test
  in CI (the natural "what I'd do next" answer).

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
