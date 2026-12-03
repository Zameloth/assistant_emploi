"""API de création d'une Candidature : « Je postule » sur une Offre, ou à la main."""

import logging
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from procrastinate import App
from pydantic import BaseModel, model_validator
from sqlalchemy.orm import Session

from assistant_emploi.collecte.service import InformationsManquantes, enregistrer_offre
from assistant_emploi.config import Settings
from assistant_emploi.db import get_session
from assistant_emploi.depot.port import (
    CandidatureInconnue,
    Depot,
    EcritureRefusee,
    EcrituresBloquees,
)
from assistant_emploi.horloge import Horloge
from assistant_emploi.suivi.candidatures import (
    CandidatureExistante,
    OffreInconnue,
    creer_candidature,
)
from assistant_emploi.travaux import mettre_en_file_adequation
from assistant_emploi.web.offres import get_settings

logger = logging.getLogger(__name__)

router = APIRouter()

_STATUTS: dict[type[Exception], int] = {
    OffreInconnue: 404,
    CandidatureExistante: 409,
    CandidatureInconnue: 404,
    EcritureRefusee: 409,
    EcrituresBloquees: 503,
}
_ERREURS_DU_DEPOT = (CandidatureInconnue, EcritureRefusee, EcrituresBloquees)


def get_depot(request: Request) -> Depot:
    return request.app.state.depot


def get_horloge(request: Request) -> Horloge:
    return request.app.state.horloge


def get_job_queue(request: Request) -> App:
    return request.app.state.job_queue


class DemandeCandidature(BaseModel):
    """« Je postule » sur une Offre connue (`offre_id`), ou une Candidature à la main depuis
    l'URL ou le texte collé d'une Offre, qui est alors créée comme par `POST /offres`."""

    offre_id: int | None = None
    url: str | None = None
    texte: str | None = None
    entreprise: str = ""
    titre: str = ""
    ville: str = ""

    @model_validator(mode="after")
    def _une_offre_ou_une_url_ou_un_texte(self) -> "DemandeCandidature":
        a_la_main = bool(self.url or self.texte)
        if (self.offre_id is not None) == a_la_main:
            raise ValueError("une Offre (offre_id), ou bien une URL ou un texte collé, est requis")
        return self


class CandidatureCreee(BaseModel):
    dossier: str
    offre_id: int


@router.post("/candidatures", response_model=CandidatureCreee, status_code=201)
async def postuler(
    body: DemandeCandidature,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    settings: Annotated[Settings, Depends(get_settings)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> CandidatureCreee:
    """Crée la Candidature, puis met en file l'Adéquation de son Offre (sans effet si l'Offre
    est déjà évaluée) : une Offre créée à la main n'a pas encore été évaluée."""
    creee = await run_in_threadpool(_postuler, body, session, depot, horloge, settings)
    try:
        await mettre_en_file_adequation(job_queue, creee.offre_id)
    except Exception:
        # La Candidature est commitée : un échec de mise en file ne doit pas la faire refaire.
        logger.exception("Adéquation de l'Offre %s non mise en file", creee.offre_id)
    return creee


def _postuler(
    body: DemandeCandidature,
    session: Session,
    depot: Depot,
    horloge: Horloge,
    settings: Settings,
) -> CandidatureCreee:
    offre_id = body.offre_id
    if offre_id is None:
        try:
            offre_id = enregistrer_offre(
                session,
                entreprise=body.entreprise,
                titre=body.titre,
                ville=body.ville,
                url=body.url,
                texte=body.texte,
                vue_le=horloge.maintenant(),
                fenetre=timedelta(days=settings.fenetre_deduplication_jours),
            ).offre.id
        except InformationsManquantes as erreur:
            raise HTTPException(422, str(erreur)) from erreur
    try:
        candidature = creer_candidature(session, depot, offre_id, horloge.aujourd_hui())
    except (OffreInconnue, CandidatureExistante, *_ERREURS_DU_DEPOT) as erreur:
        session.rollback()
        raise HTTPException(_STATUTS[type(erreur)], str(erreur)) from erreur
    session.commit()
    return CandidatureCreee(dossier=candidature.dossier, offre_id=offre_id)
