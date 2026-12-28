"""API de création manuelle d'une Offre (URL ou texte collé)."""

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from procrastinate import App
from pydantic import BaseModel, model_validator
from sqlalchemy.orm import Session

from assistant_emploi.collecte.saisie import ExtractionImpossible, enregistrer_offre_saisie
from assistant_emploi.collecte.service import InformationsManquantes, Result
from assistant_emploi.config import Settings
from assistant_emploi.db import get_session
from assistant_emploi.travaux import mettre_en_file_adequation
from assistant_emploi.web.saisie import ExtractionDeLApp, erreur_de_saisie

logger = logging.getLogger(__name__)

router = APIRouter()


def get_settings(request: Request) -> Settings:
    """Les réglages injectés dans `create_app` (une seule source de config)."""
    return request.app.state.settings


def get_job_queue(request: Request) -> App:
    return request.app.state.job_queue


async def mettre_en_file_adequation_sans_echec(
    job_queue: App, offre_id: int, *, reevaluer: bool = False
) -> bool:
    """Met en file l'Adéquation d'une Offre dont l'enregistrement est déjà commité : un échec
    de la file est journalisé (et renvoie faux), il ne doit pas faire refaire la création."""
    try:
        await mettre_en_file_adequation(job_queue, offre_id, reevaluer=reevaluer)
    except Exception:
        logger.exception("Adéquation de l'Offre %s non mise en file", offre_id)
        return False
    return True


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
    extraction: ExtractionDeLApp,
) -> OffreEnregistree:
    """Crée une Offre à la main ; si elle est déjà connue, ajoute une Apparition (200). Son
    Adéquation est ensuite mise en file (sans effet si l'Offre est déjà évaluée).

    Les champs que l'Offre inconnue n'a pas reçus sont extraits du texte collé ou de la page de
    l'URL (voir `erreur_de_saisie` pour les réponses d'erreur)."""
    try:
        result = await enregistrer_offre_saisie(
            session,
            extraction=extraction,
            vue_le=datetime.now(UTC),
            entreprise=body.entreprise,
            titre=body.titre,
            ville=body.ville,
            url=body.url,
            texte=body.texte,
            fenetre=timedelta(days=settings.fenetre_deduplication_jours),
        )
    except (InformationsManquantes, ExtractionImpossible) as erreur:
        raise erreur_de_saisie(erreur) from erreur
    enregistree = await run_in_threadpool(_commiter_et_repondre, result, session)
    if not enregistree.creee:
        response.status_code = 200
    await mettre_en_file_adequation_sans_echec(job_queue, enregistree.offre_id)
    return enregistree


def _commiter_et_repondre(result: Result, session: Session) -> OffreEnregistree:
    session.commit()
    return OffreEnregistree(
        offre_id=result.offre.id, apparition_id=result.apparition.id, creee=result.creee
    )
