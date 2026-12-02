"""Mise en file de travaux depuis web (la file est celle de procrastinate)."""

from fastapi import APIRouter
from procrastinate import App
from pydantic import BaseModel

from assistant_emploi.travaux import NOM_TRAVAIL_DEMO


class DemandeDemo(BaseModel):
    nom: str


def router(job_queue: App) -> APIRouter:
    travaux_router = APIRouter(prefix="/travaux")

    # TODO(#34) : à protéger (auth, CSRF) quand l'authentification arrivera.
    @travaux_router.post("/demo", status_code=202)
    async def enfiler_demo(demande: DemandeDemo) -> dict[str, int]:
        identifiant = await job_queue.configure_task(name=NOM_TRAVAIL_DEMO).defer_async(
            nom=demande.nom
        )
        return {"id": identifiant}

    return travaux_router
