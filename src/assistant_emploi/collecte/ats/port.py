"""Sortie normalisée des ATS, port `Ats` et erreurs."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from assistant_emploi.collecte.vocabulaire import ChampsCollectes, Contrat, Teletravail
from assistant_emploi.texte import Langue


class ErreurAts(Exception):
    """L'ATS n'a pas pu répondre (statut inattendu, limite de débit épuisée)."""


class BoardInconnu(Exception):
    """Le slug n'existe pas chez l'ATS : ce n'est pas une erreur de l'ATS (`ErreurAts`).

    Chez SmartRecruiters, un slug inconnu répond 200 avec une liste vide : un board vide
    y est indiscernable d'un slug inconnu.
    """


@dataclass(frozen=True)
class OffreAts:
    """Une Offre telle que l'ATS la publie, dans un format commun à tous les ATS."""

    cle_ats: str  # `<ats>:<slug>:<id>`, comme `ReferenceUrl.cle_ats`
    intitule: str
    entreprise: str
    lieu: str
    contrat: Contrat | None
    teletravail: Teletravail | None
    texte: str
    langue: Langue | None
    url_candidature: str
    publiee_le: datetime | None = None
    """Publication (ou dernière mise à jour publiée) d'après l'ATS ; `None` s'il ne la donne pas."""

    @property
    def champs(self) -> ChampsCollectes:
        return ChampsCollectes(self.contrat, self.teletravail)


class Ats(Protocol):
    """Un ATS à l'API publique : une Offre par son ID, ou tout le board d'une entreprise."""

    nom: str

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        """L'Offre, ou `None` si elle n'existe plus. `BoardInconnu` si le slug n'existe pas.

        `entreprise` sert de nom quand l'API ne le donne pas (sinon le slug).
        """
        ...

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        """Toutes les Offres publiées du board. `BoardInconnu` si le slug n'existe pas."""
        ...


class LimiteDeDebit(ErreurAts):
    """L'ATS répond encore 429 après toutes les reprises."""
