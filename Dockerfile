FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SITADEL_NOINDEX=1 \
    PORT=8080

WORKDIR /app

# Vérifie le support SQLite R-Tree requis par sitadel_map.db
RUN python -c "import sqlite3; c=sqlite3.connect(':memory:'); c.execute('CREATE VIRTUAL TABLE t USING rtree(id,x0,x1,y0,y1)')"

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY backend/pyproject.toml backend/uv.lock /app/backend/
RUN uv sync --directory /app/backend --frozen --no-dev
RUN uv run --no-sync --directory /app/backend python -c "import duckdb; c=duckdb.connect(); c.execute('INSTALL httpfs;')"

COPY docs_sdes /app/docs_sdes
COPY frontend /app/frontend
COPY backend/app /app/backend/app
COPY backend/scripts /app/backend/scripts

RUN mkdir -p /app/backend/.cache /app/backend/data

EXPOSE 8080

CMD ["sh", "-c", "uv run --no-sync --directory /app/backend uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
