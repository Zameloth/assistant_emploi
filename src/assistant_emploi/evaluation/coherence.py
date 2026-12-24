"""Le mode cohérence : l'utilisateur re-labellise à l'aveugle 10 Offres du golden set, labellisées
il y a deux semaines ou plus, sans voir son Label d'alors. Son accord avec lui-même est le plafond
que le modèle peut espérer atteindre (GLOSSARY.md, Protocole d'évaluation du matching).

Le Label d'alors reste celui du golden set ; le nouveau est gardé à part (`LabelCoherence`).
"""

import hashlib
from dataclasses import dataclass
from datetime import UTC, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.depot.fichiers import GoldenSet
from assistant_emploi.evaluation.alerte_aveugle import ORIGINES_A_L_AVEUGLE
from assistant_emploi.evaluation.golden_set import (
    LabelDejaDonne,
    OffreALabelliser,
    offres_du_golden_set,
    valeur_du_fichier,
)
from assistant_emploi.evaluation.models import LabelCoherence, OffreGolden, ValeurLabel
from assistant_emploi.horloge import Horloge
from assistant_emploi.suivi.candidatures import OffreInconnue

NB_OFFRES = 10
DELAI = timedelta(days=14)
"""Un Label n'est re-présenté qu'après ce délai : l'utilisateur ne s'en souvient plus."""


@dataclass(frozen=True)
class Accord:
    total: int
    """Les Offres re-labellisées."""
    identiques: int
    """Celles dont le nouveau Label (go ou no-go) est celui du golden set."""

    @property
    def taux(self) -> float | None:
        return self.identiques / self.total if self.total else None


def _ordre(offre: OffreALabelliser) -> str:
    """Un ordre stable et sans lien avec l'ancienneté ni le Label : la sélection ne dépend pas
    de l'appel."""
    return hashlib.sha256(offre.id_golden.encode()).hexdigest()


def offres_de_coherence(
    session: Session, golden: GoldenSet, horloge: Horloge
) -> list[OffreALabelliser]:
    """Les Offres à re-labelliser : parmi celles labellisées depuis au moins `DELAI`, pas encore
    re-labellisées, de quoi compléter à `NB_OFFRES` re-labellisations en tout. Sans leur Label."""
    deja = set(session.scalars(select(LabelCoherence.id_golden)))
    restantes = NB_OFFRES - len(deja)
    limite = horloge.aujourd_hui() - DELAI
    anciennes = {
        o.id: o
        for o in golden.offres
        if o.label.donne_le is not None and o.label.donne_le <= limite
    }
    # Pas les Offres d'alerte ni de tirage à l'aveugle : l'utilisateur a vu leur score juste après
    # leur Label, il ne les relit plus à l'aveugle.
    vues_a_l_aveugle = set(
        session.scalars(
            select(OffreGolden.id_golden).where(OffreGolden.origine.in_(ORIGINES_A_L_AVEUGLE))
        )
    )
    candidates = [
        o
        for o in offres_du_golden_set(session)
        if o.id_golden in anciennes
        and o.id_golden not in deja
        and o.id_golden not in vues_a_l_aveugle
    ]
    return sorted(candidates, key=_ordre)[: max(restantes, 0)]


def relabelliser(
    session: Session, golden: GoldenSet, offre_id: int, valeur: ValeurLabel, horloge: Horloge
) -> None:
    """Note le Label de cohérence d'une Offre présentée par `offres_de_coherence` ; lève
    `LabelDejaDonne` si elle est déjà re-labellisée, `OffreInconnue` pour toute autre. L'appelant
    valide la session."""
    golden_offre = session.get(OffreGolden, offre_id)
    if golden_offre and session.get(LabelCoherence, golden_offre.id_golden):
        raise LabelDejaDonne(golden_offre.id_golden)
    offre = next(
        (o for o in offres_de_coherence(session, golden, horloge) if o.offre_id == offre_id), None
    )
    if offre is None:
        raise OffreInconnue(offre_id)
    session.add(
        LabelCoherence(
            id_golden=offre.id_golden, valeur=valeur, donne_le=horloge.maintenant().astimezone(UTC)
        )
    )


def accord_de_coherence(session: Session, golden: GoldenSet) -> Accord:
    """L'accord de l'utilisateur avec lui-même sur les Offres déjà re-labellisées."""
    avant = {o.id: o.label.valeur for o in golden.offres}
    relabellisees = session.scalars(select(LabelCoherence)).all()
    identiques = sum(avant.get(r.id_golden) == valeur_du_fichier(r.valeur) for r in relabellisees)
    return Accord(total=len(relabellisees), identiques=identiques)
