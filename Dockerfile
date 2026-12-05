# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
WORKDIR /app

# Dev/test image: all dependency groups; the source is bind-mounted at /app.
FROM base AS dev
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project

# Runtime image: no dev deps, source baked in.
FROM base AS runtime
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md alembic.ini ./
COPY src ./src
COPY migrations ./migrations
RUN uv sync --locked --no-dev
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn fisopay.main:app --host 0.0.0.0 --port 8000"]
