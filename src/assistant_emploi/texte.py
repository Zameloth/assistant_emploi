"""Normalisation de texte partagée : comparer sans tenir compte des accents ni de la casse."""

import re
import unicodedata
from typing import Literal


def sans_accents_minuscules(texte: str) -> str:
    """Décompose en NFKD, ne garde que l'ASCII, passe en minuscules."""
    return unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode().lower()


def normaliser_pour_comparaison(texte: str) -> str:
    """Apostrophes typographiques ramenées à `'`, puis sans accents et en minuscules."""
    return sans_accents_minuscules(texte.replace("’", "'"))


def retirer_commentaires_latex(source: str) -> str:
    """Retire les commentaires `%` d'une source LaTeX.

    Un pourcent précédé d'un nombre impair d'antislashs est littéral (`\\%`) ; précédé d'un
    nombre pair (`\\\\%`, un saut de ligne), il ouvre un commentaire.
    """
    return _COMMENTAIRE_LATEX.sub(r"\1", source)


_COMMENTAIRE_LATEX = re.compile(r"((?:^|[^\\])(?:\\\\)*)%[^\n]*")

Langue = Literal["fr", "en"]

NOMS_DE_LANGUE: dict[Langue, str] = {"fr": "français", "en": "anglais"}
"""Le nom d'une langue tel qu'il s'écrit dans les messages et les prompts."""


_MOTS_FR = {
    "le", "la", "les", "des", "une", "un", "et", "de", "du", "pour", "avec", "vous", "nous",
    "dans", "est", "sur", "au", "aux", "en", "notre", "votre", "poste", "équipe", "ce", "ces",
    "que", "qui", "pas", "plus", "ou", "où", "sont", "être",
}  # fmt: skip
_MOTS_EN = {
    "the", "and", "of", "to", "for", "with", "you", "we", "our", "in", "is", "are", "will",
    "an", "your", "team", "role", "experience", "this", "that", "who", "have", "be", "on", "or",
}  # fmt: skip
_ELISION_FR = re.compile(r"\b(?:l|d|qu|n|j|c|m|t|s)['’]\w", re.IGNORECASE)


def detecter_langue(texte: str) -> Langue | None:
    """`fr` ou `en` d'après les mots courants ; `None` si le texte ne tranche pas."""
    minuscules = texte.lower()
    mots = re.findall(r"[a-zà-ÿ]+", minuscules)
    fr = sum(m in _MOTS_FR for m in mots) + len(_ELISION_FR.findall(minuscules))
    en = sum(m in _MOTS_EN for m in mots)
    if fr == en or max(fr, en) < 2:
        return None
    return "fr" if fr > en else "en"
