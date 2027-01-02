"""Sortie normalisée des ATS, port `Ats` et erreurs."""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from assistant_emploi.collecte.vocabulaire import ChampsCollectes, Contrat, Teletravail
from assistant_emploi.texte import Langue


class ErreurAts(Exception):
    """L'ATS n'a pas pu répondre (statut inattendu, limite de débit épuisée)."""


class BoardInconnu(Exception):
    """Le slug n'existe pas chez l'ATS : ce n'est pas une erreur de l'ATS (`ErreurAts`).

    Chez SmartRecruiters, un slug inconnu répond 200 avec une liste vide : un board vide
    y est indiscernable d'un slug inconnu.
    """


@dataclass(frozen=True)
class OffreAts:
    """Une Offre telle que l'ATS la publie, dans un format commun à tous les ATS."""

    cle_ats: str  # `<ats>:<slug>:<id>`, comme `ReferenceUrl.cle_ats`
    intitule: str
    entreprise: str
    lieu: str
    contrat: Contrat | None
    teletravail: Teletravail | None
    texte: str
    langue: Langue | None
    url_candidature: str
    publiee_le: datetime | None = None
    """Publication (ou dernière mise à jour publiée) d'après l'ATS ; `None` s'il ne la donne pas.
    C'est la date du filtre du premier passage du polling."""
    premiere_publication_le: datetime | None = None
    """La vraie date de publication, jamais celle d'une mise à jour ; `None` si l'ATS ne la donne
    pas. C'est celle que le polling garde sur l'Apparition."""

    @property
    def champs(self) -> ChampsCollectes:
        return ChampsCollectes(self.contrat, self.teletravail)


@dataclass(frozen=True)
class Options:
    """Ce qui fait d'une Question de formulaire une Question à choix (#119)."""

    libelles: tuple[str, ...] | None
    """Dans l'ordre du formulaire ; `None` si elles n'ont pas pu être lues (menu maison fermé)."""
    multiple: bool = False
    """Plusieurs options peuvent être cochées."""


@dataclass(frozen=True)
class QuestionAts:
    """Une Question de formulaire telle qu'une source la donne pour une Offre (#62) : l'ATS,
    L'utilisateur qui la colle, ou plus tard le DOM du formulaire (#65)."""

    question: str
    cle: str | None = None
    """`<ats>:<identifiant du champ>` : la reconnaître quand elle est pré-chargée de nouveau."""
    obligatoire: bool = False
    limite: int | None = None
    """La limite de caractères du champ, si la source la donne."""
    choix: Options | None = None
    """Les options d'une Question à choix ; `None` pour une réponse rédigée."""


CHAMPS_USUELS = re.compile(
    r"\b(?:name|nom|pr[ée]nom|e-?mail|phone|t[ée]l[ée]phone|linkedin|github|website|site web|"
    r"portfolio|salary|salaire|pr[ée]tentions|r[ée]mun[ée]ration|notice period|pr[ée]avis|"
    r"disponibilit[ée]|start date|address|adresse)\b",
    re.IGNORECASE,
)
"""Ce que demande une question d'identité, de liens, de disponibilité (Champs usuels) ou de
Prétentions : rempli depuis le profil et les Attentes, pas une Question de formulaire. Partagé
par les ATS et la lecture du DOM (#65)."""


def question_libre(question: str) -> bool:
    """Le libellé demande-t-il autre chose qu'un champ usuel ?"""
    return bool(question.strip()) and not CHAMPS_USUELS.search(question)


class Ats(Protocol):
    """Un ATS à l'API publique : une Offre par son ID, ou tout le board d'une entreprise."""

    nom: str

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        """L'Offre, ou `None` si elle n'existe plus. `BoardInconnu` si le slug n'existe pas.

        `entreprise` sert de nom quand l'API ne le donne pas (sinon le slug).
        """
        ...

    def questions(self, slug: str, id_offre: str) -> list[QuestionAts] | None:
        """Les questions propres au formulaire de l'Offre : à réponse libre, au-delà des champs
        usuels (identité, liens, CV, lettre), et à choix (`choix`), dont l'appelant écarte celles
        des Champs usuels ; vide si l'ATS ne les publie pas, `None` si l'Offre
        n'existe plus."""
        ...

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        """Toutes les Offres publiées du board. `BoardInconnu` si le slug n'existe pas."""
        ...


@runtime_checkable
class AtsParLien(Protocol):
    """Un ATS qui ne retrouve une Offre que par son URL entière, le slug et l'ID n'y suffisant pas
    (Workday CXS : l'hôte et le site du tenant sont dans l'URL). Il ne sert qu'à l'enrichissement
    par lien."""

    nom: str

    def recuperer_lien(self, url: str, *, entreprise: str | None = None) -> OffreAts | None: ...


class LimiteDeDebit(ErreurAts):
    """L'ATS répond encore 429 après toutes les reprises."""
