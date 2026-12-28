"""API de l'onglet Candidatures : le pipeline par état et le journal d'une Candidature."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.fichiers import Evenement
from assistant_emploi.depot.port import CandidatureInconnue, Depot
from assistant_emploi.redaction.dossier import dossiers_prets_a_relire
from assistant_emploi.suivi.cache import (
    CandidatureResumee,
    lire_candidature,
    lister_candidatures,
)
from assistant_emploi.suivi.etats import ISSUES, EtatCandidature
from assistant_emploi.suivi.models import TypeSuggestion
from assistant_emploi.suivi.suggestions import SuggestionResumee, lister_suggestions
from assistant_emploi.web.candidatures import get_depot

router = APIRouter()


class SuggestionEnAttente(BaseModel):
    """Une Suggestion en attente sur une Candidature, affichée en badge sur sa carte."""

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
    source_envoi: str | None
    """La Source de l'Envoi, « inconnue » pour une Candidature passée ; `None` avant l'Envoi."""
    importee: bool
    """Vrai pour une Candidature passée importée, faux pour celle que l'assistant a créée."""
    suggestions_en_attente: list[SuggestionEnAttente]
    a_relire: bool
    """Vrai si la Candidature est en préparation et son Dossier prêt à relire : le badge de sa
    carte, qui ouvre l'écran de Relecture."""
    ouvert: bool
    """Faux une fois l'Issue atteinte : son formulaire (Questions et Réponses) est clos (#62)."""


class CandidatureDetaillee(CandidatureDuPipeline):
    journal: list[Evenement]
    """Les événements datés du `suivi.yaml`, du plus ancien au plus récent."""


def _affichee(
    c: CandidatureResumee, suggestions: list[SuggestionResumee], prets_a_relire: set[str]
) -> CandidatureDuPipeline:
    return CandidatureDuPipeline(
        dossier=c.dossier,
        etat=c.etat,
        ouvert=c.etat not in ISSUES,
        entreprise=c.entreprise,
        intitule=c.intitule,
        url=c.url,
        creee_le=c.creee_le,
        envoyee_le=c.envoyee_le,
        source_envoi=c.source_envoi,
        importee=c.importee,
        suggestions_en_attente=[SuggestionEnAttente(id=s.id, type=s.type) for s in suggestions],
        a_relire=c.etat == "en_preparation" and c.dossier in prets_a_relire,
    )


@router.get("/candidatures")
def lister(session: Annotated[Session, Depends(get_session)]) -> list[CandidatureDuPipeline]:
    par_dossier: dict[str, list[SuggestionResumee]] = {}
    for suggestion in lister_suggestions(session):
        par_dossier.setdefault(suggestion.dossier, []).append(suggestion)
    prets = dossiers_prets_a_relire(session)
    return [
        _affichee(c, par_dossier.get(c.dossier, []), prets) for c in lister_candidatures(session)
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
    affichee = _affichee(
        candidature, lister_suggestions(session, dossier), dossiers_prets_a_relire(session)
    )
    return CandidatureDetaillee(**dict(affichee), journal=suivi.evenements)
