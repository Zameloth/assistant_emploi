"""Normalisation de texte partagée : comparer sans tenir compte des accents ni de la casse."""

import unicodedata


def sans_accents_minuscules(texte: str) -> str:
    """Décompose en NFKD, ne garde que l'ASCII, passe en minuscules."""
    return unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode().lower()
