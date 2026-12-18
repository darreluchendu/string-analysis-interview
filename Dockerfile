# syntax=docker/dockerfile:1

########## Build stage: install dependencies into a virtualenv ##########
# Dependencies are resolved from the frozen lockfile in their own layer, so
# code changes do not re-download/re-resolve anything (fast rebuilds).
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
# Run as an unprivileged user — a container escape should not be root.
RUN useradd --create-home --uid 10001 appuser
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["/opt/venv/bin/python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"]
CMD ["/opt/venv/bin/python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
