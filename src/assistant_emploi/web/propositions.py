"""API de l'onglet « À confirmer » : les propositions de l'assistant, à confirmer ou écarter."""

from datetime import datetime
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import AwareDatetime, BaseModel
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.fichiers import TypeEntretien
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge
from assistant_emploi.suivi.cache import lire_candidature
from assistant_emploi.suivi.models import StatutProposition, TypeProposition
from assistant_emploi.suivi.propositions import (
    PropositionCaduque,
    PropositionDejaTraitee,
    PropositionInconnue,
    PropositionResumee,
    SaisieIncomplete,
    confirmer_proposition,
    ecarter_proposition,
    lire_proposition,
    lister_propositions,
)
from assistant_emploi.web.candidatures import get_depot, get_horloge
from assistant_emploi.web.erreurs_depot import STATUTS_DU_DEPOT, statut_de

router = APIRouter()

_STATUTS: dict[type[Exception], int] = {
    PropositionInconnue: 404,
    PropositionDejaTraitee: 409,
    SaisieIncomplete: 422,
    **STATUTS_DU_DEPOT,
}


class PropositionAffichee(BaseModel):
    id: int
    dossier: str
    type: TypeProposition
    statut: StatutProposition
    creee_le: datetime
    entreprise: str | None
    """L'entreprise et l'intitulé viennent du cache des Candidatures : absents s'il est vide."""
    intitule: str | None
    date_entretien: datetime | None
    type_entretien: TypeEntretien | None


class Confirmation(BaseModel):
    """La saisie d'une confirmation : la date et le type d'un Entretien, pour lui seul."""

    date_entretien: AwareDatetime | None = None
    type_entretien: TypeEntretien | None = None


def _afficher(session: Session, proposition: PropositionResumee) -> PropositionAffichee:
    candidature = lire_candidature(session, proposition.dossier)
    return PropositionAffichee(
        **vars(proposition),
        entreprise=candidature.entreprise if candidature else None,
        intitule=candidature.intitule if candidature else None,
    )


def _refuser(erreur: Exception) -> NoReturn:
    raise HTTPException(statut_de(erreur, _STATUTS), str(erreur)) from erreur


@router.get("/propositions")
def lister(session: Annotated[Session, Depends(get_session)]) -> list[PropositionAffichee]:
    return [_afficher(session, p) for p in lister_propositions(session)]


@router.get("/propositions/{proposition_id}")
def ouvrir(
    proposition_id: int, session: Annotated[Session, Depends(get_session)]
) -> PropositionAffichee:
    try:
        return _afficher(session, lire_proposition(session, proposition_id))
    except PropositionInconnue as erreur:
        _refuser(erreur)


@router.post("/propositions/{proposition_id}/confirmer", status_code=204)
def confirmer(
    proposition_id: int,
    body: Confirmation,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> Response:
    """Applique la proposition par le service Dépôt ; un Entretien exige sa date et son type."""
    try:
        confirmer_proposition(
            session,
            depot,
            proposition_id,
            horloge,
            date_entretien=body.date_entretien,
            type_entretien=body.type_entretien,
        )
    except PropositionCaduque as erreur:
        session.commit()  # la proposition est marquée caduque : cela, on le garde
        _refuser(erreur)
    except tuple(_STATUTS) as erreur:
        session.rollback()
        _refuser(erreur)
    session.commit()
    return Response(status_code=204)


@router.post("/propositions/{proposition_id}/ecarter", status_code=204)
def ecarter(
    proposition_id: int,
    session: Annotated[Session, Depends(get_session)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> Response:
    try:
        ecarter_proposition(session, proposition_id, horloge)
    except (PropositionInconnue, PropositionDejaTraitee) as erreur:
        session.rollback()
        _refuser(erreur)
    session.commit()
    return Response(status_code=204)
