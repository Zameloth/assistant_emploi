"""Le rapport structuré des vérifications, repris par la génération du Dossier, la Passe de
vérification et l'écran de Relecture : typé, sérialisable (`model_dump(mode="json")`)."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, computed_field


class IdControle(StrEnum):
    """Identifiants stables des contrôles : l'API et l'écran de Relecture s'y réfèrent."""

    COMPILATION = "compilation"
    UNE_PAGE = "une_page"
    MACROS_AUTORISEES = "macros_autorisees"
    FICHES_CITEES = "fiches_citees"
    TERMES_INTERDITS = "termes_interdits"
    ENTREPRISE_POSTE = "entreprise_poste"
    LANGUE = "langue"
    LONGUEUR_MOTIVATION = "longueur_motivation"
    TIRETS = "tirets"
    LISTES = "listes"


class Statut(StrEnum):
    OK = "ok"
    ECHEC = "echec"
    NON_EVALUE = "non_evalue"
    """Le contrôle n'a pas pu s'exécuter (TeX absent, donnée manquante) : il ne passe pas."""


Document = Literal["lettre", "cv"]


class Detail(BaseModel):
    """Un constat localisé : où (document, macro) et quoi (code stable, message en français)."""

    code: str
    message: str
    document: Document | None = None
    macro: str | None = None
    extrait: str | None = None


class Controle(BaseModel):
    id: IdControle
    statut: Statut
    details: list[Detail] = []


class RapportVerification(BaseModel):
    controles: list[Controle]

    @computed_field
    @property
    def reussi(self) -> bool:
        """Vrai si chaque contrôle passe : un échec ou un contrôle non évalué bloque."""
        return all(c.statut == Statut.OK for c in self.controles)
