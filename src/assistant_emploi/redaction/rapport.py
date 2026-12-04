"""Le rapport structuré des vérifications, repris par la génération du Dossier, la Passe de
vérification et l'écran de Relecture : typé, sérialisable (`model_dump(mode="json")`)."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, computed_field


class CheckId(StrEnum):
    """Identifiants stables des vérifications : l'API et l'écran de Relecture s'y réfèrent."""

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
    CONCLUSION = "conclusion"


class CheckStatus(StrEnum):
    OK = "ok"
    ECHEC = "echec"
    NON_EVALUE = "non_evalue"
    """La vérification n'a pas pu s'exécuter (TeX absent, donnée manquante) : elle ne passe pas."""


Document = Literal["lettre", "cv", "texte_libre"]


class Detail(BaseModel):
    """Un constat localisé : où (document, macro ou texte libre) et quoi (code stable, message
    en français). Les constats de citation portent aussi `fiche_id` et `passage`."""

    code: str
    message: str
    document: Document | None = None
    macro: str | None = None
    texte_libre: str | None = None
    """Le nom du texte libre concerné (`document` vaut alors `texte_libre`)."""
    extrait: str | None = None
    fiche_id: str | None = None
    passage: str | None = None


class Check(BaseModel):
    id: CheckId
    status: CheckStatus
    details: list[Detail] = []


class RapportVerification(BaseModel):
    checks: list[Check]
    avertissements: list[Detail] = []
    """Ce que Théo doit voir en Relecture sans que cela bloque « prête » (lettre anglaise dans
    un template français…)."""

    @computed_field
    @property
    def reussi(self) -> bool:
        """Vrai si chaque vérification passe : un échec ou une vérification non évaluée bloque."""
        return all(c.status == CheckStatus.OK for c in self.checks)
