"""Lire un `annonce.md` de Candidature passée pour en faire une Offre à labelliser à l'aveugle.

Ces annonces portent parfois l'avis de Théo (« Points forts », « Manques à préparer »…) : il
ne doit jamais arriver dans le texte de l'Offre ni dans le golden set. Les rubriques connues sont
coupées ; si un marqueur d'appréciation reste, l'annonce est refusée pour un nettoyage à la main.
"""

import re
import unicodedata
from datetime import date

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
