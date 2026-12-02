"""Critères éliminatoires : règles de code, jamais de LLM."""

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.depot.fichiers import CriteresEliminatoires, NomCritereEliminatoire


class ChampsOffre(BaseModel):
    """Les champs extraits d'une Offre ; `None` veut dire « inconnu »."""

    model_config = ConfigDict(frozen=True)

    titre: str | None = None
    contrat: str | None = None
    teletravail: Literal["sur_site", "hybride", "full_remote"] | None = None
    region: str | None = None
    experience_min_ans: float | None = None
    """Le minimum d'une fourchette (« 3 à 5 ans » donne 3)."""

    @classmethod
    def depuis_offre_canonique(cls, offre: OffreCanonique, **extraits: Any) -> "ChampsOffre":
        """Les champs que porte déjà l'Offre canonique, complétés par ceux extraits de son texte."""
        return cls(titre=offre.titre, **extraits)


@dataclass(frozen=True)
class Elimination:
    critere: NomCritereEliminatoire
    motif: str


def evaluer_criteres_eliminatoires(
    offre: ChampsOffre, criteres: CriteresEliminatoires
) -> list[Elimination]:
    """Les Critères éliminatoires que l'Offre déclenche ; un champ inconnu n'élimine jamais."""
    eliminations = []
    if offre.contrat is not None and offre.contrat in criteres.contrat.exclus:
        eliminations.append(Elimination("contrat", f"contrat « {offre.contrat} »"))
    motif_lieu = _motif_lieu(offre, criteres)
    if motif_lieu is not None:
        eliminations.append(Elimination("lieu", motif_lieu))
    seuil = criteres.experience.minimum_eliminatoire_ans
    if offre.experience_min_ans is not None and offre.experience_min_ans >= seuil:
        eliminations.append(Elimination("experience", f"{offre.experience_min_ans:g} ans minimum"))
    mot = _mot_exclu(offre.titre, criteres.titre.exclus)
    if mot is not None:
        eliminations.append(Elimination("titre", f"titre « {mot} »"))
    return eliminations


def _mot_exclu(titre: str | None, exclus: list[str]) -> str | None:
    """Le premier mot exclu du titre, en mot entier et sans tenir compte de la casse."""
    if titre is None:
        return None
    return next(
        (m for m in exclus if re.search(rf"\b{re.escape(m)}\b", titre, re.IGNORECASE)), None
    )


def _motif_lieu(offre: ChampsOffre, criteres: CriteresEliminatoires) -> str | None:
    if offre.teletravail == "full_remote":
        return None if criteres.lieu.full_remote_admis else "full remote non admis"
    hors_region = offre.region is not None and _normaliser(offre.region) != _normaliser(
        criteres.lieu.region
    )
    if offre.teletravail in ("sur_site", "hybride") and hors_region:
        return f"{offre.teletravail.replace('_', ' ')} hors {criteres.lieu.region}"
    return None


def _normaliser(texte: str) -> str:
    sans_accents = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode()
    return sans_accents.casefold().strip()
