"""Score d'Adéquation sur 0–100, calculé par le code et non par le LLM."""

from collections.abc import Mapping
from typing import Literal

from assistant_emploi.depot.fichiers import Attentes, Poids

Appreciation = Literal["colle", "inconnu", "coince"]
"""Le jugement d'un Critère pondéré."""

Verdict = Literal["postuler", "postuler_sous_condition", "passer"]
"""La conclusion de l'Adéquation (GLOSSARY.md)."""

SCORE_MINIMAL_POSTULER = 50.0
"""Sous ce score, un Verdict « postuler » est incohérent."""

_VALEUR: dict[Appreciation, float] = {"colle": 1.0, "inconnu": 0.5, "coince": 0.0}


def calculer_score(appreciations: Mapping[str, Appreciation], poids: Poids) -> float:
    """Moyenne des appréciations pondérée par `attentes.yaml`, normalisée sur 0–100.

    Un Critère pondéré non évalué compte comme « inconnu ».
    """
    connus = type(poids).model_fields
    if inconnus := sorted(set(appreciations) - set(connus)):
        raise ValueError(f"Critères pondérés inconnus : {', '.join(inconnus)}")
    total = sum(getattr(poids, nom) for nom in connus)
    obtenu = sum(getattr(poids, nom) * _VALEUR[appreciations.get(nom, "inconnu")] for nom in connus)
    return obtenu / total * 100


def drapeau_incoherence(verdict: Verdict, score: float, attentes: Attentes) -> bool:
    """Vrai si le Verdict contredit le score : « postuler » sous 50, ou « passer » dès le seuil
    de l'Alerte immédiate. Un Verdict conditionnel est toujours cohérent.
    """
    if verdict == "postuler":
        return score < SCORE_MINIMAL_POSTULER
    if verdict == "passer":
        return score >= attentes.seuil_alerte_immediate
    return False
