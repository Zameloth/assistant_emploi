"""Cœur du service Dépôt : seul détenteur du clone du Dépôt emploi (ADR 0001)."""

import logging
import os
import subprocess
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from assistant_emploi.depot.fichiers import (
    Attentes,
    EntrepriseCible,
    FicheProjet,
    Profil,
    SuiviCandidature,
    load_attentes,
    load_entreprises_cibles,
    load_fiches_projet,
    load_profil,
    load_suivi,
)
from assistant_emploi.depot.port import CommitInconnu, Modifications

logger = logging.getLogger(__name__)

IDENTITE_GIT = {
    "GIT_AUTHOR_NAME": "Assistant emploi",
    "GIT_AUTHOR_EMAIL": "assistant@assistant-emploi.invalid",
    "GIT_COMMITTER_NAME": "Assistant emploi",
    "GIT_COMMITTER_EMAIL": "assistant@assistant-emploi.invalid",
}


Modification = Callable[[Path], Iterable[str]]
"""Modifie des fichiers sous la racine du clone et renvoie leurs chemins relatifs à commiter.

Seuls ces chemins sont commités : les brouillons non commités du Dépôt restent hors des commits.
"""


class ErreurGit(Exception):
    """Une commande git a échoué."""


class EcrituresBloquees(Exception):
    """Un conflit au rebase attend Théo : aucune écriture n'est faite tant qu'il dure."""


@dataclass(frozen=True)
class Etat:
    conflit: str | None = None
    """Le conflit au rebase qui bloque les écritures, ou None."""

    @property
    def bloque(self) -> bool:
        return self.conflit is not None


def _git(dossier: Path, *arguments: str, env: dict[str, str] | None = None) -> str:
    resultat = subprocess.run(
        ["git", "-c", "core.quotePath=false", *arguments],
        cwd=dossier,
        capture_output=True,
        text=True,
        env={**os.environ, **IDENTITE_GIT, **(env or {})},
    )
    if resultat.returncode != 0:
        raise ErreurGit(f"git {' '.join(arguments)} : {resultat.stderr.strip()}")
    return resultat.stdout


class ServiceDepot:
    """Le clone du Dépôt emploi et toutes les opérations git, sous un verrou unique."""

    def __init__(self, racine: Path, env: dict[str, str] | None = None) -> None:
        self._racine = racine
        self._env = env or {}
        self._verrou = threading.RLock()
        self._etat = Etat()

    @classmethod
    def ouvrir(
        cls, racine: Path, distant: str | Path, env: dict[str, str] | None = None
    ) -> "ServiceDepot":
        """Ouvre le clone de `racine`, en clonant `distant` si le dossier est vide ou absent."""
        if not racine.exists() or not any(racine.iterdir()):
            racine.mkdir(parents=True, exist_ok=True)
            _git(racine, "clone", str(distant), ".", env=env)
        return cls(racine, env)

    def etat(self) -> Etat:
        return self._etat

    def synchroniser(self) -> None:
        """Tire le Dépôt distant en rebasant les commits locaux pas encore poussés, puis les pousse.

        Un conflit au rebase est abandonné (le clone revient à ses commits locaux, rien n'est
        forcé) et bloque les écritures ; chaque synchronisation retente le rebase et lève le
        blocage s'il passe. Lève `ErreurGit` si le distant est injoignable.
        """
        with self._verrou:
            self._git("fetch")
            try:
                # --autostash : une modification interrompue ne bloque pas les pulls suivants.
                self._git("rebase", "--autostash", "@{upstream}")
            except ErreurGit:
                if not self._rebase_en_cours():
                    raise
                en_conflit = self._git("diff", "--name-only", "--diff-filter=U").split()
                self._git("rebase", "--abort")
                self._etat = Etat(conflit=f"conflit au rebase sur {', '.join(en_conflit)}")
                logger.error("Dépôt emploi : %s, écritures bloquées", self._etat.conflit)
                return
            self._etat = Etat()
            self._pousser()

    def ecrire(self, message: str, modification: Modification) -> str:
        """Tire, applique `modification`, commite les chemins qu'elle renvoie et pousse.

        Renvoie le commit qui porte l'écriture (la tête si rien n'a changé). Lève
        `EcrituresBloquees` pendant un conflit au rebase. Un push refusé laisse le commit local :
        la synchronisation suivante le poussera.
        """
        with self._verrou:
            self.synchroniser()
            if self._etat.bloque:
                raise EcrituresBloquees(self._etat.conflit)
            chemins = list(modification(self._racine))
            self._git("add", "--all", "--", *chemins)
            if self._git("diff", "--cached", "--name-only"):
                self._git("commit", "--message", message)
                self._pousser()
            return self._tete()

    def modifications_depuis(self, commit: str | None) -> Modifications:
        """Les fichiers modifiés (ou supprimés) entre `commit` et la tête ; tous si None."""
        with self._verrou:
            tete = self._tete()
            if commit is None:
                sortie = self._git("ls-files")
            else:
                try:
                    self._git("cat-file", "-e", f"{commit}^{{commit}}")
                except ErreurGit as erreur:
                    raise CommitInconnu(commit) from erreur
                sortie = self._git("diff", "--name-only", "--no-renames", commit, tete)
            return Modifications(tete=tete, chemins=sorted(sortie.splitlines()))

    def attentes(self) -> Attentes:
        with self._verrou:
            return load_attentes(self._racine / "attentes.yaml")

    def entreprises_cibles(self) -> list[EntrepriseCible]:
        with self._verrou:
            return load_entreprises_cibles(self._racine / "entreprises_cibles.yaml")

    def profil(self) -> Profil:
        with self._verrou:
            return load_profil(self._racine / "lettre_motivation" / "profil.tex")

    def fiches_projet(self) -> list[FicheProjet]:
        with self._verrou:
            return load_fiches_projet(self._racine / "projets")

    def suivis(self) -> dict[str, SuiviCandidature]:
        """Le `suivi.yaml` de chaque Candidature, par nom de dossier (`<Entreprise>_<date>`)."""
        with self._verrou:
            return {
                suivi.parent.name: load_suivi(suivi)
                for suivi in sorted((self._racine / "Candidatures").glob("*/suivi.yaml"))
            }

    def _pousser(self) -> None:
        try:
            self._git("push")
        except ErreurGit as erreur:
            logger.warning(
                "Dépôt emploi : push reporté à la prochaine synchronisation (%s)", erreur
            )

    def _rebase_en_cours(self) -> bool:
        return any(
            (self._racine / self._git("rev-parse", "--git-path", etat).strip()).exists()
            for etat in ("rebase-merge", "rebase-apply")
        )

    def _tete(self) -> str:
        return self._git("rev-parse", "HEAD").strip()

    def _git(self, *arguments: str) -> str:
        return _git(self._racine, *arguments, env=self._env)
