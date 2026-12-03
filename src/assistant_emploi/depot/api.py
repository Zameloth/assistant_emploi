"""API HTTP interne du service Dépôt, pour le worker et le web (réseau du Projet seulement)."""

import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from assistant_emploi.depot.facade_mcp import creer_facade_mcp
from assistant_emploi.depot.fichiers import (
    Attentes,
    Coordonnees,
    DepotFileError,
    EntrepriseCible,
    FicheProjet,
    SuiviCandidature,
)
from assistant_emploi.depot.port import CommitInconnu, Modifications
from assistant_emploi.depot.service import ServiceDepot

logger = logging.getLogger(__name__)

SHA = re.compile(r"[0-9a-f]{7,40}")


def create_app(service: ServiceDepot) -> FastAPI:
    """L'API interne et, sur le même port, la façade MCP des agents (`/mcp`, lecture seule)."""
    mcp_app = creer_facade_mcp(service).streamable_http_app(streamable_http_path="/mcp")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with mcp_app.router.lifespan_context(mcp_app):
            yield

    app = FastAPI(title="Service Dépôt", lifespan=lifespan)

    @app.exception_handler(DepotFileError)
    def fichier_invalide(_: Request, erreur: DepotFileError) -> JSONResponse:
        logger.error("Dépôt emploi : %s", erreur)
        return JSONResponse(
            {
                "erreur": "fichier_invalide",
                "chemin": str(erreur.chemin),
                "detail": "fichier du Dépôt emploi invalide : voir les journaux du service Dépôt",
            },
            status_code=500,
        )

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        """Vivacité seulement : un conflit se lit dans `/etat` et `/metrics`, pas ici."""
        if not service.clone_valide():
            return JSONResponse({"status": "clone invalide"}, status_code=503)
        return JSONResponse({"status": "ok"})

    @app.get("/etat")
    def etat() -> dict[str, object]:
        etat = service.etat()
        return {
            "bloque": etat.bloque,
            "branche_conflit": etat.branche_conflit,
            "commits_en_attente": etat.commits_en_attente,
        }

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics() -> str:
        etat = service.etat()
        return (
            "# HELP depot_ecritures_bloquees 1 si un conflit au rebase bloque les écritures.\n"
            "# TYPE depot_ecritures_bloquees gauge\n"
            f"depot_ecritures_bloquees {int(etat.bloque)}\n"
            "# HELP depot_commits_en_attente Commits locaux pas encore poussés.\n"
            "# TYPE depot_commits_en_attente gauge\n"
            f"depot_commits_en_attente {etat.commits_en_attente}\n"
        )

    @app.get("/attentes")
    def attentes() -> Attentes:
        return service.attentes()

    @app.get("/entreprises-cibles")
    def entreprises_cibles() -> list[EntrepriseCible]:
        return service.entreprises_cibles()

    @app.get("/coordonnees")
    def coordonnees() -> Coordonnees:
        return service.coordonnees()

    @app.get("/fiches-projet")
    def fiches_projet() -> list[FicheProjet]:
        return service.fiches_projet()

    @app.get("/candidatures/suivis")
    def suivis() -> dict[str, SuiviCandidature]:
        return service.suivis()

    @app.get("/modifications")
    def modifications(depuis: str | None = None) -> Modifications:
        if depuis is not None and not SHA.fullmatch(depuis):
            raise HTTPException(400, "depuis : SHA hexadécimal de 7 à 40 caractères attendu")
        try:
            return service.modifications_depuis(depuis)
        except CommitInconnu as erreur:
            raise HTTPException(404, f"commit inconnu : {depuis}") from erreur

    app.mount("/", mcp_app)  # en dernier : les routes ci-dessus ont la priorité
    return app
