"""Lire un `annonce.md` de Candidature passée pour en faire une Offre à labelliser à l'aveugle.

Ces annonces portent parfois l'avis de l'utilisateur (« Points forts », « Manques à préparer »…) :
il ne doit jamais arriver dans le texte de l'Offre ni dans le golden set. Les rubriques connues sont
coupées ; si un marqueur d'appréciation reste, l'annonce est refusée pour un nettoyage à la main.
"""

import re
import unicodedata
from datetime import date

from assistant_emploi.texte import sans_accents_minuscules

_TITRES_D_APPRECIATION = {
    "fort",
    "point fort",
    "points forts",
    "manque",
    "manques",
    "manques a preparer",
    "point d'attention",
    "points d'attention",
    "pas de lettre de motivation",
}
_TITRE = re.compile(r"^(?P<niveau>#+)\s*(?P<titre>.+?)\s*#*\s*$")
_RUBRIQUE_EN_LIGNE = re.compile(r"^\s*(?:[-*]\s+)?\**(?P<titre>[^:*\n]+?)\**\s*:")
_MARQUEUR = re.compile(
    r"^\W*(?:points?\s+(?:forts?|d.attention|d.accroche)|manques?|fort|pas de lettre)\b"
    r"|\bà préparer\b|\bmon avis\b",
    re.IGNORECASE | re.MULTILINE,
)
_LIEU = re.compile(r"^\**Lieu\**\s*:\s*(?P<lieu>[^,\n]+)", re.MULTILINE)
_DATE_DU_DOSSIER = re.compile(r"_(\d{4}-\d{2}-\d{2})$")


def _normaliser(titre: str) -> str:
    sans_accents = unicodedata.normalize("NFKD", titre).encode("ascii", "ignore").decode()
    return sans_accents.lower().replace("’", "'").strip(" *_`:")


def couper_les_appreciations(texte: str) -> str:
    """Le texte sans les rubriques d'appréciation connues : un titre `#` jusqu'au titre suivant
    de même niveau ou plus haut (ou la fin), ou une ligne « Titre : … » jusqu'à la ligne vide."""
    gardees: list[str] = []
    niveau_coupe: int | None = None
    en_ligne = False
    for ligne in texte.splitlines():
        titre = _TITRE.match(ligne)
        if titre and niveau_coupe is not None and len(titre["niveau"]) <= niveau_coupe:
            niveau_coupe = None
        if en_ligne and (not ligne.strip() or titre):
            en_ligne = False
        if titre and niveau_coupe is None and not en_ligne:
            if _normaliser(titre["titre"]) in _TITRES_D_APPRECIATION:
                niveau_coupe = len(titre["niveau"])
        elif niveau_coupe is None and not en_ligne:
            en_ligne_ = _RUBRIQUE_EN_LIGNE.match(ligne)
            if en_ligne_ and _normaliser(en_ligne_["titre"]) in _TITRES_D_APPRECIATION:
                en_ligne = True
        if niveau_coupe is None and not en_ligne:
            gardees.append(ligne)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(gardees)).strip() + "\n"


def marqueur_restant(texte: str) -> str | None:
    """Le premier marqueur d'appréciation que le texte contient encore, s'il y en a un."""
    trouve = _MARQUEUR.search(texte)
    return trouve.group().strip() if trouve else None


def lieu_de(texte: str) -> str | None:
    """Le lieu de la ligne « Lieu : … » de l'annonce, ou `None` si elle n'en a pas."""
    trouve = _LIEU.search(texte)
    return trouve["lieu"].strip() if trouve else None


def date_du_dossier(dossier: str) -> date | None:
    """La date en suffixe du nom d'un dossier de Candidature (`Entreprise_2026-10-14`)."""
    trouve = _DATE_DU_DOSSIER.search(dossier)
    return date.fromisoformat(trouve[1]) if trouve else None


def sans_date_du_dossier(dossier: str) -> str:
    """Le nom d'un dossier de Candidature sans son suffixe de date (`Entreprise`)."""
    return _DATE_DU_DOSSIER.sub("", dossier)


_PRECISION = re.compile(r"\s*\([^)]*\)")
"""Une précision entre parenthèses : « (cabinet) », « (Paris 9e, 42-46 k€) »."""


def sans_precision(texte: str) -> str:
    """Le texte sans ses précisions entre parenthèses."""
    return _PRECISION.sub("", texte).strip()


def cle_de_nom(nom: str) -> str:
    """Un nom d'entreprise ou de dossier réduit à ses lettres et chiffres, sans précision entre
    parenthèses : `Atelier Nébulon (cabinet)` et `atelier_nebulon` se rejoignent."""
    return re.sub(r"[^a-z0-9]", "", sans_accents_minuscules(sans_precision(nom)))


_PREMIER_TITRE = re.compile(r"^#\s+(?P<titre>.+?)\s*$", re.MULTILINE)
_SEPARATEUR_DE_TITRE = re.compile(r"\s+[—–]\s+|\s*:\s+")
"""Entre l'entreprise et l'intitulé : un tiret cadratin ou demi-cadratin, ou deux-points. Un
simple trait d'union reste dans l'intitulé (« Data Engineer - Big Data »)."""


def intitule_de(texte: str, entreprise: str) -> str | None:
    """L'intitulé du premier titre de l'annonce, dans un ordre ou l'autre (`# Entreprise —
    Intitulé (détails)`, `# Entreprise : Intitulé`, `# Intitulé — Entreprise`). Les précisions
    entre parenthèses sont retirées avant tout ; un séparateur dont un côté est exactement
    l'entreprise l'emporte sur un côté qui la contient. `None` sans titre, si le titre ne nomme
    que l'entreprise, ou s'il reste une parenthèse."""
    trouve = _PREMIER_TITRE.search(texte)
    if trouve is None:
        return None
    titre, cle = sans_precision(trouve["titre"]), cle_de_nom(entreprise)
    coupes = [
        (titre[: s.start()].strip(), titre[s.end() :].strip())
        for s in _SEPARATEUR_DE_TITRE.finditer(titre)
    ]
    intitule = next(
        (
            reste
            for exactement in (True, False)
            for avant, apres in coupes
            for nom, reste in ((avant, apres), (apres, avant))
            if _nomme(nom, cle, exactement=exactement)
        ),
        titre,
    )
    if not intitule or "(" in intitule or ")" in intitule or _nomme(intitule, cle):
        return None
    return intitule


def _nomme(segment: str, cle: str, *, exactement: bool = False) -> bool:
    """Le segment de titre désigne l'entreprise : même clé, ou (sauf `exactement`) l'une
    contient l'autre."""
    segment_ = cle_de_nom(segment)
    if not (segment_ and cle):
        return False
    return segment_ == cle if exactement else (segment_ in cle or cle in segment_)


_SOURCE = re.compile(r"^[*_]*Source[*_]*\s*:\s*[*_]*\s*(?P<source>.+)$", re.MULTILINE)
_FIN_DE_SOURCE = re.compile(r"[,;(]|\.\s|\.$|\s+[—–-]\s+")
"""Ce qui suit la Source sur sa ligne : « , publiée le … », « (alerte) », « . Candidature… »."""


def source_de(texte: str) -> str | None:
    """La Source de la ligne « Source : … » de l'annonce (deux-points dans le gras ou hors du
    gras), sans ce qui la suit sur la ligne ; `None` sans cette ligne, ou si ce qu'elle donne
    n'est pas un nom de site."""
    trouve = _SOURCE.search(texte)
    if trouve is None:
        return None
    source = _FIN_DE_SOURCE.split(trouve["source"], maxsplit=1)[0].strip(" *_")
    return source if _ressemble_a_un_site(source) else None


_MOTS_DE_PHRASE = {"le", "la", "les", "de", "du", "des", "depuis", "par", "via", "au", "aux", "sur"}


def _ressemble_a_un_site(source: str) -> bool:
    """Un nom de site (« HelloWork », « Welcome to the Jungle »), pas une provenance (« annonce
    collée le 3 mars 2026 ») : ni chiffre, au plus quatre mots, aucun mot de liaison français.
    `collecte` n'a pas de liste des Sources connues à laquelle se rapprocher."""
    mots = sans_accents_minuscules(source).split()
    return (
        bool(mots)
        and not any(c.isdigit() for c in source)
        and len(mots) <= 4
        and not _MOTS_DE_PHRASE & set(mots)
    )
