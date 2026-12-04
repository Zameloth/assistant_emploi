"""API de l'onglet Tri et de la fiche de l'Offre."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from assistant_emploi.adequation.pipeline import AdequationLue, CritereApprecie
from assistant_emploi.adequation.score import Verdict
from assistant_emploi.db import get_session
from assistant_emploi.evaluation.models import MotifNoGo, ValeurLabel
from assistant_emploi.horloge import Horloge
from assistant_emploi.suivi.candidatures import OffreInconnue
from assistant_emploi.suivi.models import DecisionTri
from assistant_emploi.suivi.tri import (
    EtatAdequation,
    OffreATrier,
    OffreResumee,
    ecarter,
    lire_fiche,
    lire_tri,
    plus_tard,
)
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


class OffreDuTri(OffreAffichee):
    adequation: AdequationAffichee


class PileDeTri(BaseModel):
    pile: list[OffreDuTri]
    plus_tard: list[OffreDuTri]
    nb_passer: int
    nb_eliminees: int


class LabelAffiche(BaseModel):
    valeur: ValeurLabel
    motif: MotifNoGo | None
    note: str | None


class FicheAffichee(OffreAffichee):
    etat_adequation: EtatAdequation
    adequation: AdequationAffichee | None
    """Vide tant qu'aucune Adéquation n'est terminée (voir `etat_adequation`)."""
    decision: DecisionTri | None
    label: LabelAffiche | None
    """Le Label du live set, absent tant que Théo n'a dit ni « Pas intéressé » ni « Je postule »."""
    dossier: str | None
    """Le dossier de la Candidature de l'Offre, si elle en a une."""


class MotifPasInteresse(BaseModel):
    """Facultatif : un Critère éliminatoire, et/ou une note libre (seule, elle vaut « autre »).
    L'app le demande d'office quand le Verdict était « postuler »."""

    motif: MotifNoGo | None = None
    note: str | None = None


def _offre(offre: OffreResumee) -> dict[str, object]:
    return {
        "id": offre.id,
        "entreprise": offre.entreprise,
        "titre": offre.titre,
        "ville": offre.ville,
        "url": offre.url,
        "texte": offre.texte,
    }


def _adequation(adequation: AdequationLue) -> AdequationAffichee:
    complete = adequation.complete
    return AdequationAffichee(
        score=adequation.score,
        verdict=adequation.verdict,
        condition=complete.condition if complete else None,
        synthese=complete.synthese if complete else None,
        alerte_immediate=adequation.alerte_immediate,
        criteres=complete.criteres if complete else [],
        eliminations=[e.motif for e in adequation.eliminations],
    )


def _du_tri(offre: OffreATrier) -> OffreDuTri:
    return OffreDuTri(**_offre(offre.offre), adequation=_adequation(offre.adequation))


@router.get("/tri")
def tri(session: Annotated[Session, Depends(get_session)]) -> PileDeTri:
    lu = lire_tri(session)
    return PileDeTri(
        pile=[_du_tri(o) for o in lu.pile],
        plus_tard=[_du_tri(o) for o in lu.plus_tard],
        nb_passer=lu.nb_passer,
        nb_eliminees=lu.nb_eliminees,
    )


@router.get("/offres/{offre_id}")
def fiche(offre_id: int, session: Annotated[Session, Depends(get_session)]) -> FicheAffichee:
    lue = lire_fiche(session, offre_id)
    if lue is None:
        raise HTTPException(404, "Offre inconnue")
    label = lue.label
    return FicheAffichee(
        **_offre(lue.offre),
        etat_adequation=lue.etat_adequation,
        adequation=_adequation(lue.adequation) if lue.adequation else None,
        decision=lue.decision,
        label=LabelAffiche(valeur=label.valeur, motif=label.motif, note=label.note)
        if label
        else None,
        dossier=lue.dossier,
    )


@router.post("/offres/{offre_id}/ecarter", status_code=204)
def pas_interesse(
    offre_id: int,
    body: MotifPasInteresse,
    session: Annotated[Session, Depends(get_session)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> Response:
    """« Pas intéressé » : Label no-go, Offre écartée."""
    try:
        ecarter(session, offre_id, horloge, motif=body.motif, note=body.note)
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
