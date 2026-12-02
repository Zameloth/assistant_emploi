"""Mise en file de travaux depuis web (la file est celle de procrastinate)."""

from fastapi import APIRouter
from procrastinate import App
from pydantic import BaseModel

from assistant_emploi.worker.app import NOM_TRAVAIL_DEMO


class DemandeDemo(BaseModel):
    nom: str


def routeur_travaux(file: App) -> APIRouter:
    routeur = APIRouter(prefix="/travaux")

    @routeur.post("/demo", status_code=202)
    async def enfiler_demo(demande: DemandeDemo) -> dict[str, int]:
        identifiant = await file.configure_task(name=NOM_TRAVAIL_DEMO).defer_async(nom=demande.nom)
        return {"id": identifiant}

    return routeur
