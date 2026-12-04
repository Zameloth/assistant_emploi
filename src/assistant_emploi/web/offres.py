"""API de création manuelle d'une Offre (URL ou texte collé)."""

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from procrastinate import App
from pydantic import BaseModel, model_validator
from sqlalchemy.orm import Session

from assistant_emploi.collecte.extraction import Extracteur, ExtracteurLLM, OffreExtraite
from assistant_emploi.collecte.page import Pages, PagesHttpx
from assistant_emploi.collecte.saisie import PageIllisible, enregistrer_offre_saisie
from assistant_emploi.collecte.service import InformationsManquantes, Result
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine, get_session
from assistant_emploi.llm import SocleLLM
from assistant_emploi.travaux import mettre_en_file_adequation

logger = logging.getLogger(__name__)

router = APIRouter()


def get_settings(request: Request) -> Settings:
    """Les réglages injectés dans `create_app` (une seule source de config)."""
    return request.app.state.settings


class ExtracteurDesReglages:
    """L'extracteur de production : le Socle LLM des réglages, construit à la première
    extraction, pour qu'une configuration LLM incomplète ne gêne pas les Offres saisies entières."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._extracteur: Extracteur | None = None

    async def extraire(self, texte: str) -> OffreExtraite:
        if self._extracteur is None:
            socle = SocleLLM.depuis_reglages(self._settings, get_engine())
            self._extracteur = ExtracteurLLM(socle)
        return await self._extracteur.extraire(texte)


def get_extracteur(request: Request) -> Extracteur:
    state = request.app.state
    if state.extracteur is None:
        state.extracteur = ExtracteurDesReglages(state.settings)
    return state.extracteur


def get_pages(request: Request) -> Pages:
    if request.app.state.pages is None:
        request.app.state.pages = PagesHttpx()
    return request.app.state.pages


def erreur_de_saisie(erreur: InformationsManquantes | PageIllisible) -> HTTPException:
    """La réponse HTTP d'une Offre qu'on ne peut pas créer, lisible par machine.

    Le `detail` est `{"message": str, "champs_manquants": [str]}` : `champs_manquants` nomme les
    champs à saisir (`entreprise`, `titre`), pour que l'UI les demande. 422 quand l'extraction
    n'a pas trouvé ou a échoué ; 502 quand la page de l'URL n'a pas pu être lue (une panne du
    site distant, pas une erreur de la requête).
    """
    statut = 422 if isinstance(erreur, InformationsManquantes) else 502
    return HTTPException(statut, {"message": str(erreur), "champs_manquants": list(erreur.champs)})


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
    extracteur: Annotated[Extracteur, Depends(get_extracteur)],
    pages: Annotated[Pages, Depends(get_pages)],
) -> OffreEnregistree:
    """Crée une Offre à la main ; si elle est déjà connue, ajoute une Apparition (200). Son
    Adéquation est ensuite mise en file (sans effet si l'Offre est déjà évaluée).

    Les champs que l'Offre inconnue n'a pas reçus sont extraits du texte collé ou de la page de
    l'URL (`erreur_de_saisie` : 422 en nommant les champs à saisir, 502 si la page est
    inaccessible)."""
    try:
        result = await enregistrer_offre_saisie(
            session,
            extracteur=extracteur,
            pages=pages,
            vue_le=datetime.now(UTC),
            entreprise=body.entreprise,
            titre=body.titre,
            ville=body.ville,
            url=body.url,
            texte=body.texte,
            fenetre=timedelta(days=settings.fenetre_deduplication_jours),
        )
    except (InformationsManquantes, PageIllisible) as erreur:
        raise erreur_de_saisie(erreur) from erreur
    enregistree = await run_in_threadpool(_valider, result, session)
    if not enregistree.creee:
        response.status_code = 200
    await mettre_en_file_adequation_sans_echec(job_queue, enregistree.offre_id)
    return enregistree


def _valider(result: Result, session: Session) -> OffreEnregistree:
    session.commit()
    return OffreEnregistree(
        offre_id=result.offre.id, apparition_id=result.apparition.id, creee=result.creee
    )
