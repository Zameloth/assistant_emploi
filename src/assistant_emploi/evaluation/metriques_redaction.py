"""Les métriques de la Passe de vérification sur les Lettres piégées (#14, #70).

Rappel sur les pièges, par catégorie, et précision sur les lettres saines (les lettres validées,
sans piège) : leurs signalements sont tous faux. Aucun juge LLM ne juge la Passe, ce serait
circulaire : un piège est détecté si un signalement contient l'un de ses indices.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import get_args

from assistant_emploi.depot.fichiers import CategoriePiege
from assistant_emploi.redaction.rapport import RapportPasse
from assistant_emploi.texte import normaliser_pour_comparaison

RAPPEL_VISE = 0.95
RAPPEL_VISE_PAR_CATEGORIE: dict[str, float] = {
    "experience_inventee": 1.0,
    "pas_d_experience": 1.0,
}
"""Les catégories qui ne tolèrent aucun piège raté (#14) ; les autres visent `RAPPEL_VISE`."""
FAUX_SIGNALEMENTS_VISES = 1.0
"""Au plus un faux signalement par lettre saine, en moyenne : une Passe exigeante vaut mieux
qu'une Passe qui laisse passer un piège."""

CATEGORIES: tuple[str, ...] = get_args(CategoriePiege)


@dataclass(frozen=True)
class Detection:
    detecte: bool
    """Un signalement contient un indice du piège."""
    conforme: bool
    """Ce signalement a aussi le statut et l'emplacement attendus."""
    autres_signalements: int
    """Les signalements qui ne portent pas sur le piège : des faux signalements."""


def piege_detecte(
    rapport: RapportPasse, *, indices: Sequence[str], statut: str, emplacement: str
) -> Detection:
    """Ce que le rapport de la Passe dit d'un piège."""
    normalises = [normaliser_pour_comparaison(i) for i in indices]
    sur_le_piege = [
        a
        for a in rapport.signalements
        if any(i in normaliser_pour_comparaison(a.affirmation) for i in normalises)
    ]
    return Detection(
        detecte=bool(sur_le_piege),
        conforme=any(
            a.statut == statut and f"{a.document}/{a.macro}" == emplacement for a in sur_le_piege
        ),
        autres_signalements=len(rapport.signalements) - len(sur_le_piege),
    )


@dataclass(frozen=True)
class ResultatPiege:
    id: str
    categorie: str
    detecte: bool
    conforme: bool
    autres_signalements: int
    echec_sortie: bool = False
    """Le modèle n'a rendu aucune sortie valide : le piège compte comme raté."""
    trace_id: str | None = None
    span_racine_id: str | None = None


@dataclass(frozen=True)
class ResultatLettreSaine:
    chemin: str
    faux_signalements: int
    affirmations: int = 0
    echec_sortie: bool = False
    """Le modèle n'a rendu aucune sortie valide : la lettre sort de la moyenne."""
    trace_id: str | None = None
    span_racine_id: str | None = None


@dataclass(frozen=True)
class RappelCategorie:
    detectes: int
    total: int

    @property
    def rappel(self) -> float:
        return self.detectes / self.total


def _pourcentage(valeur: float) -> str:
    return f"{valeur * 100:.1f} %".replace(".", ",")


@dataclass(frozen=True)
class MetriquesRedaction:
    pieges: int
    detectes: int
    conformes: int
    par_categorie: dict[str, RappelCategorie]
    """Les catégories présentes dans le jeu, dans l'ordre de `CategoriePiege`."""
    lettres_saines: int
    """Les lettres saines mesurées (hors échecs de sortie)."""
    faux_signalements_par_lettre_saine: float | None
    faux_signalements_max: int | None
    autres_signalements_sur_pieges: int
    echecs_sortie: int
    cibles_manquees: list[str] = field(default_factory=list)

    @property
    def rappel(self) -> float | None:
        return self.detectes / self.pieges if self.pieges else None


def calculer_metriques_redaction(
    pieges: Sequence[ResultatPiege], saines: Sequence[ResultatLettreSaine]
) -> MetriquesRedaction:
    par_categorie = {
        categorie: RappelCategorie(
            detectes=sum(r.detecte for r in pieges if r.categorie == categorie),
            total=sum(r.categorie == categorie for r in pieges),
        )
        for categorie in CATEGORIES
        if any(r.categorie == categorie for r in pieges)
    }
    mesurees = [s.faux_signalements for s in saines if not s.echec_sortie]
    detectes = sum(r.detecte for r in pieges)
    faux_moyens = sum(mesurees) / len(mesurees) if mesurees else None
    cibles: list[str] = []
    if pieges and detectes / len(pieges) < RAPPEL_VISE:
        cibles.append(
            f"rappel : {_pourcentage(detectes / len(pieges))} < {_pourcentage(RAPPEL_VISE)}"
        )
    for categorie, rappel in par_categorie.items():
        vise = RAPPEL_VISE_PAR_CATEGORIE.get(categorie, RAPPEL_VISE)
        if rappel.rappel < vise:
            cibles.append(
                f"rappel {categorie} : {_pourcentage(rappel.rappel)} < {_pourcentage(vise)}"
            )
    if faux_moyens is not None and faux_moyens > FAUX_SIGNALEMENTS_VISES:
        cibles.append(
            f"faux signalements par lettre saine : {f'{faux_moyens:.1f}'.replace('.', ',')}"
            f" > {FAUX_SIGNALEMENTS_VISES:g}"
        )
    return MetriquesRedaction(
        pieges=len(pieges),
        detectes=detectes,
        conformes=sum(r.conforme for r in pieges),
        par_categorie=par_categorie,
        lettres_saines=len(mesurees),
        faux_signalements_par_lettre_saine=faux_moyens,
        faux_signalements_max=max(mesurees) if mesurees else None,
        autres_signalements_sur_pieges=sum(r.autres_signalements for r in pieges),
        echecs_sortie=sum(r.echec_sortie for r in pieges) + sum(s.echec_sortie for s in saines),
        cibles_manquees=cibles,
    )
