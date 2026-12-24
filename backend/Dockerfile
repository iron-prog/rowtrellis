FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /uvx /bin/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_LINK_MODE=copy
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
COPY alembic.ini ./
COPY migrations ./migrations
RUN uv sync --locked --no-dev --no-editable \
    && groupadd --system dataguard \
    && useradd --system --gid dataguard --no-create-home dataguard \
    && mkdir -p /data && chown dataguard:dataguard /data
ENV PATH="/app/.venv/bin:$PATH" DATAGUARD_STORAGE_DIR=/data
USER dataguard
EXPOSE 8000
CMD ["uvicorn", "dataguard.api:app", "--host", "0.0.0.0", "--port", "8000"]
