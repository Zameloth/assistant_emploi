"""Authentification par l'identité Tailscale et protection CSRF (ADR 0003)."""

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from assistant_emploi.config import Settings

journal = logging.getLogger(__name__)

EN_TETE_IDENTITE = "Tailscale-User-Login"
IDENTITE_DEV = "dev"
# Liste fixe : healthcheck Docker et scrape Prometheus. Rien d'autre n'est exempté.
METHODES_SURES = frozenset({"GET", "HEAD", "OPTIONS"})
CHEMINS_EXEMPTES = frozenset({"/healthz", "/metrics"})


def _meme_origine(request: Request) -> bool:
    """`Sec-Fetch-Site` fait foi ; sans lui (vieux navigateur, client non-navigateur), repli sur
    la comparaison de `Origin` avec l'hôte de la requête. Sans aucun des deux : refus."""
    site = request.headers.get("Sec-Fetch-Site")
    if site is not None:
        return site == "same-origin"
    origine = request.headers.get("Origin")
    return (
        origine is not None and origine == f"{request.url.scheme}://{request.headers.get('host')}"
    )


def _est_json(request: Request) -> bool:
    type_media = request.headers.get("Content-Type", "").split(";")[0].strip().lower()
    return type_media == "application/json"


def installer_securite(app: FastAPI, settings: Settings) -> None:
    if settings.auth_mode == "demo":
        raise RuntimeError(
            "AUTH_MODE=demo n'est pas implémenté : démarrage refusé (échec fermé, ADR 0003)"
        )
    dev = settings.auth_mode == "dev"
    if dev:
        journal.warning("AUTH_MODE=dev : identité fixe, aucune authentification. Local seulement.")

    @app.middleware("http")
    async def securite(request: Request, call_next):
        if request.url.path in CHEMINS_EXEMPTES:
            return await call_next(request)
        if dev:
            request.state.identite = IDENTITE_DEV
        else:
            identite = request.headers.get(EN_TETE_IDENTITE)
            if not settings.tailscale_login or identite != settings.tailscale_login:
                return JSONResponse({"detail": "Accès refusé"}, status_code=403)
            request.state.identite = identite
        if request.method not in METHODES_SURES:
            if not _meme_origine(request):
                return JSONResponse({"detail": "Requête cross-site refusée"}, status_code=403)
            if not _est_json(request):
                return JSONResponse({"detail": "application/json requis"}, status_code=415)
        return await call_next(request)
