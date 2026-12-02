"""Schémas et loaders des fichiers du Dépôt emploi.

Chaque loader lit un fichier, le valide et renvoie un modèle Pydantic immuable.
"""

import datetime as dt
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
    model_validator,
)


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


class Attentes(_Schema):
    criteres_eliminatoires: CriteresEliminatoires
    poids: Poids
    seuil_alerte_immediate: float = Field(ge=0, le=100)
    delais: Delais
    pretentions: Pretentions
    disponibilite: str
    mobilite: Mobilite
    heure_rappel_entretien: dt.time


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
    format: Literal["workday_cxs", "jibe", "rss"]
    url: HttpUrl


class EntrepriseCible(_Schema):
    nom: str
    acces: Annotated[AccesAts | AccesSiteCarriere, Field(discriminator="type")]
    ajout: Literal["automatique", "manuel"]

    @model_validator(mode="after")
    def _site_carriere_ajoute_a_la_main(self) -> "EntrepriseCible":
        if isinstance(self.acces, AccesSiteCarriere) and self.ajout != "manuel":
            raise ValueError("un endpoint de site carrière ne s'ajoute qu'en manuel")
        return self


# --- Candidatures/<Entreprise>_<AAAA-MM-JJ>/suivi.yaml ------------------------

Issue = Literal["acceptee", "refusee", "declinee", "abandonnee", "sans_reponse"]
EtatCandidature = (
    Literal["en_preparation", "prete", "envoyee", "en_entretien", "offre_recue"] | Issue
)
_ISSUES: frozenset[str] = frozenset(get_args(Issue))
_AVANT_ENVOI = frozenset({"en_preparation", "prete"})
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
    date: dt.datetime | dt.date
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
    note: str | None = None

    @model_validator(mode="after")
    def _type_entretien_pour_un_entretien(self) -> "Evenement":
        if (self.type == "entretien") != (self.type_entretien is not None):
            raise ValueError("type_entretien est requis pour un Entretien, et seulement pour lui")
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
        if self.etat in _AVANT_ENVOI and self.envoi is not None:
            raise ValueError(f"une Candidature « {self.etat} » n'a pas encore d'envoi")
        if self.etat not in _AVANT_ENVOI | {"abandonnee"} and self.envoi is None:
            raise ValueError(f"une Candidature « {self.etat} » exige un envoi daté")
        return self

    @property
    def issue(self) -> Issue | None:
        return cast(Issue, self.etat) if self.etat in _ISSUES else None


# --- evaluation/golden_set/<id>.md -------------------------------------------

CritereEliminatoire = Literal["contrat", "lieu", "experience", "titre"]
"""Les Critères éliminatoires, nommés comme dans `attentes.yaml`."""

Piege = Literal[
    "esn_client_final", "fourchette_experience", "full_remote_hors_idf", "senior_sans_chiffre"
]
"""Les pièges volontaires du Protocole d'évaluation du matching."""


class Label(_Schema):
    """Le jugement go / no-go sur une Offre, avec un motif facultatif pour un no-go."""

    valeur: Literal["go", "no-go"]
    motif: CritereEliminatoire | Literal["autre"] | None = None
    note: str | None = None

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
        return self.motif in get_args(CritereEliminatoire)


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


def _lire_yaml(chemin: Path) -> Any:
    return _parser_yaml(chemin, _lire_texte(chemin))


def _parser_yaml(chemin: Path, contenu: str) -> Any:
    try:
        return yaml.safe_load(contenu)
    except yaml.YAMLError as erreur:
        raise DepotFileError(chemin, f"YAML invalide : {erreur}") from erreur


def load_attentes(chemin: Path) -> Attentes:
    return _valider(Attentes, chemin, _lire_yaml(chemin))


def load_entreprises_cibles(chemin: Path) -> list[EntrepriseCible]:
    return _valider(list[EntrepriseCible], chemin, _lire_yaml(chemin))


def load_suivi(chemin: Path) -> SuiviCandidature:
    return _valider(SuiviCandidature, chemin, _lire_yaml(chemin))


def load_golden_set(dossier: Path) -> list[OffreLabellisee]:
    return [_load_offre_labellisee(chemin) for chemin in sorted(dossier.glob("*.md"))]


def _load_offre_labellisee(chemin: Path) -> OffreLabellisee:
    contenu = _lire_texte(chemin)
    if not contenu.startswith("---\n") or "\n---\n" not in contenu:
        raise DepotFileError(chemin, "front matter YAML attendu entre deux lignes « --- »")
    front_matter, texte = contenu.removeprefix("---\n").split("\n---\n", 1)
    metadonnees = _parser_yaml(chemin, front_matter)
    if not isinstance(metadonnees, dict):
        raise DepotFileError(chemin, "le front matter doit être un dictionnaire")
    return _valider(OffreLabellisee, chemin, {**metadonnees, "id": chemin.stem, "texte": texte})
