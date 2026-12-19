"""Port `SiteCarriere` : la liste d'un endpoint de site carrière, puis le détail de ses nouvelles
Offres seulement."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from assistant_emploi.collecte.ats.port import OffreAts


@dataclass(frozen=True)
class Board:
    """Ce que le polling suit d'un endpoint : `cle` (`<ats>:<slug>`) préfixe la clé ATS de ses
    Offres et nomme son état technique (`etat_entreprise_cible`)."""

    ats: str
    slug: str

    @property
    def cle(self) -> str:
        return f"{self.ats}:{self.slug.lower()}"


@dataclass(frozen=True)
class OffreListee:
    """Une Offre de la liste : complète si l'endpoint donne tout dès la liste (`offre`), sinon
    l'adresse de son détail, demandé seulement si l'Offre est nouvelle."""

    cle_ats: str
    offre: OffreAts | None = None
    detail: str | None = None


@dataclass(frozen=True)
class Liste:
    offres: list[OffreListee]
    complete: bool
    """Vrai si la liste a été lue jusqu'au bout : une Offre absente n'y est vraiment plus. Une
    lecture arrêtée aux Offres déjà connues ou au plafond de pages ne compte pas les absences."""


Connues = Callable[[Sequence[str]], set[str]]
"""Parmi ces clés ATS, celles des Offres déjà enregistrées."""


class SiteCarriere(Protocol):
    format: str

    def board(self, url: str) -> Board: ...

    def lister(self, url: str, *, entreprise: str, connues: Connues) -> Liste:
        """Les Offres de l'endpoint, les plus récentes d'abord ; la lecture s'arrête à la première
        page dont toutes les Offres sont connues, ou au plafond de pages."""
        ...

    def detailler(self, listee: OffreListee, *, entreprise: str) -> OffreAts | None:
        """L'Offre complète ; `None` si elle n'est plus publiée."""
        ...
