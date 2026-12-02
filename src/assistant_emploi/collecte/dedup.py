"""Déduplication en cascade des Offres : fonction pure, sans accès à la base.

Cascade : ID ATS (`ats:slug:id`), puis ID Source (`linkedin:<id>`, `indeed:<jk>`), puis clé
floue (entreprise + titre + ville normalisés) dans une fenêtre de temps configurable.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum

FENETRE_PAR_DEFAUT = timedelta(days=30)

_FORMES_JURIDIQUES = {"sas", "sasu", "sarl", "sa", "eurl", "inc", "llc", "ltd", "gmbh", "bv"}
_MENTION_GENRE = re.compile(r"\(?\b(?:h|f|m|d|x)\s*/\s*(?:h|f|m|d|x)(?:\s*/\s*(?:h|f|m|d|x))?\b\)?")


class Niveau(StrEnum):
    ATS = "ats"
    SOURCE = "source"
    FLOUE = "floue"


@dataclass(frozen=True)
class Candidat:
    """Une Offre qui vient d'être vue, avant rattachement à une Offre canonique."""

    entreprise: str
    titre: str
    vue_le: datetime
    ville: str = ""
    cle_ats: str | None = None
    cle_source: str | None = None


@dataclass(frozen=True)
class OffreConnue:
    """Ce que la déduplication sait d'une Offre canonique déjà enregistrée."""

    id: int
    entreprise: str
    titre: str
    derniere_vue_le: datetime
    ville: str = ""
    cle_ats: str | None = None
    cles_source: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class Correspondance:
    offre_id: int
    niveau: Niveau


# Point d'extension : confirme (ou infirme) une correspondance floue, par exemple par la
# similarité des descriptions. Par défaut, la clé floue suffit.
Confirmeur = Callable[[Candidat, OffreConnue], bool]


def _sans_accents(texte: str) -> str:
    decompose = unicodedata.normalize("NFKD", texte)
    return "".join(c for c in decompose if not unicodedata.combining(c))


def _mots(texte: str) -> list[str]:
    return re.sub(r"[^a-z0-9]+", " ", _sans_accents(texte).lower()).split()


def normaliser_entreprise(entreprise: str) -> str:
    mots = [m for m in _mots(entreprise) if m not in _FORMES_JURIDIQUES]
    return " ".join(mots)


def normaliser_titre(titre: str) -> str:
    sans_genre = _MENTION_GENRE.sub(" ", _sans_accents(titre).lower())
    return " ".join(_mots(sans_genre))


def normaliser_ville(ville: str) -> str:
    # « Paris 9e, Île-de-France, France » et « Paris (75) » donnent `paris`.
    premier_segment = ville.split(",")[0]
    mots = [m for m in _mots(premier_segment) if not re.fullmatch(r"\d+(?:e|er|eme)?", m)]
    return " ".join(mots)


def cle_floue(entreprise: str, titre: str, ville: str) -> tuple[str, str, str] | None:
    """Clé floue normalisée ; `None` sans entreprise ou sans titre (trop peu pour comparer)."""
    e, t = normaliser_entreprise(entreprise), normaliser_titre(titre)
    if not e or not t:
        return None
    return e, t, normaliser_ville(ville)


def dedupliquer(
    candidat: Candidat,
    offres: Iterable[OffreConnue],
    *,
    fenetre: timedelta = FENETRE_PAR_DEFAUT,
    confirmer: Confirmeur | None = None,
) -> Correspondance | None:
    """Trouve l'Offre canonique dont le candidat est une Apparition, ou `None`."""
    offres = list(offres)

    if candidat.cle_ats:
        for offre in offres:
            if offre.cle_ats == candidat.cle_ats:
                return Correspondance(offre.id, Niveau.ATS)

    if candidat.cle_source:
        for offre in offres:
            if candidat.cle_source in offre.cles_source:
                return Correspondance(offre.id, Niveau.SOURCE)

    cle = cle_floue(candidat.entreprise, candidat.titre, candidat.ville)
    if cle is None:
        return None
    for offre in offres:
        if cle_floue(offre.entreprise, offre.titre, offre.ville) != cle:
            continue
        if abs(candidat.vue_le - offre.derniere_vue_le) > fenetre:
            continue
        if confirmer is not None and not confirmer(candidat, offre):
            continue
        return Correspondance(offre.id, Niveau.FLOUE)
    return None
