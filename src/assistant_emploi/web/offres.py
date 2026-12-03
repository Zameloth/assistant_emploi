"""API de création manuelle d'une Offre (URL ou texte collé)."""

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from procrastinate import App
from pydantic import BaseModel, model_validator
from sqlalchemy.orm import Session

from assistant_emploi.collecte.service import InformationsManquantes, enregistrer_offre
from assistant_emploi.config import Settings
from assistant_emploi.db import get_session
from assistant_emploi.travaux import mettre_en_file_adequation

logger = logging.getLogger(__name__)

router = APIRouter()


def get_settings(request: Request) -> Settings:
    """Les réglages injectés dans `create_app` (une seule source de config)."""
    return request.app.state.settings


def get_job_queue(request: Request) -> App:
    return request.app.state.job_queue


async def mettre_en_file_adequation_sans_echec(job_queue: App, offre_id: int) -> None:
    """Met en file l'Adéquation d'une Offre dont l'enregistrement est déjà commité : un échec
    de la file est journalisé, il ne doit pas faire refaire la création."""
    try:
        await mettre_en_file_adequation(job_queue, offre_id)
    except Exception:
        logger.exception("Adéquation de l'Offre %s non mise en file", offre_id)


class OffreManuelle(BaseModel):
    url: str | None = None
    texte: str | None = None
    entreprise: str = ""
    titre: str = ""
    ville: str = ""

    @model_validator(mode="after")
    def _url_ou_texte(self) -> "OffreManuelle":
        if not (self.url or self.texte):
            raise ValueError("une URL ou un texte collé est requis")
        return self


class OffreEnregistree(BaseModel):
    offre_id: int
    apparition_id: int
    creee: bool


@router.post("/offres", response_model=OffreEnregistree, status_code=201)
async def creer_offre(
    body: OffreManuelle,
    response: Response,
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> OffreEnregistree:
    """Crée une Offre à la main ; si elle est déjà connue, ajoute une Apparition (200). Son
    Adéquation est ensuite mise en file (sans effet si l'Offre est déjà évaluée)."""
    enregistree = await run_in_threadpool(_enregistrer, body, session, settings)
    if not enregistree.creee:
        response.status_code = 200
    await mettre_en_file_adequation_sans_echec(job_queue, enregistree.offre_id)
    return enregistree


def _enregistrer(body: OffreManuelle, session: Session, settings: Settings) -> OffreEnregistree:
    try:
        result = enregistrer_offre(
            session,
            entreprise=body.entreprise,
            titre=body.titre,
            ville=body.ville,
            url=body.url,
            texte=body.texte,
            vue_le=datetime.now(UTC),
            fenetre=timedelta(days=settings.fenetre_deduplication_jours),
        )
    except InformationsManquantes as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    session.commit()
    return OffreEnregistree(
        offre_id=result.offre.id, apparition_id=result.apparition.id, creee=result.creee
    )
