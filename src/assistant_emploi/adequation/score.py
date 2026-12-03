"""Score d'Adéquation sur 0–100, calculé par le code et non par le LLM."""

from collections.abc import Mapping
from typing import Literal

from assistant_emploi.adequation.criteres import Contrat
from assistant_emploi.collecte.ats.port import Langue
from assistant_emploi.depot.fichiers import Poids

Appreciation = Literal["colle", "inconnu", "coince"]
"""Le jugement d'un Critère pondéré."""

Verdict = Literal["postuler", "postuler_sous_condition", "passer"]
"""La conclusion de l'Adéquation (GLOSSARY.md)."""

SCORE_MINIMAL_POSTULER = 50.0
"""Sous ce score, un Verdict « postuler » est incohérent."""

SCORE_MAXIMAL_PASSER = 70.0
"""À partir de ce score, un Verdict « passer » est incohérent."""

Note = Appreciation | float
"""Une Appréciation, ou une note déjà calculée dans [0, 1]."""

_VALEUR: dict[Appreciation, float] = {"colle": 1.0, "inconnu": 0.5, "coince": 0.0}

_NOTE_CONTRAT: dict[Contrat, float] = {
    "cdi": 1.0,
    "cdd": 0.5,
    "contrat_pro": 0.5,
    "freelance": 0.5,
    "interim": 0.5,
    "autre": 0.5,
    "stage": 0.0,
    "alternance": 0.0,
}


def noter_contrat(contrat: Contrat | None) -> float:
    """Note du Critère pondéré `contrat` : CDI = 1 ; CDD, contrat pro, freelance = 0,5 ;
    inconnu = 0,5 (#6). Stage et alternance, déjà éliminatoires, valent 0.
    """
    return 0.5 if contrat is None else _NOTE_CONTRAT[contrat]


_APPRECIATION_LANGUE: dict[Langue | None, Appreciation] = {
    "fr": "colle",
    "en": "coince",
    None: "inconnu",
}


def noter_langue(langue: Langue | None) -> Appreciation:
    """Appréciation du Critère pondéré `langue` : FR colle, EN coince, inconnue (#6).

    La langue est celle que le code a détectée dans l'Offre, celle qui choisit le Profil.
    """
    return _APPRECIATION_LANGUE[langue]


def _valeur(nom: str, note: Note) -> float:
    if isinstance(note, str):
        return _VALEUR[note]
    if not 0 <= note <= 1:
        raise ValueError(f"note du critère {nom} hors de [0, 1] : {note}")
    return float(note)


def calculer_score(notes: Mapping[str, Note], poids: Poids) -> float:
    """Moyenne des notes pondérée par `attentes.yaml`, normalisée sur 0–100.

    Un Critère pondéré non évalué compte comme « inconnu ».
    """
    connus = dict(poids.items())
    if inconnus := sorted(set(notes) - set(connus)):
        raise ValueError(f"Critères pondérés inconnus : {', '.join(inconnus)}")
    total = sum(connus.values())
    obtenu = sum(p * _valeur(nom, notes.get(nom, "inconnu")) for nom, p in connus.items())
    return obtenu / total * 100


def drapeau_incoherence(verdict: Verdict, score: float) -> bool:
    """Vrai si le Verdict contredit le score : « postuler » sous 50, ou « passer » à 70 ou plus.

    Le seuil de l'Alerte immédiate n'intervient pas : l'évaluation (#9) le recalibre.
    """
    if verdict == "postuler":
        return score < SCORE_MINIMAL_POSTULER
    if verdict == "passer":
        return score >= SCORE_MAXIMAL_PASSER
    return False
