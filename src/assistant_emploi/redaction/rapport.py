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


# --- Passe de vérification -------------------------------------------------------------------


class StatutAffirmation(StrEnum):
    """Le statut d'une affirmation factuelle après la Passe de vérification."""

    ETAYEE = "etayee"
    """Un passage de Fiche projet (ou du `CLAUDE.md`), retrouvé mot pour mot, la soutient."""
    NON_ETAYEE = "non_etayee"
    """Aucun passage ne la soutient, ou le passage cité la contredit ou est introuvable."""
    INTERDITE = "interdite"
    """Elle nomme un sujet de la liste « pas d'expérience » ou passe outre une mise en garde
    d'une Fiche projet (« ce qu'il ne faut pas survendre »)."""


class Affirmation(BaseModel):
    """Une affirmation factuelle d'un texte du Dossier, rattachée à sa source.

    `id` est stable : il ne dépend que de l'emplacement et du texte de l'affirmation, si bien
    qu'une affirmation inchangée garde son identifiant d'une passe à l'autre (après une
    édition), et le geste de Théo sur son signalement avec elle.
    """

    id: str
    affirmation: str
    """L'affirmation, recopiée du texte vérifié."""
    fiche_id: str | None = None
    """La Fiche projet (son identifiant) qui la soutient, ou `CLAUDE.md`."""
    passage: str | None = None
    """Le passage de cette source, recopié mot pour mot."""
    statut: StatutAffirmation
    motif: str = ""
    """Pourquoi elle est signalée (ou ce qui la soutient), en une phrase."""
    code: str | None = None
    """Le constat déterministe qui a fixé le statut : `citation_introuvable`,
    `fiche_inconnue`, `terme_interdit` ; vide quand le statut est celui du modèle."""
    document: Document | None = None
    macro: str | None = None
    texte_libre: str | None = None

    @property
    def signalee(self) -> bool:
        return self.statut != StatutAffirmation.ETAYEE


class RapportPasse(BaseModel):
    """Le rapport de la Passe de vérification : chaque affirmation factuelle et son statut.

    Il signale sans bloquer : `signalements` est ce que l'écran de Relecture présente en tête,
    chacun en attente d'un geste de Théo (À corriger, Faux signalement, Fait nouveau).
    """

    affirmations: list[Affirmation]
    version_prompt: str
    modele: str
    trace: str | None = None
    """L'identifiant de la trace Langfuse de la passe, si elle a été exportée."""

    @property
    def signalements(self) -> list[Affirmation]:
        return [a for a in self.affirmations if a.signalee]

    @computed_field
    @property
    def taux_non_etayees(self) -> float:
        """La part des affirmations signalées (non étayées ou interdites) ; 0 sans affirmation."""
        if not self.affirmations:
            return 0.0
        return len(self.signalements) / len(self.affirmations)
