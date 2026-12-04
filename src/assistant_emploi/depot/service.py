"""Cœur du service Dépôt : seul détenteur du clone du Dépôt emploi (ADR 0001)."""

import logging
import os
import re
import signal
import subprocess
import threading
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from assistant_emploi.depot import brouillons as fichiers_brouillons
from assistant_emploi.depot.compilation import (
    ConfigCompilation,
    DocumentCompile,
    ResultatCompilation,
    compiler_documents,
)
from assistant_emploi.depot.fichiers import (
    Attentes,
    Brouillons,
    ContenuCv,
    Coordonnees,
    DepotFileError,
    EntrepriseCible,
    Evenement,
    FicheProjet,
    LettreValidee,
    SuiviCandidature,
    dump_suivi,
    load_attentes,
    load_claude_md,
    load_coordonnees,
    load_entreprises_cibles,
    load_fiches_projet,
    load_profil,
    load_suivi,
    reecrire_suivi,
)
from assistant_emploi.depot.port import (
    CANDIDATURES,
    CandidatureInconnue,
    CommitInconnu,
    EcritureRefusee,
    EcrituresBloquees,
    Modifications,
    NouvelleCandidature,
    Transition,
    verifier_nom_de_dossier,
)
from assistant_emploi.suivi.etats import TransitionRefusee, appliquer_transition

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


class CommandeGitEchouee(RuntimeError):
    """Une commande git a échoué."""


class CloneInvalide(RuntimeError):
    """Le volume du clone n'est ni vide ni un clone valide (clone interrompu, autre contenu)."""


_HORS_NOM_DE_DOSSIER = re.compile(r"[^A-Za-z0-9]+")

PREFIXE_CONFLIT = "assistant/conflit-"
REFUS_NON_FAST_FORWARD = ("(fetch first)", "(non-fast-forward)")


@dataclass(frozen=True)
class Etat:
    branche_conflit: str | None = None
    """La branche `assistant/conflit-<sha>` qui garde les commits en conflit, ou None."""

    commits_en_attente: int = 0
    """Les commits locaux pas encore poussés (repris à la synchronisation suivante)."""

    @property
    def bloque(self) -> bool:
        return self.branche_conflit is not None


@dataclass(frozen=True)
class Ecriture:
    commit: str
    """Le commit qui porte l'écriture (la tête si rien n'a changé)."""
    poussee: bool
    """Faux si le push a échoué : le commit attend la synchronisation suivante."""


TIMEOUT_GIT = 120.0
"""Délai par défaut d'une commande git, en secondes : un fetch bloqué ne garde pas le verrou."""


def _git(
    dossier: Path, *arguments: str, env: dict[str, str] | None = None, timeout: float = TIMEOUT_GIT
) -> str:
    commande = ["git", "-c", "core.quotePath=false", *arguments]
    with subprocess.Popen(
        commande,
        cwd=dossier,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, **IDENTITE_GIT, **(env or {})},
        start_new_session=True,
    ) as processus:
        try:
            sortie, erreurs = processus.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            # Tout le groupe : ssh ou un transport lancé par git garderait les pipes ouverts.
            os.killpg(processus.pid, signal.SIGKILL)
            processus.communicate()
            raise CommandeGitEchouee(
                f"git {' '.join(arguments)} : délai de {timeout:g} s dépassé"
            ) from None
    if processus.returncode != 0:
        raise CommandeGitEchouee(f"git {' '.join(arguments)} : {erreurs.strip()}")
    return sortie


class ServiceDepot:
    """Le clone du Dépôt emploi et toutes les opérations git, sous un verrou unique."""

    def __init__(
        self,
        racine: Path,
        env: dict[str, str] | None = None,
        timeout: float = TIMEOUT_GIT,
        compilation: ConfigCompilation | None = None,
    ) -> None:
        self._racine = racine
        self._env = env or {}
        self._timeout = timeout
        self._compilation = compilation or ConfigCompilation()
        self._verrou = threading.RLock()
        self._etat = Etat()

    @classmethod
    def ouvrir(
        cls,
        racine: Path,
        distant: str | Path,
        env: dict[str, str] | None = None,
        timeout: float = TIMEOUT_GIT,
        compilation: ConfigCompilation | None = None,
    ) -> "ServiceDepot":
        """Ouvre le clone de `racine`, en clonant `distant` si le dossier est vide ou absent."""
        if not racine.exists() or not any(racine.iterdir()):
            racine.mkdir(parents=True, exist_ok=True)
            _git(racine, "clone", str(distant), ".", env=env, timeout=timeout)
        service = cls(racine, env, timeout, compilation)
        service._verifier_le_clone()
        return service

    def etat(self) -> Etat:
        return self._etat

    def clone_valide(self) -> bool:
        """Vrai si le clone a un HEAD lisible (sans prendre le verrou)."""
        try:
            self._git("rev-parse", "--verify", "--quiet", "HEAD")
        except CommandeGitEchouee:
            return False
        return True

    def synchroniser(self) -> None:
        """Tire le Dépôt distant en rebasant les commits locaux pas encore poussés, puis les pousse.

        Sur un conflit au rebase, rien n'est forcé ni perdu : les commits locaux sont sauvés sur
        une nouvelle branche `assistant/conflit-<sha>` poussée au distant, puis le clone revient
        sur l'amont pour que les lectures suivent Théo. Les écritures restent bloquées tant que
        cette branche existe sur le distant. Lève `CommandeGitEchouee` si le distant est
        injoignable.
        """
        with self._verrou:
            self._git("fetch", "--prune")
            try:
                self._git("rebase", "@{upstream}")
            except CommandeGitEchouee:
                if not self._rebase_en_cours():
                    raise
                en_conflit = self._git("diff", "--name-only", "--diff-filter=U").split()
                self._git("rebase", "--abort")
                non_sauvee = self._sauver_le_conflit(en_conflit)
            else:
                non_sauvee = None
                self._pousser()
            self._etat = Etat(
                branche_conflit=non_sauvee or self._branche_de_conflit_distante(),
                commits_en_attente=self._en_attente(),
            )

    def ecrire(self, message: str, modification: Modification) -> Ecriture:
        """Tire, applique `modification`, commite les chemins qu'elle renvoie et pousse.

        Renvoie le commit qui porte l'écriture et s'il est poussé. Si Théo a poussé entre le
        pull et le push, le commit est rebasé et repoussé aussitôt ; un autre refus
        (authentification, réseau) le laisse en attente de la synchronisation suivante. Seuls
        les chemins renvoyés sont commités ; tout autre changement de fichier suivi est annulé,
        et une modification qui lève ne laisse rien. Lève `EcrituresBloquees` pendant un
        conflit, `CommandeGitEchouee` si le distant est injoignable avant l'écriture.
        """
        with self._verrou:
            self.synchroniser()
            if self._etat.bloque:
                raise EcrituresBloquees(self._etat.branche_conflit)
            non_suivis = self._non_suivis()
            try:
                chemins = list(modification(self._racine))
                if chemins:
                    self._git("add", "--all", "--", *chemins)
                if chemins and self._git("diff", "--cached", "--name-only", "--", *chemins):
                    self._git("commit", "--message", message, "--", *chemins)
            except BaseException:
                for nouveau in self._non_suivis() - non_suivis:
                    (self._racine / nouveau).unlink(missing_ok=True)
                raise
            finally:
                # Rien de non commité ne reste suivi ni indexé : les lectures et les pulls
                # suivants voient un clone propre. Les fichiers non suivis d'avant restent.
                self._git("reset", "--hard", "--quiet", "HEAD")
            commit = self._tete()
            if not self._pousser():
                self.synchroniser()
            if self._etat.bloque:
                return Ecriture(commit=commit, poussee=False)
            self._etat = replace(self._etat, commits_en_attente=self._en_attente())
            return Ecriture(commit=self._tete(), poussee=self._etat.commits_en_attente == 0)

    def modifications_depuis(self, commit: str | None) -> Modifications:
        """Les fichiers changés entre `commit` et la tête ; tous les fichiers suivis si None."""
        with self._verrou:
            tete = self._tete()
            if commit is None:
                return Modifications(tete=tete, chemins=sorted(self._liste("ls-files", "-z")))
            try:
                self._git("cat-file", "-e", "--end-of-options", f"{commit}^{{commit}}")
            except CommandeGitEchouee as erreur:
                raise CommitInconnu(commit) from erreur
            champs = self._liste(
                "diff", "--name-status", "--no-renames", "-z", "--end-of-options", commit, tete
            )
            statuts = dict(zip(champs[1::2], champs[0::2], strict=True))
            return Modifications(
                tete=tete,
                chemins=sorted(c for c, statut in statuts.items() if statut != "D"),
                supprimes=sorted(c for c, statut in statuts.items() if statut == "D"),
            )

    def attentes(self) -> Attentes:
        with self._lecture():
            return load_attentes(self._racine / "attentes.yaml")

    def entreprises_cibles(self) -> list[EntrepriseCible]:
        with self._lecture():
            return load_entreprises_cibles(self._racine / "entreprises_cibles.yaml")

    def coordonnees(self) -> Coordonnees:
        with self._lecture():
            return load_coordonnees(self._racine / "lettre_motivation" / "profil.tex")

    def claude_md(self) -> str:
        with self._lecture():
            return load_claude_md(self._racine / "CLAUDE.md")

    def profil(self, langue: Literal["fr", "en"] = "fr") -> str:
        """Le Profil : le contenu du CV dans la langue demandée."""
        fichier = {"fr": "fr_content.tex", "en": "eng_content.tex"}[langue]
        with self._lecture():
            return load_profil(self._racine / "cv" / fichier)

    def contenus_cv(self) -> list[ContenuCv]:
        """Les fichiers de contenu du CV (`cv/fr_content*.tex`, `cv/eng_content*.tex`)."""
        with self._lecture():
            return [
                ContenuCv(
                    nom=fichier.stem,
                    langue=fichiers_brouillons.LANGUE_DU_FICHIER[langue],
                    tex=load_profil(fichier),
                )
                for langue, prefixe in fichiers_brouillons.PREFIXE_CONTENU.items()
                for fichier in sorted((self._racine / "cv").glob(f"{prefixe}*.tex"))
                if fichier.stem == prefixe or fichier.stem.startswith(f"{prefixe}_")
            ]

    def fiche_projet(self, id: str) -> FicheProjet | None:
        return next((fiche for fiche in self.fiches_projet() if fiche.id == id), None)

    def compiler(self, lettre_tex: str, cv_tex: str) -> list[ResultatCompilation]:
        """Compile la lettre et la Variante CV, sous le verrou unique, dans une copie temporaire
        du clone : le Dépôt n'est pas modifié. Un échec est un résultat, jamais une exception."""
        with self._verrou:
            return compiler_documents(
                self._racine, {"lettre": lettre_tex, "cv": cv_tex}, self._compilation
            )

    def fiches_projet(self) -> list[FicheProjet]:
        with self._lecture():
            return load_fiches_projet(self._racine / "projets")

    def suivis(self) -> dict[str, SuiviCandidature]:
        """Le `suivi.yaml` de chaque Candidature, par nom de dossier (`<Entreprise>_<date>`)."""
        with self._lecture():
            return {
                suivi.parent.name: load_suivi(suivi)
                for suivi in sorted((self._racine / CANDIDATURES).glob("*/suivi.yaml"))
            }

    def suivi(self, dossier: str) -> SuiviCandidature:
        with self._lecture():
            return load_suivi(self._chemin_suivi(dossier))

    def creer_candidature(self, nouvelle: NouvelleCandidature) -> str:
        """Crée `Candidatures/<Entreprise>_<AAAA-MM-JJ>/suivi.yaml` « en préparation »."""
        suivi = SuiviCandidature(
            etat="en_preparation",
            offre=nouvelle.offre,
            evenements=[
                Evenement(
                    date=nouvelle.date,
                    type="changement_etat",
                    vers="en_preparation",
                    note=nouvelle.note,
                )
            ],
        )
        cree: list[str] = []

        def creer(racine: Path) -> list[str]:
            dossier = _dossier_libre(
                racine / CANDIDATURES, _nom_de_dossier(nouvelle.offre.entreprise, nouvelle.date)
            )
            chemin = racine / CANDIDATURES / dossier / "suivi.yaml"
            chemin.parent.mkdir(parents=True)
            chemin.write_text(dump_suivi(suivi), encoding="utf-8")
            cree.append(dossier)
            return [chemin.relative_to(racine).as_posix()]

        self.ecrire(f"Candidature : création chez {nouvelle.offre.entreprise}", creer)
        return cree[0]

    def ajouter_evenement(self, dossier: str, evenement: Evenement) -> None:
        """Lève `EcritureRefusee` pour un changement d'état : il passe par une transition."""
        if evenement.type == "changement_etat":
            raise EcritureRefusee("un changement d'état passe par une transition, pas le journal")
        self._modifier_suivi(
            dossier,
            f"Candidature {dossier} : {evenement.type}",
            lambda suivi: {"evenements": [*suivi.evenements, evenement]},
        )

    def appliquer_transition(self, dossier: str, transition: Transition) -> None:
        if (transition.vers == "envoyee") != (transition.envoi is not None):
            raise EcritureRefusee("l'Envoi, et lui seul, porte sa date et sa Source")

        def changer(suivi: SuiviCandidature) -> dict[str, object]:
            try:
                etat = appliquer_transition(suivi.etat, transition.vers)
            except TransitionRefusee as refus:
                raise EcritureRefusee(str(refus)) from refus
            evenement = Evenement(
                date=transition.date, type="changement_etat", vers=etat, note=transition.note
            )
            champs: dict[str, object] = {"etat": etat, "evenements": [*suivi.evenements, evenement]}
            if transition.envoi is not None:
                champs["envoi"] = transition.envoi
            return champs

        self._modifier_suivi(dossier, f"Candidature {dossier} : {transition.vers}", changer)

    def ecrire_variante_cv(
        self, dossier: str, *, contenu: str, jobtitle: str, cvaccroche: str
    ) -> str:
        """Écrit la Variante CV de la Candidature en brouillon, sans commit ; renvoie son chemin.

        `contenu` est le fichier de contenu de base (`fr_content`, `eng_content`…), qui fixe la
        langue du nom (`cv/cv_<langue>_<entreprise>.tex`).
        """
        langue = fichiers_brouillons.langue_du_contenu(contenu)
        with self._verrou:
            entreprise = self.suivi(dossier).offre.entreprise
            if not (self._racine / "cv" / f"{contenu}.tex").is_file():
                raise EcritureRefusee(f"fichier de contenu absent du Dépôt : cv/{contenu}.tex")
            source = fichiers_brouillons.source_variante_cv(dossier, contenu, jobtitle, cvaccroche)
            chemin = fichiers_brouillons.chemin_libre(
                self._racine,
                dossier,
                fichiers_brouillons.base_variante_cv(langue, entreprise),
                self._est_suivi,
            )
            (self._racine / chemin).write_text(source, encoding="utf-8")
            return chemin

    def ecrire_lettre(self, dossier: str, *, macros: Mapping[str, str]) -> str:
        """Écrit la lettre de la Candidature en brouillon, sans commit ; renvoie son chemin.

        Les `macros` sont définies par `\\def`, puis le template de lettre du Dépôt est chargé
        (`template_v2`, sinon `template`) ; les templates ne sont jamais modifiés.
        """
        with self._verrou:
            entreprise = self.suivi(dossier).offre.entreprise
            repertoire = self._racine / "lettre_motivation"
            template = next(
                (
                    t
                    for t in fichiers_brouillons.TEMPLATES_LETTRE
                    if (repertoire / f"{t}.tex").is_file()
                ),
                None,
            )
            if template is None:
                raise EcritureRefusee("aucun template de lettre dans lettre_motivation/")
            source = fichiers_brouillons.source_lettre(dossier, macros, template)
            chemin = fichiers_brouillons.chemin_libre(
                self._racine, dossier, fichiers_brouillons.base_lettre(entreprise), self._est_suivi
            )
            (self._racine / chemin).write_text(source, encoding="utf-8")
            return chemin

    def brouillons(self, dossier: str) -> Brouillons:
        """Les brouillons de la Candidature, chacun absent tant qu'il n'est pas écrit."""
        with self._verrou:
            entreprise = self.suivi(dossier).offre.entreprise
            cv = next(
                (
                    chemin
                    for langue in fichiers_brouillons.PREFIXE_CONTENU
                    if (
                        chemin := fichiers_brouillons.chemin_existant(
                            self._racine,
                            dossier,
                            fichiers_brouillons.base_variante_cv(langue, entreprise),
                            self._est_suivi,
                        )
                    )
                ),
                None,
            )
            lettre = fichiers_brouillons.chemin_existant(
                self._racine, dossier, fichiers_brouillons.base_lettre(entreprise), self._est_suivi
            )
            return Brouillons(
                cv=fichiers_brouillons.lire_brouillon(self._racine, cv) if cv else None,
                lettre=fichiers_brouillons.lire_brouillon(self._racine, lettre) if lettre else None,
            )

    def compiler_brouillons(self, dossier: str) -> list[ResultatCompilation]:
        """Compile la lettre et la Variante CV en brouillon de la Candidature et laisse chaque
        PDF à côté de son brouillon, sans commit. Un échec (brouillon absent, erreur TeX) est un
        résultat, jamais une exception."""
        with self._verrou:
            brouillons = self.brouillons(dossier)
            sources: dict[DocumentCompile, str] = {}
            pdfs: dict[DocumentCompile, Path] = {}
            absents: list[ResultatCompilation] = []
            for document, brouillon in (("lettre", brouillons.lettre), ("cv", brouillons.cv)):
                if brouillon is None:
                    absents.append(
                        ResultatCompilation(
                            document=document, reussie=False, erreur="brouillon pas encore écrit"
                        )
                    )
                    continue
                sources[document] = brouillon.tex
                pdfs[document] = (self._racine / brouillon.chemin).with_suffix(".pdf")
            for pdf in pdfs.values():
                pdf.unlink(missing_ok=True)  # pas de PDF périmé si la compilation échoue
            compiles = compiler_documents(self._racine, sources, self._compilation, pdfs)
            return sorted([*compiles, *absents], key=lambda r: r.document != "lettre")

    def lettres_validees(self) -> list[LettreValidee]:
        """Les lettres commitées (`lettre_motivation/lettre_*.tex`), la plus récente en tête."""
        with self._verrou:
            lettres = []
            for chemin in self._liste("ls-files", "-z", "--", "lettre_motivation/lettre_*.tex"):
                horodatage = self._git("log", "-1", "--format=%cI", "--", chemin).strip()
                lettres.append(
                    LettreValidee(
                        chemin=chemin,
                        tex=(self._racine / chemin).read_text(encoding="utf-8"),
                        date=datetime.fromisoformat(horodatage),
                    )
                )
            return sorted(lettres, key=lambda lettre: (lettre.date, lettre.chemin), reverse=True)

    def _est_suivi(self, chemin: str) -> bool:
        return bool(self._git("ls-files", "--", chemin).strip())

    def _modifier_suivi(
        self,
        dossier: str,
        message: str,
        changer: Callable[[SuiviCandidature], dict[str, object]],
    ) -> None:
        """Relit le `suivi.yaml` à jour, y applique `changer` (les champs à remplacer), le
        revalide et le commite seul."""

        def modifier(racine: Path) -> list[str]:
            chemin = self._chemin_suivi(dossier, racine)
            texte = chemin.read_text(encoding="utf-8")
            with self._lecture():
                ancien = load_suivi(chemin)
            nouveau = SuiviCandidature.model_validate({**dict(ancien), **changer(ancien)})
            chemin.write_text(reecrire_suivi(texte, ancien, nouveau), encoding="utf-8")
            return [chemin.relative_to(racine).as_posix()]

        self.ecrire(message, modifier)

    def _chemin_suivi(self, dossier: str, racine: Path | None = None) -> Path:
        """Le `suivi.yaml` du dossier, qui doit être un seul composant de chemin existant."""
        racine = racine or self._racine
        chemin = racine / CANDIDATURES / verifier_nom_de_dossier(dossier) / "suivi.yaml"
        if not chemin.is_file():
            raise CandidatureInconnue(dossier)
        return chemin

    def _verifier_le_clone(self) -> None:
        try:
            racine_git = Path(self._git("rev-parse", "--show-toplevel").strip())
            for ref in ("HEAD", "@{upstream}"):
                self._git("rev-parse", "--verify", ref)
        except CommandeGitEchouee as erreur:
            raise CloneInvalide(
                f"{self._racine} n'est ni vide ni un clone valide du Dépôt emploi : vider le"
                f" volume pour recloner ({erreur})"
            ) from erreur
        if racine_git.resolve() != self._racine.resolve():
            raise CloneInvalide(f"{self._racine} n'est pas la racine d'un clone git")
        self._etat = Etat(
            branche_conflit=self._branche_de_conflit_distante(),
            commits_en_attente=self._en_attente(),
        )

    def _branche_de_conflit_distante(self) -> str | None:
        """La première branche `assistant/conflit-*` du distant que Théo n'a pas fusionnée."""
        refs = self._git(
            "for-each-ref",
            "--format=%(refname:lstrip=3)",
            f"refs/remotes/origin/{PREFIXE_CONFLIT}*",
        ).split()
        return next((b for b in refs if not self._fusionnee(f"origin/{b}")), None)

    def _fusionnee(self, ref: str) -> bool:
        try:
            self._git("merge-base", "--is-ancestor", ref, "@{upstream}")
        except CommandeGitEchouee:
            return False
        return True

    def _sauver_le_conflit(self, en_conflit: list[str]) -> str | None:
        """Sauve HEAD sur une branche de conflit poussée, puis revient sur l'amont.

        Renvoie la branche si elle n'a pas pu être poussée (le clone reste alors sur ses
        commits locaux, et la synchronisation suivante réessaie).
        """
        branche = PREFIXE_CONFLIT + self._git("rev-parse", "--short", "HEAD").strip()
        self._git("branch", "--force", branche, "HEAD")
        try:
            self._git("push", "origin", f"refs/heads/{branche}:refs/heads/{branche}")
        except CommandeGitEchouee:
            logger.exception(
                "Dépôt emploi : conflit au rebase sur %s, branche %s non poussée : clone gardé"
                " sur ses commits locaux, écritures bloquées",
                ", ".join(en_conflit),
                branche,
            )
            return branche
        self._git("reset", "--hard", "@{upstream}")
        logger.error(
            "Dépôt emploi : conflit au rebase sur %s, commits sauvés sur %s, écritures bloquées",
            ", ".join(en_conflit),
            branche,
        )
        return None

    def _liste(self, *arguments: str) -> list[str]:
        """La sortie `-z` d'une commande git, découpée."""
        return [e for e in self._git(*arguments).split("\0") if e]

    @contextmanager
    def _lecture(self) -> Iterator[None]:
        """Sous le verrou ; une erreur de fichier nomme son chemin relatif au Dépôt."""
        with self._verrou:
            try:
                yield
            except DepotFileError as erreur:
                relatif = erreur.chemin.relative_to(self._racine)
                detail = str(erreur).removeprefix(f"{erreur.chemin} : ")
                raise DepotFileError(relatif, detail) from erreur

    def _pousser(self) -> bool:
        """Pousse la branche courante ; renvoie Faux si le distant a avancé (non fast-forward).

        Un autre refus (authentification, réseau, hook) est journalisé comme une erreur : le
        commit attend la synchronisation suivante.
        """
        try:
            self._git("push")
        except CommandeGitEchouee as erreur:
            if any(motif in str(erreur) for motif in REFUS_NON_FAST_FORWARD):
                logger.info("Dépôt emploi : le distant a avancé, push repris après rebase")
                return False
            logger.error("Dépôt emploi : push refusé, commit gardé en attente (%s)", erreur)
        return True

    def _en_attente(self) -> int:
        return int(self._git("rev-list", "--count", "@{upstream}..HEAD"))

    def _non_suivis(self) -> set[str]:
        return set(self._liste("ls-files", "--others", "--exclude-standard", "-z"))

    def _rebase_en_cours(self) -> bool:
        return any(
            (self._racine / self._git("rev-parse", "--git-path", etat).strip()).exists()
            for etat in ("rebase-merge", "rebase-apply")
        )

    def _tete(self) -> str:
        return self._git("rev-parse", "HEAD").strip()

    def _git(self, *arguments: str) -> str:
        return _git(self._racine, *arguments, env=self._env, timeout=self._timeout)


def _nom_de_dossier(entreprise: str, jour: date) -> str:
    """`<Entreprise>_<AAAA-MM-JJ>` : l'entreprise en ASCII, mots reliés par des tirets."""
    ascii_ = unicodedata.normalize("NFKD", entreprise).encode("ascii", "ignore").decode()
    nom = _HORS_NOM_DE_DOSSIER.sub("-", ascii_).strip("-") or "Entreprise"
    return f"{nom}_{jour.isoformat()}"


def _dossier_libre(candidatures: Path, nom: str) -> str:
    """`nom`, ou `nom_2`, `nom_3`… s'il existe déjà (même entreprise, même jour)."""
    dossier, rang = nom, 1
    while (candidatures / dossier).exists():
        rang += 1
        dossier = f"{nom}_{rang}"
    return dossier
