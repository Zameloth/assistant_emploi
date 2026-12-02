"""Vérification des citations d'une Adéquation : une correspondance de chaînes, sans LLM."""

import re
from collections.abc import Iterable

_TYPOGRAPHIE = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"'})
_GUILLEMETS_FRANCAIS = re.compile(r"«\s*|\s*»")


def citations_introuvables(citations: Iterable[str], texte: str) -> list[str]:
    """Les citations absentes du texte de l'Offre.

    Espaces, apostrophes et guillemets typographiques sont normalisés ; la casse est respectée.
    """
    texte_normalise = _normaliser(texte)
    introuvables = []
    for citation in citations:
        citation_normalisee = _normaliser(citation)
        if not citation_normalisee or citation_normalisee not in texte_normalise:
            introuvables.append(citation)
    return introuvables


def _normaliser(texte: str) -> str:
    texte = _GUILLEMETS_FRANCAIS.sub('"', texte.translate(_TYPOGRAPHIE))
    return " ".join(texte.split())
