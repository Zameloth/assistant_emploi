import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from assistant_emploi.depot.compilation import ResultatCompilation
from assistant_emploi.depot.fichiers import (
    Attentes,
    Brouillons,
    ContenuCv,
    Coordonnees,
    EntrepriseCible,
    Envoi,
    EtatCandidature,
    Evenement,
    FicheProjet,
    LettreValidee,
    OffreSuivie,
    SuiviCandidature,
)

CANDIDATURES = "Candidatures"
"""Le dossier du Dépôt emploi qui contient un dossier par Candidature."""


class CommitInconnu(Exception):
    """Le commit n'est pas dans l'historique du Dépôt (réécrit) : tout est à reconstruire."""


class CandidatureInconnue(LookupError):
    """Aucun dossier de Candidature de ce nom dans le Dépôt emploi."""


class EcrituresBloquees(RuntimeError):
    """Un conflit au rebase attend Théo : aucune écriture n'est faite tant qu'il dure."""


class EcritureRefusee(ValueError):
    """L'écriture demandée contredit le suivi de la Candidature (transition interdite…)."""


def verifier_nom_de_dossier(dossier: str) -> str:
    """Un nom de dossier de Candidature est un seul composant de chemin, ni `.` ni `..` :
    lève `CandidatureInconnue` sinon, pour qu'aucun nom ne sorte de `Candidatures/`."""
    if dossier in ("", ".", "..") or "/" in dossier or "\\" in dossier or "\0" in dossier:
        raise CandidatureInconnue(dossier)
    return dossier


class NouvelleCandidature(BaseModel):
    """Une Candidature à créer « en préparation », dans `Candidatures/<Entreprise>_<date>/`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    offre: OffreSuivie
    date: dt.date
    """Le jour de la décision de postuler : il date le dossier et le premier événement."""
    note: str | None = None


@dataclass(frozen=True)
class Modifications:
    """Les fichiers changés depuis un commit, pour reconstruire le cache."""

    tete: str
    """Le commit de tête, à redonner à la reconstruction suivante."""
    chemins: list[str]
    """Les fichiers ajoutés ou modifiés (un renommage y met le nouveau chemin)."""
    supprimes: list[str] = field(default_factory=list)
    """Les fichiers supprimés (un renommage y met l'ancien chemin)."""


class Transition(BaseModel):
    """Un changement d'état de la Candidature, daté ; l'Envoi porte sa date et sa Source."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    vers: EtatCandidature
    date: dt.date | dt.datetime
    note: str | None = None
    envoi: Envoi | None = None
    """Exigé pour passer à « envoyée », et seulement pour elle."""


class VarianteCv(BaseModel):
    """Ce que l'agent écrit dans une Variante CV : le fichier de contenu de base, `\\jobtitle`
    et `\\cvaccroche`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    contenu: str
    jobtitle: str
    cvaccroche: str


class SourcesACompiler(BaseModel):
    """La lettre et la Variante CV à compiler, telles que l'agent les a écrites."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    lettre_tex: str
    cv_tex: str


class Depot(Protocol):
    """Port `Depot` : lecture du Dépôt emploi, dont le service Dépôt est le seul détenteur.

    Adaptateurs : `ClientDepot` (client HTTP de l'API interne, réel), `ServiceDepot` (le cœur
    lui-même, côté service), `depot_factice` (le persona monté dans un dépôt git temporaire).
    Les écritures arrivent avec chaque fonctionnalité, en méthodes typées.
    """

    def attentes(self) -> Attentes: ...

    def entreprises_cibles(self) -> list[EntrepriseCible]: ...

    def coordonnees(self) -> Coordonnees: ...

    def fiches_projet(self) -> list[FicheProjet]: ...

    def claude_md(self) -> str:
        """Le `CLAUDE.md` : règles de style, liste « pas d'expérience », interdits."""
        ...

    def contenus_cv(self) -> list[ContenuCv]:
        """Les fichiers de contenu du CV, en français et en anglais."""
        ...

    def compiler(self, lettre_tex: str, cv_tex: str) -> list[ResultatCompilation]:
        """Compile la lettre et la Variante CV avec les templates du Dépôt (ADR 0001).

        Un échec (TeX absent, répertoire manquant, délai, `\\input` final refusé) est un résultat
        en échec, jamais une exception.
        """
        ...

    def suivis(self) -> dict[str, SuiviCandidature]:
        """Le `suivi.yaml` de chaque Candidature, par nom de dossier."""
        ...

    def suivi(self, dossier: str) -> SuiviCandidature:
        """Le `suivi.yaml` d'une Candidature ; lève `CandidatureInconnue` sans ce dossier."""
        ...

    def creer_candidature(self, nouvelle: NouvelleCandidature) -> str:
        """Crée la Candidature « en préparation » en un commit ; renvoie son nom de dossier."""
        ...

    def ajouter_evenement(self, dossier: str, evenement: Evenement) -> None:
        """Ajoute un événement daté au journal de la Candidature, en un commit."""
        ...

    def appliquer_transition(self, dossier: str, transition: Transition) -> None:
        """Change l'état de la Candidature et le note au journal, en un commit.

        Lève `EcritureRefusee` si la machine à états refuse la transition.
        """
        ...

    def ecrire_variante_cv(
        self, dossier: str, *, contenu: str, jobtitle: str, cvaccroche: str
    ) -> str:
        """Écrit la Variante CV de la Candidature en brouillon, sans commit ; renvoie son chemin.

        Lève `CandidatureInconnue`, ou `EcritureRefusee` (contenu inconnu, accolades non
        équilibrées).
        """
        ...

    def ecrire_lettre(self, dossier: str, *, macros: Mapping[str, str]) -> str:
        """Écrit la lettre de la Candidature en brouillon (ses macros, puis le template du
        Dépôt), sans commit ; renvoie son chemin."""
        ...

    def brouillons(self, dossier: str) -> Brouillons:
        """Les brouillons de la Candidature (Variante CV, lettre), non commités."""
        ...

    def compiler_brouillons(self, dossier: str) -> list[ResultatCompilation]:
        """Compile les brouillons de la Candidature et laisse chaque PDF à côté de son
        brouillon, sans commit ; un échec est un résultat, jamais une exception."""
        ...

    def lettres_validees(self) -> list[LettreValidee]:
        """Les lettres commitées de `lettre_motivation/`, la plus récente en tête."""
        ...

    def modifications_depuis(self, commit: str | None) -> Modifications:
        """Les fichiers modifiés entre `commit` et la tête ; tous les fichiers suivis si None.

        Lève `CommitInconnu` si `commit` n'est pas dans l'historique.
        """
        ...
