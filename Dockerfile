# The API image. Built by docker-compose.yml.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

# Dependencies first, in their own layer: they change rarely, so a code change reuses this
# layer instead of reinstalling everything.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY alembic ./alembic
COPY alembic.ini ./
RUN uv sync --frozen --no-dev

# Don't run as root inside the container.
RUN useradd --create-home app
USER app

ENV JOBQUEUE_HOST=0.0.0.0 \
    JOBQUEUE_PORT=8000
EXPOSE 8000

# Bring the database schema up to date, then start the server.
CMD ["sh", "-c", "alembic upgrade head && jobqueue-api"]
