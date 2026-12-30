import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from assistant_emploi.depot.compilation import DocumentCompile, ResultatCompilation
from assistant_emploi.depot.fichiers import (
    Attentes,
    Brouillons,
    ChoixDeComparaison,
    ChoixLus,
    ContexteRedaction,
    Coordonnees,
    EntrepriseCible,
    Envoi,
    EtatCandidature,
    Evenement,
    FicheProjet,
    GoldenSet,
    JeuRedaction,
    LettreDeCandidature,
    OffreLabellisee,
    OffreSuivie,
    Piege,
    ReponseEnregistree,
    ReponseValidee,
    SuiviCandidature,
)
from assistant_emploi.texte import Langue

CANDIDATURES = "Candidatures"
"""Le dossier du Dépôt emploi qui contient un dossier par Candidature."""

INVENTAIRE = "INVENTAIRE.md"
"""L'inventaire des Candidatures passées, à la racine de `Candidatures/` (#5)."""


class CommitInconnu(Exception):
    """Le commit n'est pas dans l'historique du Dépôt (réécrit) : tout est à reconstruire."""


class CandidatureInconnue(LookupError):
    """Aucun dossier de Candidature de ce nom dans le Dépôt emploi."""


class EcrituresBloquees(RuntimeError):
    """Un conflit au rebase attend l'utilisateur : aucune écriture n'est faite tant qu'il dure."""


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

    langue: Langue
    contenu: str
    jobtitle: str
    cvaccroche: str


class InversionDeModification(BaseModel):
    """Le diff d'un commit d'une modification d'un fichier de contenu du CV, à appliquer à
    l'envers."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fichier: str
    commit: str = Field(pattern=r"^[0-9a-f]{7,64}$")


class ModificationAcceptee(BaseModel):
    """Une modification d'un fichier de contenu du CV à écrire : `avant` devient `apres`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fichier: str
    avant: str
    apres: str


class InterditStylistique(BaseModel):
    """Un interdit à ajouter aux interdits stylistiques du `CLAUDE.md`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    interdit: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class FaitNouveau(BaseModel):
    """Un fait à ajouter à une Fiche projet : un Fait nouveau confirmé en Relecture (#115)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fiche_id: str
    fait: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class PiegesMarques(BaseModel):
    """Les pièges d'une Offre labellisée (#108), à écrire dans son fichier du golden set."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    pieges: list[Piege]


class Prete(BaseModel):
    """Le jour du passage à « prête »."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    jour: dt.date


class SourcesACompiler(BaseModel):
    """La lettre et la Variante CV à compiler, telles que l'agent les a écrites."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    lettre_tex: str
    cv_tex: str


class PdfAJoindre(BaseModel):
    """Un PDF copié dans le dossier de la Candidature à « prête », à joindre à l'Envoi."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    document: DocumentCompile
    nom: str
    """Son nom de fichier dans le dossier, qu'il garde en pièce jointe (`CV <nom>.pdf`)."""


class DossierExistant(BaseModel):
    """Un dossier de `Candidatures/`, tel que l'import des Candidatures passées le voit."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    nom: str
    premier_commit: dt.date | None = None
    """Le jour du premier commit qui l'a ajouté (date d'auteur), `None` s'il n'est pas commité."""
    suivi: bool = False
    """Vrai s'il a déjà un `suivi.yaml` (déjà importé, ou créé par l'assistant)."""
    importee: bool = False
    """Vrai si ce `suivi.yaml` porte le drapeau `importee` : une Candidature passée déjà
    importée, et non une Candidature créée par l'assistant."""


class CandidaturesPassees(BaseModel):
    """Ce que l'import des Candidatures passées lit du Dépôt : `Candidatures/INVENTAIRE.md` et
    les dossiers de `Candidatures/` (les fichiers à sa racine sont ignorés)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    inventaire: str | None
    """Le texte de `INVENTAIRE.md`, `None` s'il n'existe pas."""
    dossiers: list[DossierExistant]


class CandidatureImportee(BaseModel):
    """Une Candidature passée à importer : son dossier actuel, le nom à lui donner s'il n'a pas
    de suffixe de date, et le `suivi.yaml` à y écrire."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dossier: str
    renommer_en: str | None = None
    suivi: SuiviCandidature


@dataclass(frozen=True)
class EtatDepot:
    branche_conflit: str | None
    """La branche `assistant/conflit-<sha>` qui garde les commits en conflit, ou None."""

    commits_en_attente: int
    """Les commits locaux pas encore poussés (repris à la synchronisation suivante)."""

    @property
    def bloque(self) -> bool:
        return self.branche_conflit is not None


class Depot(Protocol):
    """Port `Depot` : lecture du Dépôt emploi, dont le service Dépôt est le seul détenteur.

    Adaptateurs : `ClientDepot` (client HTTP de l'API interne, réel), `ServiceDepot` (le cœur
    lui-même, côté service), `depot_factice` (le persona monté dans un dépôt git temporaire).
    Les écritures arrivent avec chaque fonctionnalité, en méthodes typées.
    """

    def etat(self) -> EtatDepot:
        """L'état de la synchronisation avec le distant : conflit, commits en attente."""
        ...

    def attentes(self) -> Attentes: ...

    def entreprises_cibles(self) -> list[EntrepriseCible]: ...

    def ajouter_entreprise_cible(self, entreprise: EntrepriseCible) -> bool:
        """Ajoute l'Entreprise cible à `entreprises_cibles.yaml` en un commit ; Faux (sans
        commit) si une entrée a déjà le même ATS et le même slug."""
        ...

    def retirer_entreprise_cible(self, ats: str, slug: str) -> bool:
        """Retire l'Entreprise cible de cet ATS et de ce slug de `entreprises_cibles.yaml` en un
        commit ; Faux (sans commit) si elle n'y est pas. Seul un geste de l'utilisateur
        l'appelle."""
        ...

    def coordonnees(self) -> Coordonnees: ...

    def profil(self, langue: Langue = "fr") -> str:
        """Le Profil : le contenu du CV dans la langue demandée."""
        ...

    def ajouter_interdit_stylistique(self, interdit: str) -> bool:
        """Ajoute l'interdit en dernière puce des interdits stylistiques du `CLAUDE.md`, en un
        commit : la proposition d'un Tour de relecture que l'utilisateur accepte (#61). Faux (sans
        commit) s'il y figure déjà."""
        ...

    def fiches_projet(self) -> list[FicheProjet]: ...

    def ajouter_fait_nouveau(self, fiche_id: str, fait: str) -> bool:
        """Ajoute le fait en dernière puce de la section « Faits ajoutés en Relecture » de la
        Fiche projet, en un commit : un Fait nouveau que l'utilisateur confirme (#115). Faux (sans
        commit) s'il y figure déjà. Lève `EcritureRefusee` si le fait est vide ou si la Fiche
        n'existe pas."""
        ...

    def contexte_redaction(self, dossier: str) -> ContexteRedaction:
        """Ce que la rédaction du Dossier de la Candidature lit du Dépôt, en une lecture :
        `CLAUDE.md`, Fiches projet, fichiers de contenu du CV, lettres validées (sans les
        lettres d'exemple du template), template de lettre. Lève `CandidatureInconnue`."""
        ...

    def contexte_redaction_d_offre(self, entreprise: str) -> ContexteRedaction:
        """Le même contexte pour une Offre de cette entreprise qui n'a pas de Candidature : les
        rédactions des Comparaisons à l'aveugle (#71)."""
        ...

    def compiler(self, lettre_tex: str, cv_tex: str) -> list[ResultatCompilation]:
        """Compile la lettre et la Variante CV avec les templates du Dépôt (ADR 0001).

        Un échec (TeX absent, répertoire manquant, délai, `\\input` final refusé) est un résultat
        en échec, jamais une exception.
        """
        ...

    def golden_set(self) -> GoldenSet:
        """Les Offres labellisées de `evaluation/golden_set/` (vide si le dossier n'existe pas),
        et l'identifiant des fichiers illisibles, ignorés."""
        ...

    def jeu_redaction(self) -> JeuRedaction:
        """Le jeu de l'évaluation de la rédaction (#70) : Lettres piégées de
        `evaluation/redaction/pieges/` (aucune si le dossier n'existe pas, les illisibles
        ignorées), lettres validées, Fiches projet (et celles de
        `evaluation/redaction/fiches_supplementaires/`) et `CLAUDE.md`."""
        ...

    def choix_de_comparaison(self) -> ChoixLus:
        """Les choix des Comparaisons à l'aveugle, dans `evaluation/redaction/preferences/`
        (aucun si le dossier n'existe pas), et l'identifiant des fichiers illisibles, ignorés."""
        ...

    def ecrire_choix_de_comparaison(self, choix: ChoixDeComparaison) -> None:
        """Écrit le choix d'une Comparaison à l'aveugle, en un commit ; réécrit, le dernier
        l'emporte. Lève `EcritureRefusee` si son identifiant n'est pas un nom de fichier."""
        ...

    def ecrire_offre_labellisee(self, offre: OffreLabellisee) -> None:
        """Écrit l'Offre labellisée dans `evaluation/golden_set/`, en un commit ; le dernier
        Label l'emporte. Lève `EcritureRefusee` si son identifiant n'est pas un nom de fichier."""
        ...

    def marquer_pieges(self, id_golden: str, pieges: list[Piege]) -> None:
        """Remplace les pièges de l'Offre labellisée `id_golden`, en un commit, sans toucher à
        son Label ni à son texte. Lève `EcritureRefusee` si le golden set n'a pas cette Offre."""
        ...

    def annonces(self) -> dict[str, str]:
        """Le texte de l'`annonce.md` de chaque Candidature qui en a une, par nom de dossier."""
        ...

    def suivis(self) -> dict[str, SuiviCandidature]:
        """Le `suivi.yaml` de chaque Candidature, par nom de dossier."""
        ...

    def suivi(self, dossier: str) -> SuiviCandidature:
        """Le `suivi.yaml` d'une Candidature ; lève `CandidatureInconnue` sans ce dossier."""
        ...

    def candidatures_passees(self) -> CandidaturesPassees:
        """`Candidatures/INVENTAIRE.md` et les dossiers de `Candidatures/`, chacun avec le jour
        de son premier commit et son `suivi.yaml` éventuel, par ordre de nom. Synchronise
        d'abord le clone (tire le distant et pousse les commits en attente)."""
        ...

    def creer_candidature(self, nouvelle: NouvelleCandidature) -> str:
        """Crée la Candidature « en préparation » en un commit ; renvoie son nom de dossier."""
        ...

    def importer_candidatures(self, importees: list[CandidatureImportee]) -> bool:
        """Importe les Candidatures passées en un seul commit : un `suivi.yaml` par Candidature,
        et chaque dossier sans date renommé ; renvoie Vrai si le commit est poussé, Faux s'il
        attend la synchronisation suivante. Lève `CandidatureInconnue` pour un dossier absent,
        et `EcritureRefusee` (sans rien écrire) si un dossier a déjà un `suivi.yaml`, si un nom
        visé existe déjà ou si deux imports visent le même dossier."""
        ...

    def ajouter_evenement(self, dossier: str, evenement: Evenement) -> None:
        """Ajoute un événement daté au journal de la Candidature, en un commit."""
        ...

    def appliquer_transition(self, dossier: str, transition: Transition) -> None:
        """Change l'état de la Candidature et le note au journal, en un commit.

        Lève `EcritureRefusee` si la machine à états refuse la transition.
        """
        ...

    def marquer_prete(self, dossier: str, jour: dt.date) -> None:
        """Passe la Candidature à « prête » en un commit « Candidature <Entreprise> » : les PDF
        des brouillons copiés dans son dossier sous les noms actuels, et les brouillons
        commités. Lève `EcritureRefusee` si un brouillon ou son PDF manque, ou hors de « en
        préparation »."""
        ...

    def marquer_envoyee(self, dossier: str, envoi: Envoi) -> None:
        """« Je l'ai envoyé » : passe la Candidature « prête » à « envoyée » en un commit, avec
        la date et la Source de l'Envoi, la Variante CV envoyée et un événement `envoi`. Lève
        `EcritureRefusee` hors de « prête »."""
        ...

    def ecrire_variante_cv(
        self, dossier: str, *, langue: Langue, contenu: str, jobtitle: str, cvaccroche: str
    ) -> str:
        """Écrit la Variante CV de la Candidature en brouillon, sans commit ; renvoie son chemin.

        Lève `CandidatureInconnue`, ou `EcritureRefusee` : Candidature plus en préparation,
        contenu absent ou pas dans la `langue` de l'Offre, valeur qui lit ou écrit un fichier,
        accolades non équilibrées.
        """
        ...

    def ecrire_lettre(self, dossier: str, *, macros: Mapping[str, str]) -> str:
        """Écrit la lettre de la Candidature en brouillon (ses macros, puis le template du
        Dépôt), sans commit ; renvoie son chemin. Lève `EcritureRefusee` hors de « en
        préparation », pour une macro hors de la liste blanche ou une valeur qui lit ou écrit
        un fichier."""
        ...

    def brouillons(self, dossier: str) -> Brouillons:
        """Les brouillons de la Candidature (Variante CV, lettre), non commités."""
        ...

    def appliquer_modification_de_contenu(
        self, dossier: str, *, fichier: str, avant: str, apres: str
    ) -> str | None:
        """Remplace `avant` par `apres` dans un fichier de contenu du CV, en un commit : la
        proposition de l'agent pour la Candidature, acceptée par l'utilisateur. Rend le commit.
        Idempotente : déjà appliquée (`apres` présent, `avant` absent), elle ne change rien et rend
        `None`. Lève `EcritureRefusee` hors d'un fichier de contenu ou de « en préparation », ou si
        ni `avant` ni `apres` n'y figurent mot pour mot."""
        ...

    def inverser_modification_de_contenu(self, dossier: str, *, fichier: str, commit: str) -> str:
        """Défait ce que `commit` a changé dans un fichier de contenu du CV, en un nouveau commit
        (fusion à trois voies : jamais de `git revert` du commit entier ni de réécriture
        d'historique) : annuler une modification acceptée, ou rétablir une annulation. Rend le
        commit d'inversion, dont le message dit `Inverse: <commit>` : une reprise après une panne
        le retrouve et ne réécrit rien. Lève `EcritureRefusee` hors d'un fichier de contenu ou de
        « en préparation », si `commit` est inconnu, ou si le fichier a changé depuis à l'endroit
        de la modification (conflit, ou modification déjà défaite par un autre changement)."""
        ...

    def pdf_brouillon(self, dossier: str, document: DocumentCompile) -> bytes | None:
        """Le PDF compilé du brouillon de la Variante CV (`cv`) ou de la lettre, ou `None` tant
        que ce brouillon n'est pas écrit ou compilé."""
        ...

    def pdfs_du_dossier(self, dossier: str) -> list[PdfAJoindre]:
        """Les PDF copiés dans le dossier de la Candidature à « prête » (CV puis lettre), noms
        seulement ; vide avant « prête ». Lève `CandidatureInconnue`."""
        ...

    def pdf_du_dossier(self, dossier: str, document: DocumentCompile) -> bytes | None:
        """Le contenu du PDF de la Variante CV (`cv`) ou de la lettre copié dans le dossier de
        la Candidature à « prête », ou `None` s'il n'y est pas. Lève `CandidatureInconnue`."""
        ...

    def compiler_brouillons(self, dossier: str) -> list[ResultatCompilation]:
        """Compile les brouillons de la Candidature et laisse chaque PDF à côté de son
        brouillon, sans commit ; un échec est un résultat, jamais une exception."""
        ...

    def ecrire_reponse(self, dossier: str, reponse: ReponseEnregistree) -> None:
        """Enregistre une Réponse validée dans `reponses.md` de la Candidature, en un commit ;
        une Réponse à la même question remplace la précédente. Lève `EcritureRefusee` une fois
        l'Issue atteinte : la liste des Questions reste ouverte jusque-là."""
        ...

    def lettre_de_candidature(self, dossier: str) -> LettreDeCandidature | None:
        """La lettre de la Candidature et le template qu'elle charge : son brouillon, sinon la
        lettre commitée à « prête » qui en porte l'en-tête ; `None` tant qu'elle n'est pas
        écrite. Lève `CandidatureInconnue`."""
        ...

    def reponses_validees(self) -> list[ReponseValidee]:
        """Les Réponses validées de toutes les Candidatures, dossier par dossier."""
        ...

    def modifications_depuis(self, commit: str | None) -> Modifications:
        """Les fichiers modifiés entre `commit` et la tête ; tous les fichiers suivis si None.

        Lève `CommitInconnu` si `commit` n'est pas dans l'historique.
        """
        ...
