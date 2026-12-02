# Stage Node : vide pour l'instant, il construira la PWA de frontend/ (ADR 0002).
FROM node:24-slim AS frontend
WORKDIR /frontend
RUN mkdir -p dist

# Stage de build Python : dépendances puis projet, dans un venv autonome.
FROM python:3.13-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# Image d'exécution : une image, plusieurs commandes (web, migrate, puis worker...).
FROM python:3.13-slim AS runtime
RUN useradd --system --uid 10001 --home-dir /app assistant
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --from=frontend /frontend/dist /app/frontend/dist
COPY alembic.ini ./
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
USER assistant
EXPOSE 8000
CMD ["uvicorn", "assistant_emploi.web.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
