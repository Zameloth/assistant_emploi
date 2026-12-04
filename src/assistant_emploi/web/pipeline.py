"""API de l'onglet Candidatures : le pipeline par état et le journal d'une Candidature."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.fichiers import Evenement
from assistant_emploi.depot.port import CandidatureInconnue, Depot
from assistant_emploi.suivi.cache import lire_candidature, lister_candidatures
from assistant_emploi.suivi.etats import EtatCandidature
from assistant_emploi.suivi.models import SuggestionEnBase, TypeSuggestion
from assistant_emploi.web.candidatures import get_depot

router = APIRouter()


class ActionEnAttente(BaseModel):
    """Une suggestion en attente sur une Candidature, affichée en badge sur sa carte."""

    id: int
    type: TypeSuggestion


class CandidatureDuPipeline(BaseModel):
    dossier: str
    etat: EtatCandidature
    entreprise: str
    intitule: str
    url: str | None
    creee_le: date | None
    envoyee_le: date | None
    actions_en_attente: list[ActionEnAttente]


class CandidatureDetaillee(CandidatureDuPipeline):
    journal: list[Evenement]
    """Les événements datés du `suivi.yaml`, du plus ancien au plus récent."""


def _actions_en_attente(session: Session) -> dict[str, list[ActionEnAttente]]:
    par_dossier: dict[str, list[ActionEnAttente]] = {}
    lignes = session.scalars(
        select(SuggestionEnBase)
        .where(SuggestionEnBase.statut == "en_attente")
        .order_by(SuggestionEnBase.creee_le, SuggestionEnBase.id)
    )
    for ligne in lignes:
        par_dossier.setdefault(ligne.dossier, []).append(
            ActionEnAttente(id=ligne.id, type=ligne.type)
        )
    return par_dossier


@router.get("/candidatures")
def lister(session: Annotated[Session, Depends(get_session)]) -> list[CandidatureDuPipeline]:
    actions = _actions_en_attente(session)
    return [
        CandidatureDuPipeline(**vars(c), actions_en_attente=actions.get(c.dossier, []))
        for c in lister_candidatures(session)
    ]


@router.get("/candidatures/{dossier}")
def ouvrir(
    dossier: str,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
) -> CandidatureDetaillee:
    candidature = lire_candidature(session, dossier)
    if candidature is None:
        raise HTTPException(404, f"Candidature inconnue : {dossier}")
    try:
        suivi = depot.suivi(dossier)
    except CandidatureInconnue as erreur:
        raise HTTPException(404, str(erreur)) from erreur
    return CandidatureDetaillee(
        **vars(candidature),
        actions_en_attente=_actions_en_attente(session).get(dossier, []),
        journal=suivi.evenements,
    )
