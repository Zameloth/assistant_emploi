"""Texte brut d'une annonce : HTML en texte, langue, télétravail, contrat."""

import re
from html import unescape
from html.parser import HTMLParser

from assistant_emploi.collecte.ats.modele import Langue, Teletravail

_BLOCS = {"p", "div", "br", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section"}


class _Extracteur(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.morceaux: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "li":
            self.morceaux.append("\n- ")
        elif tag in _BLOCS:
            self.morceaux.append("\n")

    def handle_endtag(self, tag):
        if tag in _BLOCS or tag == "li":
            self.morceaux.append("\n")

    def handle_data(self, data):
        self.morceaux.append(data)


def html_en_texte(html: str) -> str:
    extracteur = _Extracteur()
    extracteur.feed(html)
    extracteur.close()
    texte = "".join(extracteur.morceaux).replace("\xa0", " ")
    lignes = [re.sub(r"[ \t]+", " ", ligne).strip() for ligne in texte.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lignes)).strip()


def html_echappe_en_texte(contenu: str) -> str:
    """Greenhouse renvoie son HTML échappé (`&lt;p&gt;`) : on le déséchappe d'abord."""
    return html_en_texte(unescape(contenu))


_MOTS_FR = {
    "le",
    "la",
    "les",
    "des",
    "une",
    "un",
    "et",
    "de",
    "du",
    "pour",
    "avec",
    "vous",
    "nous",
    "dans",
    "est",
    "sur",
    "au",
    "aux",
    "en",
    "notre",
    "votre",
    "poste",
    "équipe",
}
_MOTS_EN = {
    "the",
    "and",
    "of",
    "to",
    "for",
    "with",
    "you",
    "we",
    "our",
    "in",
    "is",
    "are",
    "will",
    "a",
    "an",
    "your",
    "team",
    "role",
    "experience",
}


def detecter_langue(texte: str) -> Langue | None:
    """`fr` ou `en` d'après les mots courants ; `None` si le texte ne tranche pas."""
    mots = re.findall(r"[a-zà-ÿ']+", texte.lower())
    fr = sum(m in _MOTS_FR for m in mots)
    en = sum(m in _MOTS_EN for m in mots)
    if fr == en:
        return None
    return "fr" if fr > en else "en"


_HYBRIDE = re.compile(
    r"hybrid|hybride|télétravail partiel"
    r"|\d jours? (?:par semaine )?(?:de |en |à )?(?:distance|remote|télétravail)"
)
_COMPLET = re.compile(
    r"\bremote\b|télétravail (?:complet|total)|full remote|100 ?% ?(?:remote|télétravail)"
    r"|à distance"
)
_SUR_SITE = re.compile(r"on-?site|sur site|présentiel")


def deduire_teletravail(*morceaux: str | None) -> Teletravail | None:
    """Télétravail d'après les textes libres (lieu, annonce) ; `None` s'ils n'en parlent pas."""
    texte = " ".join(m for m in morceaux if m).lower()
    if _HYBRIDE.search(texte):
        return "hybride"
    if _COMPLET.search(texte):
        return "complet"
    if _SUR_SITE.search(texte):
        return "sur_site"
    return None


def normaliser_contrat(libelle: str | None) -> str | None:
    """Contrat canonique (`CDI`, `CDD`, `stage`, `alternance`, `freelance`) ou libellé brut."""
    if not libelle or not libelle.strip():
        return None
    minuscules = libelle.strip().lower()
    for motif, canonique in (
        (r"\bcdi\b|permanent", "CDI"),
        (r"\bcdd\b|fixed[- ]term|temporary|\btemp\b", "CDD"),
        (r"intern|stage|stagiaire", "stage"),
        (r"alternan|apprenti|apprentice", "alternance"),
        (r"full[-_ ]?time|temps plein", "temps plein"),
        (r"part[-_ ]?time|temps partiel", "temps partiel"),
        (r"freelance|contractor|indépendant|independent", "freelance"),
    ):
        if re.search(motif, minuscules):
            return canonique
    return libelle.strip()
