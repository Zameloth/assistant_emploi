"""API HTTP interne du service Dépôt, pour le worker et le web (réseau du Projet seulement)."""

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse

from assistant_emploi.depot.fichiers import (
    Attentes,
    EntrepriseCible,
    FicheProjet,
    Profil,
    SuiviCandidature,
)
from assistant_emploi.depot.port import CommitInconnu, Modifications
from assistant_emploi.depot.service import ServiceDepot


def create_app(service: ServiceDepot) -> FastAPI:
    app = FastAPI(title="Service Dépôt")

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        etat = service.etat()
        if etat.bloque:
            return JSONResponse({"status": "conflit", "detail": etat.conflit}, status_code=503)
        return JSONResponse({"status": "ok"})

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics() -> str:
        bloquees = int(service.etat().bloque)
        return (
            "# HELP depot_ecritures_bloquees 1 si un conflit au rebase bloque les écritures.\n"
            "# TYPE depot_ecritures_bloquees gauge\n"
            f"depot_ecritures_bloquees {bloquees}\n"
        )

    @app.get("/attentes")
    def attentes() -> Attentes:
        return service.attentes()

    @app.get("/entreprises-cibles")
    def entreprises_cibles() -> list[EntrepriseCible]:
        return service.entreprises_cibles()

    @app.get("/profil")
    def profil() -> Profil:
        return service.profil()

    @app.get("/fiches-projet")
    def fiches_projet() -> list[FicheProjet]:
        return service.fiches_projet()

    @app.get("/candidatures/suivis")
    def suivis() -> dict[str, SuiviCandidature]:
        return service.suivis()

    @app.get("/modifications")
    def modifications(depuis: str | None = None) -> Modifications:
        try:
            return service.modifications_depuis(depuis)
        except CommitInconnu as erreur:
            raise HTTPException(404, f"commit inconnu : {depuis}") from erreur

    return app
