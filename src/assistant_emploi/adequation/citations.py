"""Vérification des citations d'une Adéquation : une correspondance de chaînes, sans LLM."""

from collections.abc import Iterable


def citations_introuvables(citations: Iterable[str], texte: str) -> list[str]:
    """Les citations absentes du texte de l'Offre, espaces normalisés, casse respectée."""
    texte_normalise = _normaliser_espaces(texte)
    return [c for c in citations if not (n := _normaliser_espaces(c)) or n not in texte_normalise]


def _normaliser_espaces(texte: str) -> str:
    return " ".join(texte.split())
