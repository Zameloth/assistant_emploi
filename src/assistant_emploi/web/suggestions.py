"""API de l'onglet « À confirmer » : les suggestions de l'assistant, à confirmer ou écarter."""

from datetime import datetime
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import AwareDatetime, BaseModel
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.fichiers import TypeEntretien
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge
from assistant_emploi.messagerie.detection import lister_non_rattaches as lister_non_rattaches_
from assistant_emploi.suivi.cache import lire_candidature
from assistant_emploi.suivi.models import StatutSuggestion, TypeSuggestion
from assistant_emploi.suivi.suggestions import (
    SaisieIncomplete,
    SuggestionCaduque,
    SuggestionDejaTraitee,
    SuggestionInconnue,
    SuggestionResumee,
    confirmer_suggestion,
    ecarter_suggestion,
    lire_suggestion,
    lister_suggestions,
)
from assistant_emploi.web.candidatures import get_depot, get_horloge
from assistant_emploi.web.erreurs_depot import STATUTS_DU_DEPOT, statut_de

router = APIRouter()

_STATUTS: dict[type[Exception], int] = {
    SuggestionInconnue: 404,
    SuggestionDejaTraitee: 409,
    SaisieIncomplete: 422,
    **STATUTS_DU_DEPOT,
}


class ExtraitAffiche(BaseModel):
    """L'extrait utile de l'email d'où vient une suggestion."""

    objet: str
    expediteur: str
    recu_le: datetime


class SuggestionAffichee(BaseModel):
    id: int
    dossier: str
    type: TypeSuggestion
    statut: StatutSuggestion
    creee_le: datetime
    entreprise: str | None
    """L'entreprise et l'intitulé viennent du cache des Candidatures : absents s'il est vide."""
    intitule: str | None
    date_entretien: datetime | None
    type_entretien: TypeEntretien | None
    message: ExtraitAffiche | None
    """Pour une suggestion venue d'un email : son objet, son expéditeur et sa date."""


class MessageNonRattacheAffiche(BaseModel):
    id: int
    objet: str
    expediteur: str
    recu_le: datetime


class Confirmation(BaseModel):
    """La saisie d'une confirmation : la date et le type d'un Entretien, pour lui seul."""

    date_entretien: AwareDatetime | None = None
    type_entretien: TypeEntretien | None = None


def _afficher(session: Session, suggestion: SuggestionResumee) -> SuggestionAffichee:
    candidature = lire_candidature(session, suggestion.dossier)
    return SuggestionAffichee(
        **{**vars(suggestion), "message": _extrait(suggestion)},
        entreprise=candidature.entreprise if candidature else None,
        intitule=candidature.intitule if candidature else None,
    )


def _extrait(suggestion: SuggestionResumee) -> ExtraitAffiche | None:
    message = suggestion.message
    if message is None:
        return None
    return ExtraitAffiche(
        objet=message.objet, expediteur=message.expediteur, recu_le=message.recu_le
    )


def _refuser(erreur: Exception) -> NoReturn:
    raise HTTPException(statut_de(erreur, _STATUTS), str(erreur)) from erreur


@router.get("/suggestions")
def lister(session: Annotated[Session, Depends(get_session)]) -> list[SuggestionAffichee]:
    return [_afficher(session, p) for p in lister_suggestions(session)]


@router.get("/messages/non-rattaches")
def lister_non_rattaches(
    session: Annotated[Session, Depends(get_session)],
) -> list[MessageNonRattacheAffiche]:
    """Les emails reçus que la détection n'a rattachés à aucune Candidature : visibles, sans
    suggestion."""
    return [
        MessageNonRattacheAffiche(
            id=m.id, objet=m.objet, expediteur=m.expediteur, recu_le=m.recu_le
        )
        for m in lister_non_rattaches_(session)
    ]


@router.get("/suggestions/{suggestion_id}")
def ouvrir(
    suggestion_id: int, session: Annotated[Session, Depends(get_session)]
) -> SuggestionAffichee:
    try:
        return _afficher(session, lire_suggestion(session, suggestion_id))
    except SuggestionInconnue as erreur:
        _refuser(erreur)


@router.post("/suggestions/{suggestion_id}/confirmer", status_code=204)
def confirmer(
    suggestion_id: int,
    body: Confirmation,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> Response:
    """Applique la suggestion par le service Dépôt ; un Entretien exige sa date et son type."""
    try:
        confirmer_suggestion(
            session,
            depot,
            suggestion_id,
            horloge,
            date_entretien=body.date_entretien,
            type_entretien=body.type_entretien,
        )
    except SuggestionCaduque as erreur:
        session.commit()  # la suggestion est marquée caduque : cela, on le garde
        _refuser(erreur)
    except tuple(_STATUTS) as erreur:
        session.rollback()
        _refuser(erreur)
    session.commit()
    return Response(status_code=204)


@router.post("/suggestions/{suggestion_id}/ecarter", status_code=204)
def ecarter(
    suggestion_id: int,
    session: Annotated[Session, Depends(get_session)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> Response:
    try:
        ecarter_suggestion(session, suggestion_id, horloge)
    except (SuggestionInconnue, SuggestionDejaTraitee) as erreur:
        session.rollback()
        _refuser(erreur)
    session.commit()
    return Response(status_code=204)
