# Stage Node : construit la PWA de frontend/ (ADR 0002), copiée ensuite dans l'image d'exécution.
FROM node:24-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend ./
RUN npm run build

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
# git et ssh pour le service Dépôt, seul détenteur du clone du Dépôt emploi (ADR 0001).
RUN apt-get update \
    && apt-get install --yes --no-install-recommends git openssh-client \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --system --uid 10001 --home-dir /app assistant \
    && mkdir /depot /instantanes && chown assistant /depot /instantanes
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --from=frontend /frontend/dist /app/frontend/dist
COPY alembic.ini ./
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
USER assistant
EXPOSE 8000
# Sans proxy-headers : `scope["client"]` est toujours le pair TCP, que SOURCES_IDENTITE filtre
# (ADR 0003) ; aucun X-Forwarded-For, même venu de 127.0.0.1, ne le réécrit.
CMD ["uvicorn", "assistant_emploi.web.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]

# Image du service Dépôt : celle d'exécution, plus TeX Live pour compiler les brouillons du
# Dossier de candidature (ADR 0001). Mêmes paquets Debian minimaux que le job `tests-tex` de la
# CI (environ 2 Go) : seul ce service les porte, web et worker gardent l'image légère.
FROM runtime AS depot
USER root
RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        latexmk texlive-latex-recommended texlive-latex-extra texlive-fonts-extra \
    && rm -rf /var/lib/apt/lists/*
USER assistant
# Sa commande (`python -m assistant_emploi.depot`) est donnée par compose.
