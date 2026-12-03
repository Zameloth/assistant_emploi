"""La liste « pas d'expérience » du `CLAUDE.md` du Dépôt emploi."""

import re

from assistant_emploi.texte import sans_accents_minuscules

_TITRE = re.compile(r"^#+\s*pas d['’]exp[ée]rience\b", re.IGNORECASE)
_TITRE_QUELCONQUE = re.compile(r"^#+\s")
_PUCE = re.compile(r"^\s*[-*]\s+(.*\S)\s*$")


def termes_pas_d_experience(claude_md: str) -> list[str]:
    """Les puces de la section « Pas d'expérience » ; vide si la section n'existe pas."""
    termes: list[str] = []
    dans_la_section = False
    for ligne in claude_md.splitlines():
        if _TITRE.match(ligne):
            dans_la_section = True
        elif _TITRE_QUELCONQUE.match(ligne):
            dans_la_section = False
        elif dans_la_section and (puce := _PUCE.match(ligne)):
            termes.append(puce.group(1))
    return termes


def termes_presents(terme_recherches: list[str], texte: str) -> list[str]:
    """Les termes présents dans `texte` comme mots entiers, accents et casse ignorés."""
    normalise = _normaliser(texte)
    return [
        terme
        for terme in terme_recherches
        if re.search(rf"(?<!\w){re.escape(_normaliser(terme))}(?!\w)", normalise)
    ]


def _normaliser(texte: str) -> str:
    return sans_accents_minuscules(texte.replace("’", "'"))
