"""Critères éliminatoires, Pré-tri, Adéquation complète et score."""

from assistant_emploi.adequation.citations import citations_introuvables
from assistant_emploi.adequation.criteres import (
    ChampsOffre,
    Elimination,
    evaluer_criteres_eliminatoires,
)
from assistant_emploi.adequation.score import (
    Appreciation,
    Verdict,
    calculer_score,
    drapeau_incoherence,
)

__all__ = [
    "Appreciation",
    "ChampsOffre",
    "Elimination",
    "Verdict",
    "calculer_score",
    "citations_introuvables",
    "drapeau_incoherence",
    "evaluer_criteres_eliminatoires",
]
