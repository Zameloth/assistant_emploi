"""Déduplication en cascade des Offres : fonction pure, sans accès à la base.

Cascade : ID ATS (`<ats>:<slug>:<id>`), puis ID Source (`linkedin:<id>`, `indeed:<jk>`), puis
URL d'Apparition normalisée, puis clé floue (entreprise + titre + ville normalisés) dans une
fenêtre de temps configurable. La clé floue ne rapproche jamais deux ID différents de la même
Source (deux annonces d'un même ESN au même titre générique, dans la même ville) : elle ne
rapproche que des Sources différentes, ou une Offre sans ID de Source.

Ce garde vaut pour toutes les Sources, Indeed compris (décision de l'utilisateur) : une Offre
republiée sous un nouvel ID (observé chez Indeed, à quelques jours d'écart) devient une seconde
Offre canonique, avec son Adéquation et sa notification. On accepte ces rares doublons plutôt que de
perdre des annonces distinctes au titre générique (HelloWork, France Travail). Quand plusieurs
Offres canoniques partagent la clé floue, la plus ancienne (`id` croissant) qui passe les gardes
l'emporte.

La fenêtre est glissante : elle se mesure depuis la dernière vue de l'Offre canonique, pas
depuis sa création. Une Offre revue en continu reste donc la même Offre.

Dans la clé floue, l'entreprise est comparée sous sa forme compacte, sans espaces (« Lumen
Analytics » = « LumenAnalytics »), après traduction de ses alias : un alias d'Entreprise cible
(`entreprises_cibles.yaml`) vaut son `nom` (« Nébuleuse » → « Nébuleuse Data »), des deux côtés.

Le titre y est comparé sans sa mention de genre : « (x/f/m) », « H/F », et « - M H/F » en entier,
comme l'écrivent des job boards (#151). Un « M » n'en fait partie que seul entre un tiret et cette
mention : « Consultant SAP M H/F » garde le sien. « Ville de Paris » y vaut « Paris »
(de même pour toute « Ville de … »).

Une ville vide d'un côté (ATS multi-sites, alerte sans lieu) ne rapproche que si l'Offre n'a
qu'**un** candidat : une seule Offre connue, passant les gardes, a la même entreprise et le même
titre. Deux candidats ou plus, c'est peut-être le même poste dans deux villes : pas de fusion.
La correspondance exacte (même ville) prime.

La proche banlieue et La Défense ne se rapprochent pas de « Paris » (décision de #111) : une
même entreprise publie souvent le même intitulé à Paris et à La Défense, et une fusion fausse
fait perdre une Offre, quand un doublon ne coûte qu'une ligne de plus au Tri.

Les Offres déjà en base ne sont pas refusionnées quand ces règles changent : elles ne
s'appliquent qu'aux Offres vues ensuite.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum

FENETRE_PAR_DEFAUT = timedelta(days=30)

_FORMES_JURIDIQUES = {"sas", "sasu", "sarl", "sa", "eurl", "inc", "llc", "ltd", "gmbh", "bv"}
_MENTION_GENRE = re.compile(
    # Le « M » isolé de « - M H/F » (job boards), seulement après un tiret entouré d'espaces.
    r"(?:(?<=\s)[-–—]\s+m\s+(?=\(?[hfmdx]\s*/))?"
    r"\(?\b[hfmdx]\s*/\s*[hfmdx](?:\s*/\s*[hfmdx])?\b\)?"
)


class Niveau(StrEnum):
    ATS = "ats"
    SOURCE = "source"
    URL = "url"
    FLOUE = "floue"


@dataclass(frozen=True)
class OffreEntrante:
    """Une Offre qui vient d'être vue, avant rattachement à une Offre canonique."""

    entreprise: str
    titre: str
    vue_le: datetime
    ville: str = ""
    cle_ats: str | None = None
    cle_source: str | None = None
    url: str | None = None  # URL normalisée (`normaliser_url`)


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
    urls: frozenset[str] = field(default_factory=frozenset)  # URLs d'Apparition normalisées


@dataclass(frozen=True)
class Correspondance:
    offre_id: int
    niveau: Niveau


# Point d'extension : confirme (ou infirme) une correspondance floue, par exemple par la
# similarité des descriptions. Par défaut, la clé floue suffit.
Confirmeur = Callable[[OffreEntrante, OffreConnue], bool]


def _sans_accents(texte: str) -> str:
    decompose = unicodedata.normalize("NFKD", texte)
    return "".join(c for c in decompose if not unicodedata.combining(c))


def _mots(texte: str) -> list[str]:
    return re.sub(r"[^a-z0-9]+", " ", _sans_accents(texte).lower()).split()


def normaliser_entreprise(entreprise: str) -> str:
    mots = [m for m in _mots(entreprise) if m not in _FORMES_JURIDIQUES]
    return " ".join(mots)


def compacter_entreprise(entreprise: str) -> str:
    """La forme compacte (sans espaces) de l'entreprise normalisée, celle que compare la clé
    floue. `normaliser_entreprise` garde les espaces : la messagerie cherche le nom mot pour mot
    dans l'objet d'un email."""
    return normaliser_entreprise(entreprise).replace(" ", "")


def table_des_alias(alias: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Les paires (alias, nom de son Entreprise cible), tels qu'écrits dans
    `entreprises_cibles.yaml`, sous forme compacte. Un alias revendiqué par deux entreprises, ou
    qui est le nom d'une autre Entreprise cible, est ignoré."""
    paires = [(compacter_entreprise(a), compacter_entreprise(nom)) for a, nom in alias]
    paires = [(a, nom) for a, nom in paires if a and nom]
    noms = {nom for _, nom in paires}
    table: dict[str, str] = {}
    ambigus: set[str] = set()
    for a, nom in paires:
        if table.setdefault(a, nom) != nom or (a in noms and a != nom):
            ambigus.add(a)
    return {a: nom for a, nom in table.items() if a not in ambigus}


def normaliser_titre(titre: str) -> str:
    sans_genre = _MENTION_GENRE.sub(" ", _sans_accents(titre).lower())
    return " ".join(_mots(sans_genre))


def normaliser_ville(ville: str) -> str:
    # « Paris 9e, Île-de-France, France » et « Paris (75) » donnent `paris`.
    premier_segment = ville.split(",")[0]
    mots = [m for m in _mots(premier_segment) if not re.fullmatch(r"\d+(?:e|er|eme)?", m)]
    if mots[:2] == ["ville", "de"] and len(mots) > 2:
        mots = mots[2:]  # « Ville de Paris »
    return " ".join(mots)


def cle_floue(
    entreprise: str, titre: str, ville: str, table_alias: Mapping[str, str] | None = None
) -> tuple[str, str, str] | None:
    """Clé floue normalisée (entreprise, titre, ville) ; `None` sans entreprise ou sans titre
    (trop peu pour comparer). `table_alias` vient de `table_des_alias`."""
    compacte = compacter_entreprise(entreprise)
    e, t = (table_alias or {}).get(compacte, compacte), normaliser_titre(titre)
    if not e or not t:
        return None
    return e, t, normaliser_ville(ville)


def _source(cle_source: str) -> str:
    return cle_source.split(":", 1)[0]


def _meme_source_autre_id(cle_source: str, cles_source: Iterable[str]) -> bool:
    """L'Offre connue porte déjà un autre ID de la même Source que `cle_source` (l'égalité exacte
    est réglée avant, au niveau Source)."""
    return any(c != cle_source and _source(c) == _source(cle_source) for c in cles_source)


def dedupliquer(
    entrante: OffreEntrante,
    offres: Iterable[OffreConnue],
    *,
    fenetre: timedelta = FENETRE_PAR_DEFAUT,
    confirmer: Confirmeur | None = None,
    alias: Iterable[tuple[str, str]] = (),
) -> Correspondance | None:
    """Trouve l'Offre canonique dont l'Offre entrante est une Apparition, ou `None`.

    `alias` : les paires (alias, nom) des Entreprises cibles (voir le module)."""
    offres = list(offres)

    if entrante.cle_ats:
        for offre in offres:
            if offre.cle_ats == entrante.cle_ats:
                return Correspondance(offre.id, Niveau.ATS)

    if entrante.cle_source:
        for offre in offres:
            if entrante.cle_source in offre.cles_source:
                return Correspondance(offre.id, Niveau.SOURCE)

    if entrante.url:
        for offre in offres:
            if entrante.url in offre.urls:
                return Correspondance(offre.id, Niveau.URL)

    table = table_des_alias(alias)
    cle = cle_floue(entrante.entreprise, entrante.titre, entrante.ville, table)
    if cle is None:
        return None
    candidates: list[tuple[OffreConnue, str]] = []  # même entreprise et même titre, gardes passées
    for offre in offres:
        cle_connue = cle_floue(offre.entreprise, offre.titre, offre.ville, table)
        if cle_connue is None or cle_connue[:2] != cle[:2]:
            continue
        if entrante.cle_ats and offre.cle_ats and entrante.cle_ats != offre.cle_ats:
            continue  # deux postes distincts d'un même ATS
        if entrante.cle_source and _meme_source_autre_id(entrante.cle_source, offre.cles_source):
            continue  # deux annonces distinctes d'une même Source (un titre générique partagé)
        if abs(entrante.vue_le - offre.derniere_vue_le) > fenetre:
            continue
        candidates.append((offre, cle_connue[2]))

    def confirmee(offre: OffreConnue) -> bool:
        return confirmer is None or confirmer(entrante, offre)

    ville = cle[2]
    for offre, ville_connue in candidates:
        if ville_connue == ville and confirmee(offre):
            return Correspondance(offre.id, Niveau.FLOUE)
    if len(candidates) == 1:
        offre, ville_connue = candidates[0]
        if (not ville_connue or not ville) and confirmee(offre):
            return Correspondance(offre.id, Niveau.FLOUE)  # ville vide d'un côté, seul candidat
    return None
