"""Détection grossière de la langue (français ou anglais) par mots-outils, sans LLM."""

import re

from assistant_emploi.redaction.modeles import Langue
from assistant_emploi.texte import sans_accents_minuscules

_MOTS_FR = (
    "le la les un une des du de et est sont je j nous vous votre vos mon ma mes pour dans sur "
    "avec que qui au aux ce cette ces en par pas plus ou comme mais ai a ont etre serais "
    "serait pendant sera chez notre vos leur leurs il elle on"
)
_FR = frozenset(_MOTS_FR.split())
_MOTS_EN = (
    "the a an and is are i we you your my our for in on with that which to of by not more or "
    "as but have has be would will at this these it they their from was were been what how "
    "who into about"
)
_EN = frozenset(_MOTS_EN.split())
_MOTS_MINIMUM = 4
"""Sous ce nombre de mots-outils reconnus, la langue n'est pas décidée."""


def detecter_langue(texte: str) -> Langue | None:
    mots = re.findall(r"[a-z]+", sans_accents_minuscules(texte.replace("’", "'")))
    fr = sum(m in _FR for m in mots)
    en = sum(m in _EN for m in mots)
    if max(fr, en) < _MOTS_MINIMUM or fr == en:
        return None
    return "fr" if fr > en else "en"
