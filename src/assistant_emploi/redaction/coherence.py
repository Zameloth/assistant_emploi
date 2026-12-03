"""Comparaison floue d'un nom d'entreprise ou d'un intitulé de poste avec ceux de l'Offre."""

import re
from difflib import SequenceMatcher

from assistant_emploi.redaction.latex import texte_brut
from assistant_emploi.texte import sans_accents_minuscules

_PARENTHESES = re.compile(r"\([^)]*\)")
_FORMES_JURIDIQUES = frozenset({"sas", "sasu", "sa", "sarl", "inc", "ltd", "gmbh"})
_SIMILARITE_MOT = 0.85
"""Deux mots proches (« ingénieur », « ingénieure ») comptent comme identiques."""


def similarite(attendu: str, ecrit: str) -> float:
    """Coefficient de Dice sur les mots, de 0 à 1 ; les accents, la casse, les mentions
    entre parenthèses comme « (H/F) » et les formes juridiques sont ignorés."""
    a, b = _mots(attendu), _mots(ecrit)
    if not a or not b:
        return 0.0
    restants = list(b)
    communs = 0
    for mot in a:
        proche = next((m for m in restants if _mots_proches(mot, m)), None)
        if proche is not None:
            restants.remove(proche)
            communs += 1
    return 2 * communs / (len(a) + len(b))


def _mots(texte: str) -> list[str]:
    nettoye = sans_accents_minuscules(_PARENTHESES.sub(" ", texte_brut(texte)))
    return [m for m in re.findall(r"[a-z0-9]+", nettoye) if m not in _FORMES_JURIDIQUES]


def _mots_proches(a: str, b: str) -> bool:
    return a == b or SequenceMatcher(None, a, b).ratio() >= _SIMILARITE_MOT
