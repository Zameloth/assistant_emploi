from dataclasses import dataclass
from typing import Protocol

from assistant_emploi.depot.fichiers import (
    Attentes,
    EntrepriseCible,
    FicheProjet,
    Profil,
    SuiviCandidature,
)


class CommitInconnu(Exception):
    """Le commit n'est pas dans l'historique du Dépôt (réécrit) : tout est à reconstruire."""


@dataclass(frozen=True)
class Modifications:
    """Les fichiers modifiés ou supprimés depuis un commit, pour reconstruire le cache."""

    tete: str
    """Le commit de tête, à redonner à la reconstruction suivante."""
    chemins: list[str]


class Depot(Protocol):
    """Port `Depot` : lecture du Dépôt emploi, dont le service Dépôt est le seul détenteur.

    Adaptateurs : `ClientDepot` (client HTTP de l'API interne, réel), `ServiceDepot` (le cœur
    lui-même, côté service), `depot_factice` (le persona monté dans un dépôt git temporaire).
    Les écritures arrivent avec chaque fonctionnalité, en méthodes typées.
    """

    def attentes(self) -> Attentes: ...

    def entreprises_cibles(self) -> list[EntrepriseCible]: ...

    def profil(self) -> Profil: ...

    def fiches_projet(self) -> list[FicheProjet]: ...

    def suivis(self) -> dict[str, SuiviCandidature]:
        """Le `suivi.yaml` de chaque Candidature, par nom de dossier."""
        ...

    def modifications_depuis(self, commit: str | None) -> Modifications:
        """Les fichiers modifiés entre `commit` et la tête ; tous les fichiers suivis si None.

        Lève `CommitInconnu` si `commit` n'est pas dans l'historique.
        """
        ...
