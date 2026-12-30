"""Cœur du service Dépôt : seul détenteur du clone du Dépôt emploi (ADR 0001)."""

import logging
import os
import re
import signal
import subprocess
import tempfile
import threading
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Literal, cast, get_args

from assistant_emploi.depot import brouillons as fichiers_brouillons
from assistant_emploi.depot.compilation import (
    LIBELLES,
    REPERTOIRES,
    ConfigCompilation,
    DocumentCompile,
    ResultatCompilation,
    compiler_documents,
    document_du_pdf,
    nom_de_pdf,
)
from assistant_emploi.depot.fichiers import (
    AccesAts,
    Attentes,
    Brouillons,
    ChoixDeComparaison,
    ChoixLus,
    ContexteRedaction,
    Coordonnees,
    DepotFileError,
    EntrepriseCible,
    Envoi,
    Evenement,
    FicheProjet,
    GoldenSet,
    JeuRedaction,
    LettreDeCandidature,
    LettreValidee,
    OffreLabellisee,
    Piege,
    ReponseEnregistree,
    ReponseValidee,
    SuiviCandidature,
    VarianteCvCommitee,
    ajouter_entreprise_cible,
    ajouter_fait_nouveau,
    ajouter_interdit_stylistique,
    dump_choix,
    dump_offre_labellisee,
    dump_reponses,
    dump_suivi,
    lire_choix,
    lire_golden_set,
    lire_pieges,
    load_attentes,
    load_claude_md,
    load_coordonnees,
    load_entreprises_cibles,
    load_fiches_projet,
    load_offre_labellisee,
    load_profil,
    load_reponses,
    load_suivi,
    reecrire_suivi,
    retirer_entreprise_cible,
)
from assistant_emploi.depot.port import (
    CANDIDATURES,
    INVENTAIRE,
    CandidatureImportee,
    CandidatureInconnue,
    CandidaturesPassees,
    CommitInconnu,
    DossierExistant,
    EcritureRefusee,
    EcrituresBloquees,
    EtatDepot,
    Modifications,
    NouvelleCandidature,
    PdfAJoindre,
    Transition,
    verifier_nom_de_dossier,
)
from assistant_emploi.suivi.etats import (
    EtatCandidature,
    TransitionRefusee,
    appliquer_transition,
    message_formulaire_clos,
)
from assistant_emploi.texte import Langue, retirer_commentaires_latex

logger = logging.getLogger(__name__)

_TEMPLATE_CHARGE = re.compile(r"\\input\s*\{\s*([A-Za-z0-9_-]+?)(?:\.tex)?\s*\}")
"""Le template qu'une lettre charge : `\\input{template_v2}`."""

GOLDEN_SET = "evaluation/golden_set"
PIEGES = "evaluation/redaction/pieges"
CHOIX_DE_COMPARAISON = "evaluation/redaction/preferences"
FICHES_SUPPLEMENTAIRES = "evaluation/redaction/fiches_supplementaires"
_IDENTIFIANT_DE_FICHIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
"""Un identifiant qui sert de nom de fichier : golden set et Choix de Comparaison."""

DOCUMENTS: tuple[DocumentCompile, ...] = ("cv", "lettre")

ENTREPRISES_CIBLES = "entreprises_cibles.yaml"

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


_SHA = re.compile(r"[0-9a-f]{7,64}")
"""Un identifiant de commit : jamais une option, ni une référence, pour git."""


class _DejaInverse(Exception):
    """Le commit d'inversion existe déjà (reprise après une panne) : son SHA est à rendre."""

    def __init__(self, commit: str) -> None:
        super().__init__(commit)
        self.commit = commit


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
        self._etat = EtatDepot(branche_conflit=None, commits_en_attente=0)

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
        service._garantir_candidatures()
        return service

    def etat(self) -> EtatDepot:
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
        sur l'amont pour que les lectures suivent l'utilisateur. Les écritures restent bloquées tant
        que cette branche existe sur le distant. Lève `CommandeGitEchouee` si le distant est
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
            self._garantir_candidatures()
            self._etat = EtatDepot(
                branche_conflit=non_sauvee or self._branche_de_conflit_distante(),
                commits_en_attente=self._en_attente(),
            )

    def ecrire(
        self,
        message: str,
        modification: Modification,
        annuler: Callable[[], None] | None = None,
    ) -> Ecriture:
        """Tire, applique `modification`, commite les chemins qu'elle renvoie et pousse.

        Renvoie le commit qui porte l'écriture et s'il est poussé. Si l'utilisateur a poussé entre
        le pull et le push, le commit est rebasé et repoussé aussitôt ; un autre refus
        (authentification, réseau) le laisse en attente de la synchronisation suivante. Seuls
        les chemins renvoyés sont commités ; tout autre changement de fichier suivi est annulé,
        et une modification qui lève ne laisse rien. Ce que git ne sait pas défaire (un
        renommage de dossier) l'est par `annuler`, appelé sur tout échec de la modification,
        de l'ajout ou du commit, avant que les fichiers non suivis nouveaux soient supprimés :
        un fichier non suivi déplacé retrouve sa place au lieu d'être pris pour un fichier
        créé. Lève `EcrituresBloquees` pendant un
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
                if annuler is not None:
                    annuler()
                for nouveau in self._non_suivis() - non_suivis:
                    (self._racine / nouveau).unlink(missing_ok=True)
                raise
            finally:
                # Rien de non commité ne reste suivi ni indexé : les lectures et les pulls
                # suivants voient un clone propre. Les fichiers non suivis d'avant restent.
                self._git("reset", "--hard", "--quiet", "HEAD")
                self._garantir_candidatures()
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
            return load_entreprises_cibles(self._racine / ENTREPRISES_CIBLES)

    def ajouter_entreprise_cible(self, entreprise: EntrepriseCible) -> bool:
        """Ajoute l'Entreprise cible à la fin de `entreprises_cibles.yaml`, en un commit ; Faux
        (sans commit) si une entrée a déjà le même ATS et le même slug."""
        ajoutee: list[bool] = []

        def ajouter(racine: Path) -> list[str]:
            chemin = racine / ENTREPRISES_CIBLES
            texte = chemin.read_text(encoding="utf-8") if chemin.exists() else ""
            nouveau = ajouter_entreprise_cible(texte, entreprise)
            ajoutee.append(nouveau is not None)
            if nouveau is None:
                return []
            chemin.write_text(nouveau, encoding="utf-8")
            return [ENTREPRISES_CIBLES]

        with self._verrou:
            # Déjà présente dans le clone : ni fetch, ni rebase, ni push pour un commit vide.
            if isinstance(entreprise.acces, AccesAts) and any(
                isinstance(e.acces, AccesAts)
                and e.acces.ats == entreprise.acces.ats
                and e.acces.slug.lower() == entreprise.acces.slug.lower()
                for e in self.entreprises_cibles()
            ):
                return False
            self.ecrire(f"Entreprises cibles : ajout de {entreprise.nom}", ajouter)
        return ajoutee[0]

    def retirer_entreprise_cible(self, ats: str, slug: str) -> bool:
        """Retire de `entreprises_cibles.yaml` l'entrée de cet ATS et de ce slug, en un commit ;
        Faux (sans commit) si aucune ne correspond."""
        retiree: list[bool] = []

        def retirer(racine: Path) -> list[str]:
            chemin = racine / ENTREPRISES_CIBLES
            texte = chemin.read_text(encoding="utf-8") if chemin.exists() else ""
            nouveau = retirer_entreprise_cible(texte, ats, slug)
            retiree.append(nouveau is not None)
            if nouveau is None:
                return []
            chemin.write_text(nouveau, encoding="utf-8")
            return [ENTREPRISES_CIBLES]

        with self._verrou:
            nom = next(
                (
                    e.nom
                    for e in self.entreprises_cibles()
                    if isinstance(e.acces, AccesAts)
                    and e.acces.ats == ats
                    and e.acces.slug.lower() == slug.lower()
                ),
                slug,
            )
            self.ecrire(f"Entreprises cibles : retrait de {nom}", retirer)
        return retiree[0]

    def coordonnees(self) -> Coordonnees:
        with self._lecture():
            return load_coordonnees(self._racine / "lettre_motivation" / "profil.tex")

    def claude_md(self) -> str:
        with self._lecture():
            return load_claude_md(self._racine / "CLAUDE.md")

    def ajouter_interdit_stylistique(self, interdit: str) -> bool:
        """Ajoute l'interdit aux interdits stylistiques du `CLAUDE.md`, en un commit ; Faux
        (sans commit) s'il y figure déjà. Lève `EcritureRefusee` s'il est vide."""
        if not interdit.strip():
            raise EcritureRefusee("interdit stylistique vide")
        ajoute: list[bool] = []

        def ajouter(racine: Path) -> list[str]:
            nouveau = ajouter_interdit_stylistique(load_claude_md(racine / "CLAUDE.md"), interdit)
            ajoute.append(nouveau is not None)
            if nouveau is None:
                return []
            (racine / "CLAUDE.md").write_text(nouveau, encoding="utf-8")
            return ["CLAUDE.md"]

        self.ecrire("CLAUDE.md : interdit stylistique ajouté en Relecture", ajouter)
        return ajoute[0]

    def ajouter_fait_nouveau(self, fiche_id: str, fait: str) -> bool:
        """Ajoute le fait à la Fiche projet, en un commit ; Faux (sans commit) s'il y figure
        déjà. Lève `EcritureRefusee` s'il est vide ou si la Fiche n'existe pas : l'existence est
        contrôlée sous le verrou, après la synchronisation, car l'utilisateur a pu la supprimer
        ailleurs."""
        if not fait.strip():
            raise EcritureRefusee("fait nouveau vide")
        ajoute: list[bool] = []

        def ajouter(racine: Path) -> list[str]:
            chemin = racine / "projets" / f"{fiche_id}.md"
            if fiche_id not in {f.stem for f in (racine / "projets").glob("*.md")}:
                raise EcritureRefusee(f"aucune Fiche projet {fiche_id!r}")
            nouveau = ajouter_fait_nouveau(chemin.read_text(encoding="utf-8"), fait)
            ajoute.append(nouveau is not None)
            if nouveau is None:
                return []
            chemin.write_text(nouveau, encoding="utf-8")
            return [chemin.relative_to(racine).as_posix()]

        self.ecrire(f"Fiche projet {fiche_id} : fait nouveau ajouté en Relecture", ajouter)
        return ajoute[0]

    def profil(self, langue: Literal["fr", "en"] = "fr") -> str:
        """Le Profil : le contenu du CV dans la langue demandée."""
        fichier = f"{fichiers_brouillons.prefixe_contenu(langue)}.tex"
        with self._lecture():
            return load_profil(self._racine / REPERTOIRES["cv"] / fichier)

    def fiche_projet(self, id: str) -> FicheProjet | None:
        return next((fiche for fiche in self.fiches_projet() if fiche.id == id), None)

    def fiches_projet(self) -> list[FicheProjet]:
        with self._lecture():
            return load_fiches_projet(self._racine / "projets")

    def golden_set(self) -> GoldenSet:
        """Les Offres labellisées de `evaluation/golden_set/` (vide tant que le dossier
        n'existe pas), et les fichiers illisibles, ignorés."""
        with self._lecture():
            return lire_golden_set(self._racine / GOLDEN_SET)

    def jeu_redaction(self) -> JeuRedaction:
        with self._lecture():
            pieges, illisibles = lire_pieges(self._racine / PIEGES)
            return JeuRedaction(
                pieges=pieges,
                lettres_saines=self._lettres_validees(),
                fiches_projet=load_fiches_projet(self._racine / "projets")
                + load_fiches_projet(self._racine / FICHES_SUPPLEMENTAIRES),
                claude_md=load_claude_md(self._racine / "CLAUDE.md"),
                illisibles=illisibles,
            )

    def choix_de_comparaison(self) -> ChoixLus:
        with self._lecture():
            return lire_choix(self._racine / CHOIX_DE_COMPARAISON)

    def ecrire_choix_de_comparaison(self, choix: ChoixDeComparaison) -> None:
        """Écrit `evaluation/redaction/preferences/<id>.yaml` en un commit « Comparaison à
        l'aveugle : <id> »."""
        if not _IDENTIFIANT_DE_FICHIER.fullmatch(choix.id):
            raise EcritureRefusee(f"identifiant de Choix de Comparaison invalide : {choix.id!r}")

        def ecrire(racine: Path) -> list[str]:
            chemin = racine / CHOIX_DE_COMPARAISON / f"{choix.id}.yaml"
            chemin.parent.mkdir(parents=True, exist_ok=True)
            chemin.write_text(dump_choix(choix), encoding="utf-8")
            return [chemin.relative_to(racine).as_posix()]

        self.ecrire(f"Comparaison à l'aveugle : {choix.id}", ecrire)

    def ecrire_offre_labellisee(self, offre: OffreLabellisee) -> None:
        """Écrit `evaluation/golden_set/<id>.md` (le dernier Label de l'Offre l'emporte) en un
        commit « Golden set : <id> ». Lève `EcritureRefusee` pour un identifiant qui n'est pas un
        simple nom de fichier."""
        if not _IDENTIFIANT_DE_FICHIER.fullmatch(offre.id):
            raise EcritureRefusee(f"identifiant de golden set invalide : {offre.id!r}")

        def ecrire(racine: Path) -> list[str]:
            chemin = racine / GOLDEN_SET / f"{offre.id}.md"
            chemin.parent.mkdir(parents=True, exist_ok=True)
            chemin.write_text(dump_offre_labellisee(offre), encoding="utf-8")
            return [chemin.relative_to(racine).as_posix()]

        self.ecrire(f"Golden set : {offre.id}", ecrire)

    def marquer_pieges(self, id_golden: str, pieges: list[Piege]) -> None:
        """Réécrit les pièges de `evaluation/golden_set/<id_golden>.md`, dans l'ordre du
        Protocole, en un commit « Golden set : pièges de <id> » ; le Label et le texte relus du
        fichier restent tels quels. Lève `EcritureRefusee` si le fichier n'existe pas."""
        if not _IDENTIFIANT_DE_FICHIER.fullmatch(id_golden):
            raise EcritureRefusee(f"identifiant de golden set invalide : {id_golden!r}")
        ordonnes = [piege for piege in get_args(Piege) if piege in pieges]

        def ecrire(racine: Path) -> list[str]:
            chemin = racine / GOLDEN_SET / f"{id_golden}.md"
            if not chemin.is_file():
                raise EcritureRefusee(f"aucune Offre labellisée {id_golden!r} au golden set")
            offre = load_offre_labellisee(chemin).model_copy(update={"pieges": ordonnes})
            chemin.write_text(dump_offre_labellisee(offre), encoding="utf-8")
            return [chemin.relative_to(racine).as_posix()]

        self.ecrire(f"Golden set : pièges de {id_golden}", ecrire)

    def annonces(self) -> dict[str, str]:
        """Le texte de l'`annonce.md` de chaque Candidature qui en a une, par nom de dossier."""
        with self._lecture():
            return {
                annonce.parent.name: annonce.read_text(encoding="utf-8")
                for annonce in sorted((self._racine / CANDIDATURES).glob("*/annonce.md"))
            }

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

    def candidatures_passees(self) -> CandidaturesPassees:
        """L'inventaire et les dossiers de `Candidatures/` (les fichiers à sa racine sont
        ignorés), chacun avec le jour de son premier commit, après une synchronisation (le
        distant tiré, les commits en attente poussés) : le plan d'import et son `--dry-run`
        voient ce que l'utilisateur vient de pousser. Lève
        `CommandeGitEchouee` si le distant est injoignable."""
        with self._lecture():
            self.synchroniser()
            racine = self._racine / CANDIDATURES
            inventaire = racine / INVENTAIRE
            premiers = self._premiers_commits()
            dossiers = sorted(d for d in racine.iterdir() if d.is_dir()) if racine.is_dir() else []
            return CandidaturesPassees(
                inventaire=inventaire.read_text(encoding="utf-8") if inventaire.is_file() else None,
                dossiers=[
                    DossierExistant(
                        nom=d.name,
                        premier_commit=premiers.get(d.name),
                        suivi=(d / "suivi.yaml").is_file(),
                        importee=_importee(d / "suivi.yaml"),
                    )
                    for d in dossiers
                ],
            )

    def _premiers_commits(self) -> dict[str, date]:
        """La plus ancienne date d'auteur des commits qui touchent chaque dossier de Candidature
        sous son nom actuel (un historique rebasé ne suit pas l'ordre des dates). Un dossier
        renommé à la main prend la date de ce renommage."""
        premiers: dict[str, date] = {}
        sortie = self._git("log", "--format=%x00%as", "--name-only", "--", CANDIDATURES)
        for bloc in sortie.split("\0")[1:]:
            jour, *chemins = bloc.strip("\n").split("\n")
            for chemin in chemins:
                parties = chemin.split("/")
                if len(parties) > 2 and parties[0] == CANDIDATURES:
                    jour_ = date.fromisoformat(jour)
                    premiers[parties[1]] = min(premiers.get(parties[1], jour_), jour_)
        return premiers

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

        chez = (
            f"chez {nouvelle.offre.entreprise}"
            if nouvelle.offre.entreprise
            else "(entreprise inconnue)"
        )
        self.ecrire(f"Candidature : création {chez}", creer)
        return cree[0]

    def importer_candidatures(self, importees: list[CandidatureImportee]) -> bool:
        """Importe les Candidatures passées en un commit « Import des Candidatures passées (N) » :
        un `suivi.yaml` par Candidature, puis les dossiers sans date renommés. Tout est vérifié
        avant la première écriture ; un échec (écriture, renommage, ajout ou commit) défait les
        renommages déjà faits : un refus comme un échec ne laisse rien. Seuls les `suivi.yaml`
        et les fichiers suivis des dossiers renommés entrent dans le commit. Renvoie Vrai si le
        commit est poussé, Faux s'il attend la synchronisation suivante."""
        renommes: list[tuple[Path, Path]] = []

        def importer(racine: Path) -> list[str]:
            candidatures = racine / CANDIDATURES
            _verifier_import(candidatures, importees)
            for importee in importees:
                suivi = candidatures / importee.dossier / "suivi.yaml"
                suivi.write_text(dump_suivi(importee.suivi), encoding="utf-8")
            chemins: list[str] = []
            for importee in importees:
                nom = importee.renommer_en or importee.dossier
                if importee.renommer_en:
                    ancien, nouveau = f"{CANDIDATURES}/{importee.dossier}", f"{CANDIDATURES}/{nom}"
                    suivis = self._liste("ls-files", "-z", "--", _litteral(ancien))
                    source, cible = candidatures / importee.dossier, candidatures / nom
                    source.rename(cible)
                    renommes.append((source, cible))
                    chemins += [ancien, *(nouveau + c.removeprefix(ancien) for c in suivis)]
                chemins.append(f"{CANDIDATURES}/{nom}/suivi.yaml")
            return [_litteral(chemin) for chemin in chemins]

        def defaire_les_renommages() -> None:
            while renommes:
                source, cible = renommes.pop()
                cible.rename(source)

        ecriture = self.ecrire(
            f"Import des Candidatures passées ({len(importees)})",
            importer,
            annuler=defaire_les_renommages,
        )
        return ecriture.poussee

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
        """Un abandon avant « prête » supprime aussi les brouillons non commités de la
        Candidature et leurs PDF : il ne reste que son suivi (#17)."""
        if (transition.vers == "envoyee") != (transition.envoi is not None):
            raise EcritureRefusee("l'Envoi, et lui seul, porte sa date et sa Source")
        changer = _transition(transition)
        avant: list[EtatCandidature] = []

        def changer_et_noter(suivi: SuiviCandidature) -> dict[str, object]:
            avant.append(suivi.etat)  # lu après le pull qui précède l'écriture
            return changer(suivi)

        with self._verrou:
            self._modifier_suivi(
                dossier, f"Candidature {dossier} : {transition.vers}", changer_et_noter
            )
            if transition.vers == "abandonnee" and avant == ["en_preparation"]:
                self._supprimer_brouillons(dossier)

    def marquer_envoyee(self, dossier: str, envoi: Envoi) -> None:
        """Passe la Candidature « prête » à « envoyée » en un commit : `envoi` (date et Source
        utilisée), la Variante CV (celle commitée à « prête » pour la Candidature, sinon celle
        que le suivi nomme déjà, sinon aucune) et, au journal, le changement d'état puis un
        événement `envoi`. Lève `EcritureRefusee` si la machine à états refuse la transition."""

        transition = _transition(Transition(vers="envoyee", date=envoi.date, envoi=envoi))

        def envoyer(suivi: SuiviCandidature) -> dict[str, object]:
            champs = transition(suivi)
            journal = cast(list[Evenement], champs["evenements"])
            return {
                **champs,
                "variante_cv": self._variante_cv_de(dossier) or suivi.variante_cv,
                "evenements": [*journal, Evenement(date=envoi.date, type="envoi")],
            }

        with self._verrou:
            self._modifier_suivi(dossier, f"Candidature {dossier} : envoyée", envoyer)

    def _variante_cv_de(self, dossier: str) -> str | None:
        """Le nom de fichier de la Variante CV commitée à « prête » pour la Candidature (son
        en-tête la nomme), ou `None`. Seule la première ligne de chaque `cv/cv_*.tex` suivi est
        lue ; s'il y en a plusieurs, la plus récemment commitée l'emporte."""
        candidates = []
        for chemin in self._liste("ls-files", "-z", "--", "cv/cv_*.tex"):
            if chemin in fichiers_brouillons.TEMPLATES_CV:
                continue
            with (self._racine / chemin).open(encoding="utf-8", errors="replace") as source:
                if fichiers_brouillons.candidature_de(source.readline()) == dossier:
                    candidates.append(chemin)
        if len(candidates) > 1:
            # `git log` donne les fichiers de chaque commit, du plus récent au plus ancien.
            recents = self._git("log", "--format=", "--name-only", "--", *candidates).splitlines()
            candidates = [next(c for c in recents if c in candidates)]
        return Path(candidates[0]).name if candidates else None

    def _supprimer_brouillons(self, dossier: str) -> None:
        brouillons = self.brouillons(dossier)
        for brouillon in (brouillons.cv, brouillons.lettre):
            if brouillon is not None:
                (self._racine / brouillon.chemin).unlink()
                if brouillon.pdf is not None:
                    (self._racine / brouillon.pdf).unlink(missing_ok=True)

    def marquer_prete(self, dossier: str, jour: date) -> None:
        """Passe la Candidature à « prête » en un commit « Candidature <Entreprise> » : les PDF
        compilés des brouillons sont copiés dans son dossier sous les noms actuels (`CV <nom>.pdf`,
        `Lettre de motivation <nom>.pdf`), et les brouillons commités deviennent sa Variante CV
        et sa lettre validée. Lève `EcritureRefusee` si un brouillon ou son PDF manque, ou si la
        Candidature n'est pas « en préparation »."""
        with self._verrou:
            entreprise = self._entreprise(dossier)
            nom = self.coordonnees().nom

            def preparer(racine: Path) -> list[str]:
                brouillons = self.brouillons(dossier)
                prete = _transition(Transition(vers="prete", date=jour))
                chemins = [self._changer_suivi(racine, dossier, prete)]
                for document in DOCUMENTS:
                    brouillon = brouillons.du(document)
                    if brouillon is None or brouillon.pdf is None:
                        raise EcritureRefusee(
                            f"PDF absent pour {LIBELLES[document]} : compiler les brouillons"
                            " avant « prête »"
                        )
                    copie = Path(CANDIDATURES) / dossier / nom_de_pdf(document, nom)
                    (racine / copie).write_bytes((racine / brouillon.pdf).read_bytes())
                    source = racine / brouillon.chemin
                    source.write_text(
                        fichiers_brouillons.sans_entete_de_brouillon(brouillon.tex, dossier, jour),
                        encoding="utf-8",
                    )
                    chemins += [copie.as_posix(), brouillon.chemin, brouillon.pdf]
                return chemins

            self.ecrire(f"Candidature {entreprise}", preparer)

    def contexte_redaction(self, dossier: str) -> ContexteRedaction:
        """Ce que la rédaction du Dossier de la Candidature lit du Dépôt, en une lecture."""
        with self._lecture():
            return self._contexte_redaction(dossier, self._entreprise(dossier))

    def contexte_redaction_d_offre(self, entreprise: str) -> ContexteRedaction:
        """Le même contexte, sans Candidature (`candidature` vide)."""
        with self._lecture():
            return self._contexte_redaction("", entreprise)

    def _contexte_redaction(self, candidature: str, entreprise: str) -> ContexteRedaction:
        return ContexteRedaction(
            candidature=candidature,
            entreprise=fichiers_brouillons.nom_entreprise(entreprise),
            claude_md=load_claude_md(self._racine / "CLAUDE.md"),
            fiches_projet=load_fiches_projet(self._racine / "projets"),
            contenus_cv=fichiers_brouillons.contenus_cv(self._racine),
            lettres_validees=self._lettres_validees(),
            template_lettre=fichiers_brouillons.template_lettre(self._racine),
            variantes_cv=self._variantes_cv(),
        )

    def ecrire_variante_cv(
        self, dossier: str, *, langue: Langue, contenu: str, jobtitle: str, cvaccroche: str
    ) -> str:
        """Écrit la Variante CV de la Candidature en brouillon, sans commit ; renvoie son chemin.

        `contenu` est le fichier de contenu de base, qui doit être dans la `langue` de l'Offre
        (`fr_content…`, `eng_content…`). Le brouillon de l'autre langue, s'il existe, est
        retiré : une Candidature n'a qu'une Variante CV.
        """
        with self._verrou:
            self._verifier_en_preparation(dossier)
            emplacements = self._emplacements(dossier)
            contenus = {c.nom for c in fichiers_brouillons.contenus_cv(self._racine)}
            fichiers_brouillons.verifier_contenu(contenus, contenu, langue)
            source = fichiers_brouillons.source_variante_cv(dossier, contenu, jobtitle, cvaccroche)
            for autre in fichiers_brouillons.INFIXE_DE_LANGUE.keys() - {langue}:
                existant, _ = emplacements.variante_cv(autre)
                if existant:
                    (self._racine / existant).unlink()
            return emplacements.ecrire(emplacements.variante_cv(langue)[1], source)

    def ecrire_lettre(self, dossier: str, *, macros: Mapping[str, str]) -> str:
        """Écrit la lettre de la Candidature en brouillon, sans commit ; renvoie son chemin.

        Les `macros` (liste blanche de la lettre) sont définies par `\\def`, puis le template
        de lettre du Dépôt est chargé ; les templates ne sont jamais modifiés.
        """
        with self._verrou:
            self._verifier_en_preparation(dossier)
            emplacements = self._emplacements(dossier)
            template = fichiers_brouillons.template_lettre(self._racine)
            source = fichiers_brouillons.source_lettre(dossier, macros, template.nom)
            return emplacements.ecrire(emplacements.lettre()[1], source)

    def brouillons(self, dossier: str) -> Brouillons:
        """Les brouillons de la Candidature, chacun absent tant qu'il n'est pas écrit."""
        with self._verrou:
            emplacements = self._emplacements(dossier)
            cv = next(
                (
                    existant
                    for langue in fichiers_brouillons.INFIXE_DE_LANGUE
                    if (existant := emplacements.variante_cv(langue)[0])
                ),
                None,
            )
            lettre, _ = emplacements.lettre()
            return Brouillons(
                cv=emplacements.lire(cv) if cv else None,
                lettre=emplacements.lire(lettre) if lettre else None,
            )

    def appliquer_modification_de_contenu(
        self, dossier: str, *, fichier: str, avant: str, apres: str
    ) -> str | None:
        """Remplace `avant` par `apres` dans le fichier de contenu du CV (`cv/fr_content.tex`…),
        en un commit : la modification que l'agent a proposée pour la Candidature et que
        l'utilisateur accepte. Rend le commit, `None` si elle était déjà appliquée. Lève
        `EcritureRefusee` hors d'un fichier de contenu suivi, ou si `avant` n'y figure pas mot pour
        mot."""

        def changer(_racine: Path, texte: str) -> str | None:
            if avant and avant in texte:
                return texte.replace(avant, apres, 1)
            if apres and apres in texte:
                return None  # déjà appliquée : une acceptation reprise après une panne
            raise EcritureRefusee(f"le passage à remplacer ne figure plus dans {fichier}")

        return self._changer_le_contenu(dossier, fichier, "proposition acceptée", changer)

    def inverser_modification_de_contenu(self, dossier: str, *, fichier: str, commit: str) -> str:
        """Défait, en un nouveau commit, ce que `commit` a changé dans le fichier de contenu du
        CV : l'annulation d'une modification acceptée, ou le rétablissement d'une annulation. Une
        fusion à trois voies (base : le fichier après `commit`, version actuelle, version d'avant
        `commit`) ne défait que ce commit, là où il a changé le fichier, même si d'autres
        modifications ont touché des lignes voisines depuis ; jamais de `git revert` du commit
        entier, ni de réécriture d'historique. Le message du commit porte `Inverse: <commit>` :
        une reprise après une panne retrouve ce commit au lieu d'en écrire un second, sans rien
        déduire de l'état du fichier. Rend le commit d'inversion. Lève `EcritureRefusee` hors d'un
        fichier de contenu suivi ou de « en préparation », si `commit` est inconnu, ou si le
        fichier a changé depuis à cet endroit (conflit de fusion, ou modification déjà défaite
        par un autre changement)."""
        if not _SHA.fullmatch(commit):
            raise EcritureRefusee(f"{commit!r} n'est pas un identifiant de commit")

        def changer(racine: Path, texte: str) -> str | None:
            deja = self._git(
                "log", "--format=%H", "-1", f"--grep=^Inverse: {commit}$", "--", fichier
            ).strip()
            if deja:
                raise _DejaInverse(deja)
            try:
                apres = self._octets("show", f"{commit}:{fichier}")
                avant = self._octets("show", f"{commit}^:{fichier}")
            except CommandeGitEchouee as erreur:
                raise EcritureRefusee(
                    f"le commit {commit} est introuvable dans le Dépôt, ou sans parent"
                ) from erreur
            if apres == avant:
                raise EcritureRefusee(f"le commit {commit} ne change pas {fichier}")
            actuel = texte.encode()
            with tempfile.TemporaryDirectory() as dossier_temporaire:
                fichiers = {"ours": actuel, "base": apres, "theirs": avant}
                for nom, contenu in fichiers.items():
                    (Path(dossier_temporaire) / nom).write_bytes(contenu)
                fusion = subprocess.run(  # noqa: S603
                    ["git", "merge-file", "-p", "ours", "base", "theirs"],  # noqa: S607
                    cwd=dossier_temporaire,
                    capture_output=True,
                    check=False,
                    timeout=self._timeout,
                )
            if fusion.returncode != 0:
                raise EcritureRefusee(
                    f"le fichier {fichier} a changé depuis, à l'endroit de la modification : une "
                    "modification plus récente touche le même passage ou une ligne adjacente, "
                    "annulez-la d'abord ; l'annulation est refusée"
                )
            if fusion.stdout == actuel:
                raise EcritureRefusee(
                    f"le fichier {fichier} a changé depuis : il ne contient plus la modification "
                    "(un autre changement l'a déjà défaite), l'annulation est refusée"
                )
            return fusion.stdout.decode()

        try:
            inversion = self._changer_le_contenu(
                dossier, fichier, "proposition annulée", changer, f"Inverse: {commit}"
            )
        except _DejaInverse as deja:
            return deja.commit
        assert inversion is not None
        return inversion

    def _octets(self, *arguments: str) -> bytes:
        """La sortie d'une commande git, en octets (fins de ligne intactes)."""
        resultat = subprocess.run(  # noqa: S603
            ["git", "-c", "core.quotePath=false", *arguments],  # noqa: S607
            cwd=self._racine,
            capture_output=True,
            check=False,
            timeout=self._timeout,
            env={**os.environ, **IDENTITE_GIT, **self._env},
        )
        if resultat.returncode != 0:
            raise CommandeGitEchouee(
                f"git {' '.join(arguments)} : {resultat.stderr.decode(errors='replace').strip()}"
            )
        return resultat.stdout

    def _changer_le_contenu(
        self,
        dossier: str,
        fichier: str,
        libelle: str,
        changer: Callable[[Path, str], str | None],
        trailer: str | None = None,
    ) -> str | None:
        """Change le fichier de contenu du CV en un commit « Candidature X : <libelle> sur
        <fichier> » (suivi de `trailer`, s'il y en a un) : `changer(racine, texte)` rend le
        nouveau texte, ou `None` si rien n'est à changer. Les fins de ligne du fichier sont
        gardées. Rend le commit, `None` s'il n'y en a pas."""
        entreprise = self._entreprise(dossier)
        ecrit = []

        def modifier(racine: Path) -> list[str]:
            nouveau = changer(racine, self._texte_de_contenu(racine, dossier, fichier))
            if nouveau is None:
                return []
            (racine / fichier).write_bytes(nouveau.encode())
            ecrit.append(fichier)
            return ecrit

        message = f"Candidature {entreprise} : {libelle} sur {fichier}"
        ecriture = self.ecrire(f"{message}\n\n{trailer}" if trailer else message, modifier)
        return ecriture.commit if ecrit else None

    def _texte_de_contenu(self, racine: Path, dossier: str, fichier: str) -> str:
        """Le texte du fichier de contenu du CV, sous le verrou d'écriture : lève
        `EcritureRefusee` hors d'un fichier de contenu suivi ou de « en préparation »."""
        chemin = Path(fichier)
        if (
            chemin.parent.as_posix() != REPERTOIRES["cv"]
            or chemin.suffix != ".tex"
            or fichiers_brouillons.langue_du_contenu(chemin.stem) is None
        ):
            raise EcritureRefusee(f"{fichier} n'est pas un fichier de contenu du CV")
        self._verifier_en_preparation(dossier)
        if not self._est_suivi(fichier):
            raise EcritureRefusee(f"fichier de contenu absent du Dépôt : {fichier}")
        return (racine / fichier).read_bytes().decode()

    def ecrire_reponse(self, dossier: str, reponse: ReponseEnregistree) -> None:
        """Remplace ou ajoute la Réponse dans `reponses.md` de la Candidature, en un commit.
        Lève `EcritureRefusee` une fois l'Issue atteinte."""

        def ecrire(racine: Path) -> list[str]:
            suivi = self.suivi(dossier)
            if suivi.issue is not None:
                raise EcritureRefusee(message_formulaire_clos(dossier, suivi.etat))
            chemin = racine / CANDIDATURES / dossier / "reponses.md"
            with self._lecture():
                reponses = load_reponses(chemin) if chemin.is_file() else []
            if any(r.question == reponse.question for r in reponses):
                reponses = [reponse if r.question == reponse.question else r for r in reponses]
            else:
                reponses.append(reponse)
            chemin.write_text(dump_reponses(reponses), encoding="utf-8")
            return [chemin.relative_to(racine).as_posix()]

        self._chemin_suivi(dossier)
        self.ecrire(f"Candidature {dossier} : réponse", ecrire)

    def lettre_de_candidature(self, dossier: str) -> LettreDeCandidature | None:
        with self._lecture():
            self._chemin_suivi(dossier)
            lettre = self.brouillons(dossier).lettre
            tex = lettre.tex if lettre is not None else None
            if tex is None:
                tex = next(
                    (lv.tex for lv in self._lettres_validees() if lv.candidature == dossier), None
                )
            if tex is None:
                return None
            charge = _TEMPLATE_CHARGE.search(retirer_commentaires_latex(tex))
            template = (
                self._racine / fichiers_brouillons.REPERTOIRES["lettre"] / f"{charge[1]}.tex"
                if charge
                else None
            )
            return LettreDeCandidature(
                tex=tex,
                template_tex=(
                    template.read_text(encoding="utf-8")
                    if template is not None and template.is_file()
                    else ""
                ),
            )

    def reponses_validees(self) -> list[ReponseValidee]:
        """Les Réponses validées de toutes les Candidatures ; un `reponses.md` illisible est
        ignoré (et journalisé) : il ne prive pas les autres de leurs exemples."""
        validees = []
        with self._lecture():
            for chemin in sorted((self._racine / CANDIDATURES).glob("*/reponses.md")):
                try:
                    reponses = load_reponses(chemin)
                except DepotFileError:
                    logger.exception("Réponses illisibles, ignorées : %s", chemin)
                    continue
                validees += [
                    ReponseValidee(dossier=chemin.parent.name, **dict(r)) for r in reponses
                ]
        return validees

    def _verifier_en_preparation(self, dossier: str) -> None:
        """Sous le verrou : lève `EcritureRefusee` si la Candidature n'est plus « en
        préparation » (abandonnée ou prête pendant une génération, par exemple)."""
        with self._verrou:
            etat = self.suivi(dossier).etat
        if etat != "en_preparation":
            raise EcritureRefusee(f"la Candidature {dossier} n'est plus en préparation ({etat})")

    def pdf_brouillon(self, dossier: str, document: DocumentCompile) -> bytes | None:
        """Le PDF compilé du brouillon de la Variante CV (`cv`) ou de la lettre, ou `None` tant
        que le brouillon n'est pas écrit ou compilé."""
        with self._verrou:
            brouillon = self.brouillons(dossier).du(document)
            if brouillon is None or brouillon.pdf is None:
                return None
            return (self._racine / brouillon.pdf).read_bytes()

    def pdfs_du_dossier(self, dossier: str) -> list[PdfAJoindre]:
        """Les PDF du dossier reconnus à leur titre (`CV *.pdf`, `Lettre de motivation *.pdf`),
        pas au nom actuel de `profil.tex` ; s'il y en a plusieurs d'un même document, le premier
        par ordre alphabétique."""
        with self._lecture():
            dossier_ = self._chemin_suivi(dossier).parent
            trouves: dict[DocumentCompile, str] = {}
            for pdf in sorted(dossier_.glob("*.pdf")):
                document = document_du_pdf(pdf.name)
                if document is not None and pdf.is_file():
                    trouves.setdefault(document, pdf.name)
        return [PdfAJoindre(document=d, nom=trouves[d]) for d in DOCUMENTS if d in trouves]

    def pdf_du_dossier(self, dossier: str, document: DocumentCompile) -> bytes | None:
        """Le contenu du PDF que `pdfs_du_dossier` nomme pour ce document."""
        with self._lecture():
            nom = next(
                (p.nom for p in self.pdfs_du_dossier(dossier) if p.document == document), None
            )
            if nom is None:
                return None
            return (self._chemin_suivi(dossier).parent / nom).read_bytes()

    def compiler(self, lettre_tex: str, cv_tex: str) -> list[ResultatCompilation]:
        """Compile la lettre et la Variante CV, sous le verrou unique, dans une copie temporaire
        du clone : le Dépôt n'est pas modifié. Un échec est un résultat, jamais une exception."""
        return self._compiler({"lettre": lettre_tex, "cv": cv_tex})

    def compiler_brouillons(self, dossier: str) -> list[ResultatCompilation]:
        """Compile les brouillons de la Candidature comme `compiler`, et laisse chaque PDF à
        côté de son brouillon, sans commit. Un brouillon absent est un résultat en échec."""
        with self._verrou:
            emplacements = self._emplacements(dossier)
            brouillons = self.brouillons(dossier)
            sources: dict[DocumentCompile, str] = {}
            pdfs: dict[DocumentCompile, Path] = {}
            for document, brouillon in (("lettre", brouillons.lettre), ("cv", brouillons.cv)):
                if brouillon is not None:
                    sources[document] = brouillon.tex
                    pdfs[document] = emplacements.pdf(brouillon.chemin)
                    pdfs[document].unlink(missing_ok=True)  # pas de PDF périmé après un échec
            compiles = {r.document: r for r in self._compiler(sources, pdfs)}
            return [
                compiles.get(document)
                or ResultatCompilation(
                    document=document, reussie=False, erreur="brouillon pas encore écrit"
                )
                for document in ("lettre", "cv")
            ]

    def _compiler(
        self,
        sources: dict[DocumentCompile, str],
        pdfs: dict[DocumentCompile, Path] | None = None,
    ) -> list[ResultatCompilation]:
        with self._verrou:
            return compiler_documents(self._racine, sources, self._compilation, pdfs)

    def _variantes_cv(self) -> list[VarianteCvCommitee]:
        variantes = []
        for chemin in sorted(self._liste("ls-files", "-z", "--", "cv/cv_*.tex")):
            if chemin in fichiers_brouillons.TEMPLATES_CV:
                continue
            tex = (self._racine / chemin).read_text(encoding="utf-8")
            variantes.append(
                VarianteCvCommitee(
                    chemin=chemin, tex=tex, candidature=fichiers_brouillons.candidature_de(tex)
                )
            )
        return variantes

    def _lettres_validees(self) -> list[LettreValidee]:
        """Les lettres commitées, la plus récente en tête, sans les lettres d'exemple."""
        lettres = []
        for chemin in self._liste("ls-files", "-z", "--", "lettre_motivation/lettre_*.tex"):
            if Path(chemin).name in fichiers_brouillons.LETTRES_D_EXEMPLE:
                continue
            horodatage = self._git("log", "-1", "--format=%cI", "--", chemin).strip()
            lettres.append(
                fichiers_brouillons.lettre_validee(
                    self._racine, chemin, datetime.fromisoformat(horodatage)
                )
            )
        return sorted(lettres, key=lambda lettre: (lettre.date, lettre.chemin), reverse=True)

    def _emplacements(self, dossier: str) -> fichiers_brouillons.EmplacementsDeBrouillons:
        return fichiers_brouillons.EmplacementsDeBrouillons(
            racine=self._racine,
            dossier=dossier,
            entreprise=self._entreprise(dossier),
            est_suivi=self._est_suivi,
        )

    def _entreprise(self, dossier: str) -> str:
        return self.suivi(dossier).offre.entreprise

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

        self.ecrire(message, lambda racine: [self._changer_suivi(racine, dossier, changer)])

    def _changer_suivi(
        self,
        racine: Path,
        dossier: str,
        changer: Callable[[SuiviCandidature], dict[str, object]],
    ) -> str:
        """Réécrit le `suivi.yaml` du dossier sous `racine` ; renvoie son chemin relatif."""
        chemin = self._chemin_suivi(dossier, racine)
        texte = chemin.read_text(encoding="utf-8")
        with self._lecture():
            ancien = load_suivi(chemin)
        nouveau = SuiviCandidature.model_validate({**dict(ancien), **changer(ancien)})
        chemin.write_text(reecrire_suivi(texte, ancien, nouveau), encoding="utf-8")
        return chemin.relative_to(racine).as_posix()

    def _chemin_suivi(self, dossier: str, racine: Path | None = None) -> Path:
        """Le `suivi.yaml` du dossier, qui doit être un seul composant de chemin existant."""
        racine = racine or self._racine
        chemin = racine / CANDIDATURES / verifier_nom_de_dossier(dossier) / "suivi.yaml"
        if not chemin.is_file():
            raise CandidatureInconnue(dossier)
        return chemin

    def _garantir_candidatures(self) -> None:
        """`Candidatures/` existe toujours dans le clone, même sans une Candidature.

        Le navigateur supervisé en monte ce sous-dossier (`volume.subpath`, #64, exception à
        l'ADR 0001) : absent, son container ne démarre pas. Git ne garde pas un dossier vide, et
        un pull ou un reset qui retire la dernière Candidature le supprime : on le recrée à
        l'ouverture et après chaque opération qui touche l'arbre de travail."""
        (self._racine / "Candidatures").mkdir(exist_ok=True)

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
        self._etat = EtatDepot(
            branche_conflit=self._branche_de_conflit_distante(),
            commits_en_attente=self._en_attente(),
        )

    def _branche_de_conflit_distante(self) -> str | None:
        """La première branche `assistant/conflit-*` du distant que l'utilisateur n'a pas
        fusionnée."""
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


def _transition(transition: Transition) -> Callable[[SuiviCandidature], dict[str, object]]:
    """Les champs du `suivi.yaml` que la transition change, après la machine à états."""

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

    return changer


def _litteral(chemin: str) -> str:
    """Un chemin donné à git tel quel : un nom de dossier avec `*`, `?` ou `[` n'y est pas un
    motif qui désignerait d'autres dossiers."""
    return f":(literal){chemin}"


def _importee(chemin: Path) -> bool:
    """Le `suivi.yaml` porte le drapeau `importee` ; faux s'il manque ou s'il est illisible (un
    suivi illisible n'est jamais rapproché d'une ligne de l'inventaire, ni réécrit)."""
    if not chemin.is_file():
        return False
    try:
        return "importee" in load_suivi(chemin).drapeaux
    except DepotFileError:
        return False


def _verifier_import(candidatures: Path, importees: list[CandidatureImportee]) -> None:
    """Lève `CandidatureInconnue` ou `EcritureRefusee` avant toute écriture de l'import."""
    vises: set[str] = set()
    for importee in importees:
        source = candidatures / verifier_nom_de_dossier(importee.dossier)
        if not source.is_dir():
            raise CandidatureInconnue(importee.dossier)
        if (source / "suivi.yaml").exists():
            raise EcritureRefusee(f"{importee.dossier} a déjà un suivi.yaml : déjà importée")
        nom = verifier_nom_de_dossier(importee.renommer_en or importee.dossier)
        if importee.renommer_en and (candidatures / nom).exists():
            raise EcritureRefusee(f"renommage de {importee.dossier} impossible : {nom} existe")
        if {importee.dossier, nom} & vises:
            raise EcritureRefusee(f"{importee.dossier} est importée deux fois")
        vises |= {importee.dossier, nom}


def _nom_de_dossier(entreprise: str, jour: date) -> str:
    """`<Entreprise>_<AAAA-MM-JJ>` : l'entreprise en ASCII, mots reliés par des tirets."""
    ascii_ = unicodedata.normalize("NFKD", entreprise).encode("ascii", "ignore").decode()
    nom = _HORS_NOM_DE_DOSSIER.sub("-", ascii_).strip("-") or "Entreprise-inconnue"
    return f"{nom}_{jour.isoformat()}"


def _dossier_libre(candidatures: Path, nom: str) -> str:
    """`nom`, ou `nom_2`, `nom_3`… s'il existe déjà (même entreprise, même jour)."""
    dossier, rang = nom, 1
    while (candidatures / dossier).exists():
        rang += 1
        dossier = f"{nom}_{rang}"
    return dossier
