"""API de l'onglet Tri et de la fiche de l'Offre."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from assistant_emploi.adequation.pipeline import CritereApprecie
from assistant_emploi.adequation.score import Verdict
from assistant_emploi.db import get_session
from assistant_emploi.evaluation.models import ValeurLabel
from assistant_emploi.horloge import Horloge
from assistant_emploi.suivi.candidatures import OffreInconnue
from assistant_emploi.suivi.models import DecisionTri
from assistant_emploi.suivi.tri import OffreATrier, ecarter, lire_fiche, lire_tri, plus_tard
from assistant_emploi.web.candidatures import get_horloge

router = APIRouter()


class AdequationAffichee(BaseModel):
    """L'Adéquation dépliée : vide (score, Verdict…) pour une Offre éliminée."""

    score: float | None
    verdict: Verdict | None
    condition: str | None
    synthese: str | None
    alerte_immediate: bool
    criteres: list[CritereApprecie]
    eliminations: list[str]
    """Les motifs des Critères éliminatoires qui ont écarté l'Offre."""


class OffreAffichee(BaseModel):
    id: int
    entreprise: str
    titre: str
    ville: str
    url: str | None
    texte: str | None
    adequation: AdequationAffichee


class PileDeTri(BaseModel):
    pile: list[OffreAffichee]
    plus_tard: list[OffreAffichee]
    passer: int
    eliminees: int


class LabelAffiche(BaseModel):
    valeur: ValeurLabel
    motif: str | None


class FicheAffichee(OffreAffichee):
    decision: DecisionTri | None
    label: LabelAffiche | None
    """Le Label du live set, absent tant que Théo n'a dit ni « Pas intéressé » ni « Je postule »."""


class Ecart(BaseModel):
    motif: str | None = None
    """Facultatif ; l'app le demande quand le Verdict était « postuler »."""


def _afficher(offre: OffreATrier) -> OffreAffichee:
    adequation = offre.adequation
    complete = adequation.complete
    return OffreAffichee(
        id=offre.id,
        entreprise=offre.entreprise,
        titre=offre.titre,
        ville=offre.ville,
        url=offre.url,
        texte=offre.texte,
        adequation=AdequationAffichee(
            score=complete.score if complete else None,
            verdict=complete.verdict if complete else None,
            condition=complete.condition if complete else None,
            synthese=complete.synthese if complete else None,
            alerte_immediate=adequation.alerte_immediate,
            criteres=complete.criteres if complete else [],
            eliminations=[e.motif for e in adequation.eliminations],
        ),
    )


@router.get("/tri")
def tri(session: Annotated[Session, Depends(get_session)]) -> PileDeTri:
    lu = lire_tri(session)
    return PileDeTri(
        pile=[_afficher(o) for o in lu.pile],
        plus_tard=[_afficher(o) for o in lu.plus_tard],
        passer=lu.passer,
        eliminees=lu.eliminees,
    )


@router.get("/offres/{offre_id}")
def fiche(offre_id: int, session: Annotated[Session, Depends(get_session)]) -> FicheAffichee:
    lue = lire_fiche(session, offre_id)
    if lue is None:
        raise HTTPException(404, "Offre inconnue ou pas encore évaluée")
    return FicheAffichee(
        **_afficher(lue.offre).model_dump(),
        decision=lue.decision,
        label=LabelAffiche(valeur=lue.label.valeur, motif=lue.label.motif) if lue.label else None,
    )


@router.post("/offres/{offre_id}/ecarter", status_code=204)
def pas_interesse(
    offre_id: int,
    body: Ecart,
    session: Annotated[Session, Depends(get_session)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> Response:
    """« Pas intéressé » : Label no-go, Offre écartée."""
    try:
        ecarter(session, offre_id, body.motif, horloge)
    except OffreInconnue as erreur:
        session.rollback()
        raise HTTPException(404, "Offre inconnue") from erreur
    session.commit()
    return Response(status_code=204)


@router.post("/offres/{offre_id}/plus-tard", status_code=204)
def je_vois_plus_tard(
    offre_id: int,
    session: Annotated[Session, Depends(get_session)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> Response:
    """« Je vois plus tard » : aucun Label."""
    try:
        plus_tard(session, offre_id, horloge)
    except OffreInconnue as erreur:
        session.rollback()
        raise HTTPException(404, "Offre inconnue") from erreur
    session.commit()
    return Response(status_code=204)
