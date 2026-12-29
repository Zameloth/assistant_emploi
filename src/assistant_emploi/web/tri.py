"""API de l'onglet Tri et de la fiche de l'Offre."""

import logging
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from assistant_emploi.adequation.pipeline import AdequationLue, CritereApprecie
from assistant_emploi.adequation.score import Verdict
from assistant_emploi.collecte.entreprises_cibles import (
    entreprise_cible_de_l_offre,
    retirer_entreprise_de_l_offre,
)
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.db import get_session
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.models import MotifNoGo, ValeurLabel
from assistant_emploi.horloge import Horloge
from assistant_emploi.suivi.candidatures import OffreInconnue
from assistant_emploi.suivi.models import DecisionTri
from assistant_emploi.suivi.tri import (
    EtatAdequation,
    OffreAAveugle,
    OffreATrier,
    OffreResumee,
    ecarter,
    lire_fiche,
    lire_tri,
    plus_tard,
)
from assistant_emploi.web.candidatures import get_depot, get_horloge
from assistant_emploi.web.erreurs_depot import ERREURS_DU_DEPOT, STATUTS_DU_DEPOT, statut_de

logger = logging.getLogger(__name__)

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
    texte_partiel: bool
    """Le texte n'est qu'un extrait d'alerte, à compléter en lisant la page de l'Offre."""


class OffreDuTri(OffreAffichee):
    publiee_le: date | None
    """La date de publication de l'Offre, la plus ancienne que ses Sources annoncent ; vide si
    aucune ne la donne."""
    publiee_le_approximative: bool
    """Seule Indeed la donne, déduite d'une ancienneté : l'affichage le signale."""
    adequation: AdequationAffichee | None
    """Vide pour une Offre d'alerte à l'aveugle : rien ne la remplace, ni score, ni Verdict, ni
    motif du Pré-tri."""
    a_l_aveugle: bool
    """Offre d'alerte tirée au sort : l'utilisateur donne d'abord son Label (go ou no-go, `POST
    /labels/{id}`), puis l'Adéquation s'affiche."""


class PileDeTri(BaseModel):
    pile: list[OffreDuTri]
    a_lire: list[int]
    """La file « À lire » : les identifiants des Offres de la pile à lire, dans l'ordre. Jamais
    celui d'une Offre à l'aveugle : il trahirait son Verdict."""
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
    """Vide tant qu'aucune Adéquation n'est terminée (voir `etat_adequation`), et pour une Offre
    d'alerte à l'aveugle."""
    a_l_aveugle: bool
    decision: DecisionTri | None
    label: LabelAffiche | None
    """Le Label du live set, absent tant que l'utilisateur n'a dit ni « Pas intéressé » ni « Je
    postule »."""
    dossier: str | None
    """Le dossier de la Candidature de l'Offre, si elle en a une."""
    entreprise_cible: str | None
    """L'Entreprise cible que le lien de l'Offre révèle, si son entreprise en est une (d'après
    le dernier polling)."""


class MotifPasInteresse(BaseModel):
    """Facultatif : un Critère éliminatoire, et/ou une note libre (seule, elle vaut « autre »).
    L'app le demande d'office quand le Verdict était « postuler »."""

    motif: MotifNoGo | None = None
    note: str | None = None


_A_L_AVEUGLE = "Cette Offre attend son Label : go ou no-go d'abord"


def _offre(offre: OffreResumee) -> dict[str, object]:
    return {
        "id": offre.id,
        "entreprise": offre.entreprise,
        "titre": offre.titre,
        "ville": offre.ville,
        "url": offre.url,
        "texte": offre.texte,
        "texte_partiel": offre.texte_partiel,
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
    return OffreDuTri(
        **_offre(offre.offre),
        publiee_le=offre.offre.publiee_le,
        publiee_le_approximative=offre.offre.publiee_le_approximative,
        adequation=None if offre.a_l_aveugle else _adequation(offre.adequation),
        a_l_aveugle=offre.a_l_aveugle,
    )


@router.get("/tri")
def tri(
    session: Annotated[Session, Depends(get_session)],
) -> PileDeTri:
    lu = lire_tri(session)
    return PileDeTri(
        pile=[_du_tri(o) for o in lu.pile],
        a_lire=[o.offre.id for o in lu.a_lire],
        plus_tard=[_du_tri(o) for o in lu.plus_tard],
        nb_passer=lu.nb_passer,
        nb_eliminees=lu.nb_eliminees,
    )


@router.get("/offres/{offre_id}")
def fiche(
    offre_id: int,
    session: Annotated[Session, Depends(get_session)],
) -> FicheAffichee:
    lue = lire_fiche(session, offre_id)
    if lue is None:
        raise HTTPException(404, "Offre inconnue")
    label = lue.label
    return FicheAffichee(
        **_offre(lue.offre),
        etat_adequation="absente" if lue.a_l_aveugle else lue.etat_adequation,
        adequation=_adequation(lue.adequation) if lue.adequation and not lue.a_l_aveugle else None,
        a_l_aveugle=lue.a_l_aveugle,
        decision=lue.decision,
        label=LabelAffiche(valeur=label.valeur, motif=label.motif, note=label.note)
        if label
        else None,
        dossier=lue.dossier,
        entreprise_cible=entreprise_cible_de_l_offre(session, offre_id),
    )


@router.post("/offres/{offre_id}/retirer-des-entreprises-cibles", status_code=204)
def retirer_des_entreprises_cibles(
    offre_id: int,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> Response:
    """« Retirer des Entreprises cibles » : l'entreprise que le lien de l'Offre révèle quitte
    `entreprises_cibles.yaml` (un commit) et l'ajout automatique ne la remettra pas."""
    if session.get(OffreCanonique, offre_id) is None:
        raise HTTPException(404, "Offre inconnue")
    try:
        retiree = retirer_entreprise_de_l_offre(depot, session.get_bind(), offre_id, horloge)
    except ERREURS_DU_DEPOT as erreur:
        raise HTTPException(statut_de(erreur, STATUTS_DU_DEPOT), str(erreur)) from erreur
    if not retiree:
        raise HTTPException(409, "Le lien de cette Offre ne révèle aucune Entreprise cible")
    return Response(status_code=204)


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
    except OffreAAveugle as erreur:
        session.rollback()
        raise HTTPException(409, _A_L_AVEUGLE) from erreur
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
    except OffreAAveugle as erreur:
        session.rollback()
        raise HTTPException(409, _A_L_AVEUGLE) from erreur
    session.commit()
    return Response(status_code=204)
