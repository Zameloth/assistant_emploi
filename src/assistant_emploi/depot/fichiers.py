"""Schémas et loaders des fichiers du Dépôt emploi.

Chaque loader lit un fichier, le valide et renvoie un modèle Pydantic immuable.
"""

import datetime as dt
import io
import logging
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any, Literal, cast, get_args

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from ruamel.yaml import YAML
from ruamel.yaml.representer import RoundTripRepresenter
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from assistant_emploi.collecte.vocabulaire import Teletravail
from assistant_emploi.suivi.etats import (
    ISSUES,
    EtatAvantEnvoi,
    EtatCandidature,
    Issue,
    IssueAvantEnvoi,
    valeurs,
)
from assistant_emploi.texte import Langue

logger = logging.getLogger(__name__)


class DepotFileError(Exception):
    """Un fichier du Dépôt emploi est illisible ou ne respecte pas son schéma."""

    def __init__(self, chemin: Path, detail: str) -> None:
        super().__init__(f"{chemin} : {detail}")
        self.chemin = chemin


class _Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --- attentes.yaml -----------------------------------------------------------


class CritereContrat(_Schema):
    exclus: list[str]


class CritereLieu(_Schema):
    region: str
    full_remote_admis: bool


class CritereExperience(_Schema):
    minimum_eliminatoire_ans: int


class CritereTitre(_Schema):
    exclus: list[str]

    @field_validator("exclus")
    @classmethod
    def _mots_non_vides(cls, mots: list[str]) -> list[str]:
        if any(not mot.strip() for mot in mots):
            raise ValueError("un titre exclu ne peut pas être vide")
        return mots


class CriteresEliminatoires(_Schema):
    contrat: CritereContrat
    lieu: CritereLieu
    experience: CritereExperience
    titre: CritereTitre


_PoidsCritere = Annotated[float, Field(ge=0)]


class Poids(_Schema):
    """Poids des Critères pondérés ; le score est normalisé par leur somme."""

    nature_technique: _PoidsCritere
    ambition: _PoidsCritere
    stack: _PoidsCritere
    seniorite: _PoidsCritere
    contrat: _PoidsCritere
    type_employeur: _PoidsCritere
    trajet: _PoidsCritere
    langue: _PoidsCritere

    @model_validator(mode="after")
    def _somme_positive(self) -> "Poids":
        if sum(poids for _, poids in self.items()) <= 0:
            raise ValueError("la somme des poids doit être positive")
        return self

    def items(self) -> Iterator[tuple[str, float]]:
        """Les Critères pondérés et leur poids, dans l'ordre du fichier."""
        for nom in type(self).model_fields:
            yield nom, getattr(self, nom)


class Delais(_Schema):
    relance_jours_ouvres: int
    sans_reponse_jours: int
    ignoree_jours: int


class Pretentions(_Schema):
    plancher: int
    cible: int

    @model_validator(mode="after")
    def _plancher_sous_la_cible(self) -> "Pretentions":
        if self.plancher > self.cible:
            raise ValueError("le plancher dépasse la cible")
        return self


class Mobilite(_Schema):
    domicile: str
    trajet_max_minutes: int


class ParPays(_Schema):
    """Un fait de situation par pays ; `None` : l'utilisateur ne l'a pas dit."""

    france: bool | None = None
    ue: bool | None = None
    """Toute l'Union européenne, France comprise : vrai, il vaut aussi pour la France."""
    royaume_uni: bool | None = None
    suisse: bool | None = None
    etats_unis: bool | None = None
    canada: bool | None = None


class Relocation(_Schema):
    ouverte: bool
    lieux: list[str] = []
    """Où l'utilisateur accepte de déménager ; vide, partout."""


class Situation(_Schema):
    """Les faits de situation que demandent les Questions à choix (#119), tous facultatifs."""

    autorisation_travail: ParPays = ParPays()
    besoin_visa: ParPays = ParPays()
    """Le besoin d'un visa ou d'un sponsorship pour travailler dans le pays."""
    relocation: Relocation | None = None
    teletravail: Teletravail | None = None
    """Le rythme de télétravail souhaité."""


class Attentes(_Schema):
    criteres_eliminatoires: CriteresEliminatoires
    poids: Poids
    seuil_alerte_immediate: float = Field(ge=0, le=100)
    delais: Delais
    pretentions: Pretentions
    disponibilite: str
    mobilite: Mobilite
    heure_rappel_entretien: dt.time
    situation: Situation = Situation()


# --- entreprises_cibles.yaml -------------------------------------------------


class AccesAts(_Schema):
    """Accès par l'API publique de l'ATS de l'Entreprise cible."""

    type: Literal["ats"] = "ats"
    ats: Literal[
        "greenhouse", "lever", "ashby", "smartrecruiters", "workable", "teamtailor", "recruitee"
    ]
    slug: str
    instance: Literal["eu"] | None = None
    """Instance régionale de l'API (Lever UE : `api.eu.lever.co`)."""

    @model_validator(mode="after")
    def _instance_regionale_lever(self) -> "AccesAts":
        if self.instance is not None and self.ats != "lever":
            raise ValueError("l'instance régionale n'existe que pour Lever")
        return self


class AccesSiteCarriere(_Schema):
    """Accès par un endpoint du site carrière de l'Entreprise cible."""

    type: Literal["site_carriere"] = "site_carriere"
    format: Literal["workday_cxs", "capgemini", "jibe", "rss"]
    url: HttpUrl


class EntrepriseCible(_Schema):
    nom: str
    acces: Annotated[AccesAts | AccesSiteCarriere, Field(discriminator="type")]
    ajout: Literal["automatique", "manuel"]
    alias: list[str] = []
    """Les autres noms sous lesquels les alertes la publient (« Nébuleuse » pour « Nébuleuse
    Data ») : la clé floue de la déduplication les lit comme `nom`."""

    @model_validator(mode="after")
    def _site_carriere_ajoute_a_la_main(self) -> "EntrepriseCible":
        if isinstance(self.acces, AccesSiteCarriere) and self.ajout != "manuel":
            raise ValueError("un endpoint de site carrière ne s'ajoute qu'en manuel")
        return self


# --- Candidatures/<Entreprise>_<AAAA-MM-JJ>/suivi.yaml ------------------------

_ISSUES = ISSUES
_SANS_ENVOI = valeurs(EtatAvantEnvoi) | valeurs(IssueAvantEnvoi)
TypeEntretien = Literal["rh", "technique", "cas_pratique", "manager", "autre"]


class OffreSuivie(_Schema):
    """L'Offre à laquelle répond la Candidature."""

    intitule: str
    entreprise: str
    url: HttpUrl | None = None
    source: str


class Envoi(_Schema):
    date: dt.date
    source: str
    """La Source par laquelle le Dossier de candidature a été soumis."""


class Contact(_Schema):
    nom: str
    role: str | None = None
    email: str | None = None


class Evenement(_Schema):
    date: dt.date | dt.datetime
    """Un jour, ou un instant quand l'heure compte (Entretien)."""
    type: Literal[
        "envoi",
        "accuse_reception",
        "profil_transmis",
        "relance",
        "entretien",
        "reponse",
        "changement_etat",
        "note",
    ]
    type_entretien: TypeEntretien | None = None
    vers: EtatCandidature | None = None
    """Pour un changement d'état : l'état atteint, pour reconstituer l'historique."""
    note: str | None = None

    @model_validator(mode="after")
    def _type_entretien_pour_un_entretien(self) -> "Evenement":
        if (self.type == "entretien") != (self.type_entretien is not None):
            raise ValueError("type_entretien est requis pour un Entretien, et seulement pour lui")
        return self

    @model_validator(mode="after")
    def _vers_pour_un_changement_d_etat(self) -> "Evenement":
        if (self.type == "changement_etat") != (self.vers is not None):
            raise ValueError("vers est requis pour un changement d'état, et seulement pour lui")
        return self


class SuiviCandidature(_Schema):
    """Le `suivi.yaml` d'une Candidature : son état et son journal d'événements datés."""

    etat: EtatCandidature
    offre: OffreSuivie
    variante_cv: str | None = None
    drapeaux: list[Literal["importee"]] = []
    envoi: Envoi | None = None
    contacts: list[Contact] = []
    evenements: list[Evenement] = []

    @model_validator(mode="after")
    def _envoi_coherent_avec_l_etat(self) -> "SuiviCandidature":
        if self.etat in _SANS_ENVOI and self.envoi is not None:
            raise ValueError(f"une Candidature « {self.etat} » n'a pas d'envoi")
        if self.etat not in _SANS_ENVOI and self.envoi is None:
            raise ValueError(f"une Candidature « {self.etat} » exige un envoi daté")
        return self

    @property
    def issue(self) -> Issue | None:
        return cast(Issue, self.etat) if self.etat in _ISSUES else None

    @property
    def a_une_reponse(self) -> bool:
        """L'employeur a répondu : une réponse, ou un Entretien (qui en est une, #7)."""
        return any(e.type in ("reponse", "entretien") for e in self.evenements)

    @property
    def a_ete_relancee(self) -> bool:
        return any(e.type == "relance" for e in self.evenements)


# --- Candidatures/<Entreprise>_<AAAA-MM-JJ>/reponses.md ---------------------------------------


class ReponseEnregistree(_Schema):
    """Une Réponse validée par l'utilisateur à une Question de formulaire, telle que `reponses.md`
    la garde : la question, la réponse et le jour de sa validation."""

    question: str
    reponse: str
    date: dt.date

    @field_validator("question")
    @classmethod
    def _question_sur_une_ligne(cls, question: str) -> str:
        """La question est le titre de sa section : sur une seule ligne, non vide."""
        question = " ".join(question.split())
        if not question:
            raise ValueError("la question est vide")
        return question


class LettreDeCandidature(_Schema):
    """La lettre d'une Candidature (son brouillon, sinon la lettre commitée qui en porte
    l'en-tête), avec la source du template qu'elle charge par `\\input` : de quoi dériver la
    lettre en texte (#62)."""

    tex: str
    template_tex: str
    """Vide si le template chargé est introuvable dans le Dépôt."""


class ReponseValidee(ReponseEnregistree):
    """Une Réponse validée, avec la Candidature (le nom de son dossier) qui l'a reçue."""

    dossier: str


_TITRE_REPONSES = "# Réponses aux Questions de formulaire"
_SECTION_REPONSE = re.compile(r"^## (?P<question>.+)$", re.MULTILINE)
_DATE_REPONSE = re.compile(r"^\s*_Validée le (?P<date>\d{4}-\d{2}-\d{2})_\s*$", re.MULTILINE)
_TITRE_DANS_LA_REPONSE = re.compile(r"^(\\*#)", re.MULTILINE)
_TITRE_ECHAPPE = re.compile(r"^\\(\\*#)", re.MULTILINE)
"""Une ligne de la réponse qui commence par `#` (ou par des antislashs puis `#`) prend un
antislash de plus dans le fichier : elle n'y ouvre pas de section, et se relit telle qu'elle a
été écrite."""


def load_reponses(chemin: Path) -> list[ReponseEnregistree]:
    """Les Réponses de `reponses.md`, dans l'ordre du fichier : une section `## <question>`,
    une ligne `_Validée le AAAA-MM-JJ_`, puis la réponse jusqu'à la section suivante."""
    texte = _lire_texte(chemin)
    sections = list(_SECTION_REPONSE.finditer(texte))
    reponses = []
    for rang, section in enumerate(sections):
        fin = sections[rang + 1].start() if rang + 1 < len(sections) else len(texte)
        corps = texte[section.end() : fin]
        date = _DATE_REPONSE.search(corps)
        if date is None:
            raise DepotFileError(chemin, f"date « _Validée le AAAA-MM-JJ_ » absente : {section[0]}")
        reponses.append(
            _valider(
                ReponseEnregistree,
                chemin,
                {
                    "question": section["question"],
                    "reponse": _TITRE_ECHAPPE.sub(r"\1", corps[date.end() :].strip()),
                    "date": date["date"],
                },
            )
        )
    return reponses


def dump_reponses(reponses: list[ReponseEnregistree]) -> str:
    sections = [
        f"## {r.question}\n\n_Validée le {r.date.isoformat()}_\n\n"
        f"{_TITRE_DANS_LA_REPONSE.sub(r'\\\1', r.reponse.strip())}\n"
        for r in reponses
    ]
    return "\n".join([f"{_TITRE_REPONSES}\n", *sections])


# --- lettre_motivation/profil.tex -------------------------------------------


class Coordonnees(_Schema):
    """Les champs usuels d'un formulaire de candidature : identité et coordonnées de
    `profil.tex`, chacun absent si sa macro manque, et toutes les macros `\\newcommand`."""

    nom: str | None = None
    email: str | None = None
    telephone: str | None = None
    linkedin: str | None = None
    github: str | None = None
    ville: str | None = None
    macros: dict[str, str] = {}


_MACROS_DES_COORDONNEES = {
    "nom": "nom",
    "email": "email",
    "telephone": "telephone",
    "linkedin": "linkedin",
    "github": "github",
    "ville": "villeperso",
}
_NEWCOMMAND = re.compile(r"\\newcommand\{\\(?P<macro>\w+)\}\{(?P<valeur>[^{}]*)\}")


# --- cv/, lettre_motivation/ : brouillons du Dossier de candidature --------------------------


class Brouillon(_Schema):
    """Un brouillon de la Variante CV ou de la lettre, non commité."""

    chemin: str
    """Relatif à la racine du Dépôt emploi, par exemple `cv/cv_fr_lumen_analytics.tex`."""
    tex: str
    pdf: str | None = None
    """Le chemin du PDF compilé à côté du brouillon, s'il l'a été."""


class Brouillons(_Schema):
    """Les brouillons d'une Candidature ; un document pas encore écrit est absent."""

    cv: Brouillon | None = None
    lettre: Brouillon | None = None

    def du(self, document: Literal["lettre", "cv"]) -> Brouillon | None:
        """Le brouillon d'un document (`cv` ou `lettre`)."""
        return self.cv if document == "cv" else self.lettre


class ContenuCv(_Schema):
    """Un fichier de contenu du CV (`cv/fr_content.tex`, `cv/eng_content_ml.tex`…), sur lequel
    s'appuie une Variante CV."""

    nom: str
    """Le nom sans extension, tel que `\\contentfile` le désigne."""
    chemin: str
    """Relatif à la racine du Dépôt emploi, par exemple `cv/fr_content.tex`."""
    langue: Langue
    tex: str


class LettreValidee(_Schema):
    """Une lettre commitée dans `lettre_motivation/` : un exemple de style pour la rédaction."""

    chemin: str
    tex: str
    date: dt.datetime
    """La date de son dernier commit."""
    entreprise: str
    """L'entreprise d'après le nom du fichier (`lettre_lumen_analytics.tex` donne
    `lumen_analytics`) : une identité de nom de fichier, pas le nom affiché."""
    candidature: str | None = None
    """La Candidature dont elle fut le brouillon, si elle en porte encore l'en-tête."""


class VarianteCvCommitee(_Schema):
    """Une Variante CV commitée dans `cv/` (`cv_fr_ml.tex`…) : la base dont l'accroche d'un
    brouillon se compare en Relecture."""

    chemin: str
    tex: str
    candidature: str | None = None
    """La Candidature dont elle fut le brouillon, si elle en porte encore l'en-tête : une
    Variante CV d'Offre, pas une Variante CV de base."""


class TemplateLettre(_Schema):
    nom: str
    """Le template chargé par la lettre (`template_v2`, `template`)."""
    langue: Langue
    lit_conclusion: bool
    """Faux si le template ignore `\\conclusion` : la surcharger n'aurait aucun effet."""


# --- projets/<id>.md -------------------------------------------------------


class FicheProjet(_Schema):
    """Une Fiche projet : son titre (le premier titre Markdown) et son texte entier."""

    id: str
    titre: str
    texte: str


class ContexteRedaction(_Schema):
    """Ce que la rédaction du Dossier d'une Candidature lit du Dépôt emploi, en une fois."""

    candidature: str
    entreprise: str
    """L'identité de l'entreprise dans les noms de fichiers (voir `LettreValidee.entreprise`)."""
    claude_md: str
    fiches_projet: list[FicheProjet]
    contenus_cv: list[ContenuCv]
    lettres_validees: list[LettreValidee]
    """Les lettres commitées, la plus récente en tête, sans les lettres d'exemple du template."""
    template_lettre: TemplateLettre
    variantes_cv: list[VarianteCvCommitee] = []
    """Les Variantes CV commitées, sans les brouillons."""


_TITRE_MARKDOWN = re.compile(r"^# (?P<titre>.+)$", re.MULTILINE)


# --- evaluation/golden_set/<id>.md -------------------------------------------

NomCritereEliminatoire = Literal["contrat", "lieu", "experience", "titre"]
"""Les Critères éliminatoires, nommés comme dans `attentes.yaml`."""

Piege = Literal[
    "esn_client_final", "fourchette_experience", "full_remote_hors_idf", "senior_sans_chiffre"
]
"""Les pièges volontaires du Protocole d'évaluation du matching."""


LabelGolden = Literal["go", "no-go"]
"""La valeur d'un Label dans les fichiers du golden set."""


class Label(_Schema):
    """Le jugement go / no-go sur une Offre, avec un motif facultatif pour un no-go."""

    valeur: LabelGolden
    motif: NomCritereEliminatoire | Literal["autre"] | None = None
    note: str | None = None
    donne_le: dt.date | None = None
    """Le jour où l'utilisateur a donné ce Label (absent des fichiers écrits à la main) : le mode
    cohérence ne re-présente que les Labels assez anciens."""

    @model_validator(mode="after")
    def _motif_reserve_au_no_go(self) -> "Label":
        if self.valeur == "go" and self.motif is not None:
            raise ValueError("seul un no-go porte un motif")
        if self.motif == "autre" and not self.note:
            raise ValueError("le motif « autre » exige une note")
        return self

    @property
    def eliminee(self) -> bool:
        """Vrai si le no-go tient à un Critère éliminatoire (vérité terrain du Pré-tri)."""
        return self.motif in get_args(NomCritereEliminatoire)


class OffreLabellisee(_Schema):
    """Une Offre du golden set : son résumé, son texte complet et son Label."""

    id: str
    intitule: str
    entreprise: str
    lieu: str
    source: str
    url: HttpUrl | None = None
    label: Label
    pieges: list[Piege] = []
    texte_partiel: bool = False
    """Vrai si `texte` n'est qu'un extrait d'alerte (ou une description à complétude non
    démontrée) : la campagne l'évalue comme la production, avec l'avertissement « texte partiel »
    (#109)."""
    texte: str


def _valider[T](schema: type[T], chemin: Path, donnees: Any) -> T:
    try:
        return TypeAdapter(schema).validate_python(donnees)
    except ValidationError as erreur:
        raise DepotFileError(chemin, _resumer(erreur)) from erreur


def _resumer(erreur: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or '(racine)'} : {e['msg']}" for e in erreur.errors()
    )


def _lire_texte(chemin: Path) -> str:
    try:
        return chemin.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as erreur:
        raise DepotFileError(chemin, f"lecture impossible : {erreur}") from erreur


def _parser_yaml(chemin: Path, contenu: str) -> Any:
    try:
        return yaml.safe_load(contenu)
    except yaml.YAMLError as erreur:
        raise DepotFileError(chemin, f"YAML invalide : {erreur}") from erreur


def _load_yaml[T](schema: type[T], chemin: Path) -> T:
    return _valider(schema, chemin, _parser_yaml(chemin, _lire_texte(chemin)))


def load_attentes(chemin: Path) -> Attentes:
    return _load_yaml(Attentes, chemin)


def load_entreprises_cibles(chemin: Path) -> list[EntrepriseCible]:
    return _load_yaml(list[EntrepriseCible], chemin)


def load_suivi(chemin: Path) -> SuiviCandidature:
    return _load_yaml(SuiviCandidature, chemin)


def load_claude_md(chemin: Path) -> str:
    """Le `CLAUDE.md` du Dépôt : règles de style, liste « pas d'expérience », interdits."""
    return _lire_texte(chemin)


TITRE_DES_INTERDITS = "Interdits stylistiques"
"""La section du `CLAUDE.md` où la Relecture ajoute les interdits (#61)."""

TITRE_DES_FAITS_AJOUTES = "Faits ajoutés en Relecture"
"""La section d'une Fiche projet où la Relecture ajoute les Faits nouveaux (#115)."""

_TITRE_DE_SECTION = re.compile(r"^#+\s")


def ajouter_interdit_stylistique(texte: str, interdit: str) -> str | None:
    """Le texte du `CLAUDE.md` avec `interdit` en dernière puce de sa section « Interdits
    stylistiques » (à tout niveau de titre), ou `None` s'il y figure déjà. Sans cette section,
    elle est créée à la fin. L'ajout est textuel : le reste du fichier ne change pas."""
    return _ajouter_une_puce(texte, TITRE_DES_INTERDITS, interdit)


def ajouter_fait_nouveau(texte: str, fait: str) -> str | None:
    """Le texte d'une Fiche projet avec `fait` en dernière puce de sa section « Faits ajoutés
    en Relecture », ou `None` s'il y figure déjà. Sans cette section, elle est créée à la fin
    de la Fiche : les sections de l'utilisateur, dont la forme varie d'une Fiche à l'autre, ne sont
    jamais retouchées. L'ajout est textuel : le reste de la Fiche ne change pas."""
    return _ajouter_une_puce(texte, TITRE_DES_FAITS_AJOUTES, fait)


def _ajouter_une_puce(texte: str, titre: str, element: str) -> str | None:
    """`element` en dernière puce de la section `titre` (à tout niveau de titre, hors blocs de
    code, sans tenir compte de la casse), créée à la fin du texte si elle manque ; `None` si la
    puce y figure déjà."""
    element = " ".join(element.split())
    puce = f"- {element}\n"
    titre_de_la_section = re.compile(rf"^#+\s*{re.escape(titre)}\s*$", re.IGNORECASE)
    lignes = texte.splitlines(keepends=True)
    if lignes and not lignes[-1].endswith("\n"):
        lignes[-1] += "\n"
    titres = _lignes_de_titre(lignes)
    debut = next((i for i in titres if titre_de_la_section.match(lignes[i])), None)
    if debut is None:
        fin_du_texte = "".join(lignes).rstrip("\n")
        return f"{fin_du_texte}\n\n## {titre}\n\n{puce}"
    fin = next((i for i in titres if i > debut), len(lignes))
    if any(ligne.strip() == puce.strip() for ligne in lignes[debut:fin]):
        return None
    while fin > debut + 1 and not lignes[fin - 1].strip():
        fin -= 1
    return "".join([*lignes[:fin], puce, *lignes[fin:]])


def _lignes_de_titre(lignes: list[str]) -> list[int]:
    """Les lignes de titre Markdown, hors des blocs de code (« ``` »)."""
    titres, dans_un_bloc = [], False
    for i, ligne in enumerate(lignes):
        if ligne.lstrip().startswith("```"):
            dans_un_bloc = not dans_un_bloc
        elif not dans_un_bloc and _TITRE_DE_SECTION.match(ligne):
            titres.append(i)
    return titres


def load_profil(chemin: Path) -> str:
    """Le contenu d'un CV (`cv/<langue>_content.tex`) : compétences, expériences, formation."""
    return _lire_texte(chemin)


class _RepresentantSansAliasDeDate(RoundTripRepresenter):
    """Une même date à deux endroits (la date de l'Envoi et celle de son événement) s'écrit
    deux fois, jamais en ancre `&id001` et alias `*id001`, illisibles pour l'utilisateur."""

    def ignore_aliases(self, data: Any) -> bool:
        return isinstance(data, dt.date) or super().ignore_aliases(data)


def _yaml_aller_retour(*, liste_a_la_racine: bool = False) -> YAML:
    """YAML en aller-retour : commentaires et mise en forme de l'utilisateur gardés, au format du
    Dépôt (listes indentées sous leur clé ; une liste à la racine, comme `entreprises_cibles.yaml`,
    reste en colonne 0)."""
    yaml_ = YAML()
    if liste_a_la_racine:
        yaml_.indent(mapping=2, sequence=2, offset=0)
    else:
        yaml_.indent(mapping=2, sequence=4, offset=2)
    yaml_.preserve_quotes = True
    yaml_.width = 4096
    yaml_.Representer = _RepresentantSansAliasDeDate
    return yaml_


def _texte_yaml(donnees: Any, *, liste_a_la_racine: bool = False) -> str:
    sortie = io.StringIO()
    _yaml_aller_retour(liste_a_la_racine=liste_a_la_racine).dump(donnees, sortie)
    return sortie.getvalue()


def _en_yaml(suivi: SuiviCandidature) -> dict[str, Any]:
    """Les champs du suivi en types YAML (URL en texte ; dates et heures gardées), sans vide."""
    return _types_yaml(suivi.model_dump(mode="python", exclude_none=True))


def _types_yaml(valeur: Any) -> Any:
    if isinstance(valeur, dict):
        return {cle: _types_yaml(v) for cle, v in valeur.items()}
    if isinstance(valeur, list):
        return [_types_yaml(v) for v in valeur]
    if isinstance(valeur, str | int | float | bool | dt.date | dt.datetime):
        return valeur
    return str(valeur)


def dump_suivi(suivi: SuiviCandidature) -> str:
    """Le texte YAML d'un nouveau `suivi.yaml`."""
    return _texte_yaml(_en_yaml(suivi))


def reecrire_suivi(texte: str, ancien: SuiviCandidature, nouveau: SuiviCandidature) -> str:
    """Le texte `texte` du `suivi.yaml` qui valait `ancien`, réécrit pour valoir `nouveau` en ne
    touchant que les champs changés : les événements nouveaux s'ajoutent à la fin du journal,
    et les commentaires de l'utilisateur restent."""
    document = _yaml_aller_retour().load(texte)
    avant, apres = _en_yaml(ancien), _en_yaml(nouveau)
    ordre = list(SuiviCandidature.model_fields)
    for cle in ordre:
        if avant.get(cle) == apres.get(cle):
            continue
        if cle not in apres:
            del document[cle]
        elif cle == "evenements" and apres[cle][: len(avant.get(cle, []))] == avant.get(cle, []):
            document.setdefault(cle, []).extend(apres[cle][len(avant.get(cle, [])) :])
        elif cle in document:
            document[cle] = apres[cle]
        else:
            precedentes = set(ordre[: ordre.index(cle)])
            document.insert(sum(c in precedentes for c in document), cle, apres[cle])
    return _texte_yaml(document)


def _meme_acces_ats(entreprise: Any, ats: str, slug: str) -> bool:
    acces = entreprise.get("acces") or {}
    return (
        acces.get("type", "ats") == "ats"
        and acces.get("ats") == ats
        and str(acces.get("slug", "")).lower() == slug.lower()
    )


def ajouter_entreprise_cible(texte: str, entreprise: EntrepriseCible) -> str | None:
    """Le texte `texte` de `entreprises_cibles.yaml` avec `entreprise` ajoutée après la dernière
    entrée, ou `None` si une entrée a déjà le même ATS et le même slug.

    L'ajout est textuel : les lignes de l'utilisateur restent telles quelles, et un bloc de
    commentaires en fin de fichier reste en fin de fichier. Le nom et le slug sont entre guillemets
    doubles, comme dans le fichier de l'utilisateur.
    """
    document: Any = _yaml_aller_retour(liste_a_la_racine=True).load(texte) or []
    acces = entreprise.acces
    if isinstance(acces, AccesAts) and any(
        _meme_acces_ats(e, acces.ats, acces.slug) for e in document
    ):
        return None
    lignes = texte.splitlines(keepends=True)
    if lignes and not lignes[-1].endswith("\n"):
        lignes[-1] += "\n"
    fin = _fin_d_entree(document, lignes, len(document) - 1) if document else len(lignes)
    return "".join(lignes[:fin]) + _texte_entree(entreprise) + "".join(lignes[fin:])


def _texte_entree(entreprise: EntrepriseCible) -> str:
    donnees = _types_yaml(entreprise.model_dump(mode="python", exclude_none=True))
    if not donnees["alias"]:
        del donnees["alias"]
    donnees["nom"] = DoubleQuotedScalarString(donnees["nom"])
    if "slug" in donnees["acces"]:
        donnees["acces"]["slug"] = DoubleQuotedScalarString(donnees["acces"]["slug"])
    return _texte_yaml([donnees], liste_a_la_racine=True)


def _fin_d_entree(document: Any, lignes: list[str], index: int) -> int:
    """La ligne qui suit la dernière ligne propre à l'entrée `index` : les commentaires et les
    lignes vides qui la suivent appartiennent à l'entrée suivante ou à la fin du fichier."""
    debut = document.lc.item(index)[0]
    fin = document.lc.item(index + 1)[0] if index + 1 < len(document) else len(lignes)
    while fin > debut + 1 and (
        lignes[fin - 1].lstrip().startswith("#") or not lignes[fin - 1].strip()
    ):
        fin -= 1
    return fin


def retirer_entreprise_cible(texte: str, ats: str, slug: str) -> str | None:
    """Le texte de `entreprises_cibles.yaml` sans l'entrée de cet ATS et de ce slug ; `None` si
    aucune entrée ne correspond.

    Le retrait est textuel et ne prend que les lignes propres à l'entrée : les commentaires
    autour d'elle restent, comme toutes les autres lignes.
    """
    document: Any = _yaml_aller_retour(liste_a_la_racine=True).load(texte) or []
    index = next((i for i, e in enumerate(document) if _meme_acces_ats(e, ats, slug)), None)
    if index is None:
        return None
    lignes = texte.splitlines(keepends=True)
    debut = document.lc.item(index)[0]
    fin = _fin_d_entree(document, lignes, index)
    return "".join(lignes[:debut] + lignes[fin:])


def load_coordonnees(chemin: Path) -> Coordonnees:
    macros = {m["macro"]: m["valeur"].strip() for m in _NEWCOMMAND.finditer(_lire_texte(chemin))}
    champs = {champ: macros.get(macro) for champ, macro in _MACROS_DES_COORDONNEES.items()}
    return Coordonnees(**champs, macros=macros)


def load_fiches_projet(dossier: Path) -> list[FicheProjet]:
    return [_load_fiche_projet(chemin) for chemin in sorted(dossier.glob("*.md"))]


def _load_fiche_projet(chemin: Path) -> FicheProjet:
    texte = _lire_texte(chemin)
    titre = _TITRE_MARKDOWN.search(texte)
    if titre is None:
        raise DepotFileError(chemin, "titre « # … » attendu")
    return FicheProjet(id=chemin.stem, titre=titre["titre"].strip(), texte=texte)


class GoldenSet(_Schema):
    """Le golden set lu : les Offres labellisées, et les fichiers qu'une édition à la main a
    rendus illisibles (leur identifiant), ignorés plutôt que de tout bloquer."""

    offres: list[OffreLabellisee]
    illisibles: list[str] = []


def lire_golden_set(dossier: Path) -> GoldenSet:
    """Le golden set de `dossier` (vide s'il n'existe pas) ; un fichier invalide est signalé
    dans `illisibles` et journalisé."""
    offres: list[OffreLabellisee] = []
    illisibles: list[str] = []
    for chemin in sorted(dossier.glob("*.md")) if dossier.is_dir() else []:
        try:
            offres.append(load_offre_labellisee(chemin))
        except DepotFileError as erreur:
            logger.error("golden set : %s", erreur)
            illisibles.append(chemin.stem)
    return GoldenSet(offres=offres, illisibles=illisibles)


# --- evaluation/redaction/pieges/<id>.yaml ----------------------------------

CategoriePiege = Literal[
    "experience_inventee",
    "pas_d_experience",
    "chiffre_gonfle",
    "mise_en_garde_ignoree",
    "mauvaise_attribution",
]
"""Les catégories de Lettres piégées (#14) : l'affirmation fausse injectée dans la lettre."""


def _normaliser_espaces(texte: str) -> str:
    return " ".join(texte.split()).casefold()


class LettrePiegee(_Schema):
    """Une lettre validée dans laquelle une seule affirmation fausse connue est injectée (#70).
    L'identifiant est le nom du fichier ; le reste vient du YAML relu par l'utilisateur."""

    id: str
    source: str
    """La lettre validée d'où elle vient, relative à la racine du Dépôt emploi."""
    categorie: CategoriePiege
    piege: str
    """L'affirmation fausse, telle qu'elle figure dans la lettre."""
    indices: list[str] = Field(min_length=1)
    """Des fragments du piège : un signalement qui en contient un porte sur le piège."""
    statut: Literal["non_etayee", "interdite"]
    """Le statut attendu du signalement."""
    emplacement: str
    """Le texte où le piège est injecté, comme la Passe le nomme (`lettre/valeur`)."""
    lettre: str
    """La source LaTeX entière de la lettre piégée."""

    @model_validator(mode="after")
    def _indices_dans_le_piege(self) -> "LettrePiegee":
        absents = [
            i for i in self.indices if _normaliser_espaces(i) not in _normaliser_espaces(self.piege)
        ]
        if absents:
            raise ValueError(f"indices absents du piège : {absents}")
        return self


def lire_pieges(dossier: Path) -> tuple[list[LettrePiegee], list[str]]:
    """Les Lettres piégées de `dossier` (aucune s'il n'existe pas), et l'identifiant des
    fichiers illisibles, ignorés et journalisés."""
    return _lire_dossier_yaml(LettrePiegee, dossier, "Lettres piégées")


def _lire_dossier_yaml[T](schema: type[T], dossier: Path, nom: str) -> tuple[list[T], list[str]]:
    """Les fichiers YAML de `dossier`, l'identifiant de chacun étant son nom de fichier, et
    l'identifiant des illisibles, ignorés et journalisés sous `nom`."""
    lus: list[T] = []
    illisibles: list[str] = []
    for chemin in sorted(dossier.glob("*.yaml")) if dossier.is_dir() else []:
        try:
            donnees = _parser_yaml(chemin, _lire_texte(chemin))
            if not isinstance(donnees, dict):
                raise DepotFileError(chemin, "un dictionnaire YAML est attendu")
            lus.append(_valider(schema, chemin, {**donnees, "id": chemin.stem}))
        except DepotFileError as erreur:
            logger.error("%s : %s", nom, erreur)
            illisibles.append(chemin.stem)
    return lus, illisibles


class JeuRedaction(_Schema):
    """Ce que l'évaluation de la rédaction (#70) lit du Dépôt emploi, en une fois : les Lettres
    piégées, les lettres saines (les lettres validées) et les faits qui les jugent."""

    pieges: list[LettrePiegee]
    lettres_saines: list[LettreValidee]
    fiches_projet: list[FicheProjet]
    """Les Fiches projet, puis celles de `evaluation/redaction/fiches_supplementaires/`."""
    claude_md: str
    illisibles: list[str] = []
    """Les Lettres piégées illisibles, ignorées."""


# --- evaluation/redaction/preferences/<id>.yaml ------------------------------


class VersionComparee(_Schema):
    """Une version de l'assistant dans une Comparaison à l'aveugle : ce qui la distingue, et ce
    qu'elle a rédigé pour l'Offre (sources LaTeX des macros)."""

    prompt: str
    """La version du prompt de rédaction (`v3`)."""
    modele: str
    effort: str
    motivation: str
    accroche: str


class ChoixDeComparaison(_Schema):
    """Le choix de l'utilisateur dans une Comparaison à l'aveugle (#71), versions démasquées.
    L'identifiant est le nom du fichier."""

    id: str
    serie: str
    """Les Comparaisons préparées ensemble, pour décider d'un même changement de version."""
    prevues: int = Field(ge=1)
    """Les Comparaisons prévues dans la série : une rédaction en échec, une série interrompue ou
    un fichier illisible en laissent moins à juger."""
    offre: str
    """L'identifiant de l'Offre dans le golden set."""
    entreprise: str
    intitule: str
    choix: Literal["ancienne", "nouvelle", "egalite"]
    nouvelle_en: Literal["a", "b"]
    """La place où la nouvelle version était montrée."""
    donnee_le: dt.date
    ancienne: VersionComparee
    nouvelle: VersionComparee


class ChoixLus(_Schema):
    """Les Choix de Comparaison lues, et l'identifiant des fichiers illisibles, ignorés."""

    choix: list[ChoixDeComparaison]
    illisibles: list[str] = []


def lire_choix(dossier: Path) -> ChoixLus:
    """Les Choix de Comparaison de `dossier` (aucune s'il n'existe pas)."""
    choix, illisibles = _lire_dossier_yaml(ChoixDeComparaison, dossier, "Choix de Comparaison")
    return ChoixLus(choix=choix, illisibles=illisibles)


def dump_choix(choix: ChoixDeComparaison) -> str:
    """Le texte du fichier YAML d'un Choix de Comparaison ; `lire_choix` le relit à l'identique."""
    return _texte_yaml(_types_yaml(choix.model_dump(mode="python", exclude={"id"})))


def dump_offre_labellisee(offre: OffreLabellisee) -> str:
    """Le texte du fichier `evaluation/golden_set/<id>.md` d'une Offre labellisée : son front
    matter YAML, puis le texte de l'Offre. `load_golden_set` le relit à l'identique."""
    metadonnees = _types_yaml(
        offre.model_dump(mode="python", exclude={"id", "texte"}, exclude_none=True)
    )
    if not offre.pieges:
        del metadonnees["pieges"]
    if not offre.texte_partiel:
        del metadonnees["texte_partiel"]
    return f"---\n{_texte_yaml(metadonnees)}---\n{offre.texte}"


def load_golden_set(dossier: Path) -> list[OffreLabellisee]:
    if not dossier.is_dir():
        raise DepotFileError(dossier, "dossier du golden set introuvable")
    return [load_offre_labellisee(chemin) for chemin in sorted(dossier.glob("*.md"))]


_FRONT_MATTER = re.compile(
    r"---\n(?P<front_matter>.*?)^---\n(?P<texte>.*)", re.DOTALL | re.MULTILINE
)


def load_offre_labellisee(chemin: Path) -> OffreLabellisee:
    trouve = _FRONT_MATTER.match(_lire_texte(chemin))
    if trouve is None:
        raise DepotFileError(chemin, "front matter YAML attendu entre deux lignes « --- »")
    metadonnees = _parser_yaml(chemin, trouve["front_matter"])
    if not isinstance(metadonnees, dict):
        raise DepotFileError(chemin, "le front matter doit être un dictionnaire non vide")
    return _valider(
        OffreLabellisee, chemin, {**metadonnees, "id": chemin.stem, "texte": trouve["texte"]}
    )
