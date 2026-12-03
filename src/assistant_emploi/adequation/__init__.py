"""Critères éliminatoires, Pré-tri, Adéquation complète et score."""

from assistant_emploi.adequation.citations import citations_introuvables
from assistant_emploi.adequation.criteres import (
    ChampsOffre,
    Contrat,
    Elimination,
    evaluer_criteres_eliminatoires,
)
from assistant_emploi.adequation.score import (
    Appreciation,
    Note,
    Verdict,
    calculer_score,
    drapeau_incoherence,
    noter_contrat,
    noter_langue,
)

__all__ = [
    "Appreciation",
    "ChampsOffre",
    "Contrat",
    "Elimination",
    "Note",
    "Verdict",
    "calculer_score",
    "citations_introuvables",
    "drapeau_incoherence",
    "evaluer_criteres_eliminatoires",
    "noter_contrat",
    "noter_langue",
]
