"""La liste « pas d'expérience » du `CLAUDE.md` du Dépôt emploi."""

import re

from assistant_emploi.texte import normaliser_pour_comparaison

_TITRE = re.compile(r"^#+\s*pas d['’]exp[ée]rience\b", re.IGNORECASE)
_TITRE_QUELCONQUE = re.compile(r"^#+\s")
_PUCE = re.compile(r"^\s*[-*]\s+(.*\S)\s*$")
_PUCE_EN_GRAS = re.compile(
    r"^\s*[-*]\s+\*\*\s*pas d['’]exp[ée]rience\b[^*]*?\*\*\s*:?\s*(?P<termes>.*)$",
    re.IGNORECASE,
)
_FIN_DE_PHRASE = re.compile(r"\.(?:\s|$)")


def termes_pas_d_experience(claude_md: str) -> list[str]:
    """La liste « pas d'expérience » du `CLAUDE.md`, vide si elle est introuvable.

    Deux formes : une puce `- **Pas d'expérience (…)** : a, b, c. Phrase explicative.` à
    n'importe quel niveau de titre (les termes vont jusqu'à la fin de la première phrase), ou
    une section « Pas d'expérience » à raison d'un terme par puce.
    """
    lignes = claude_md.splitlines()
    for i, ligne in enumerate(lignes):
        if puce := _PUCE_EN_GRAS.match(ligne):
            suite = []
            for suivante in lignes[i + 1 :]:
                if not suivante.strip() or not suivante[0].isspace():
                    break
                suite.append(suivante.strip())
            return _termes_de_la_phrase(" ".join([puce["termes"], *suite]))
    return _termes_de_la_section(claude_md)


def _termes_de_la_phrase(texte: str) -> list[str]:
    fin = _FIN_DE_PHRASE.search(texte)
    liste = texte[: fin.start()] if fin else texte
    return [t for terme in liste.split(",") if (t := terme.strip().strip("*").strip())]


def _termes_de_la_section(claude_md: str) -> list[str]:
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


def termes_presents(termes_recherches: list[str], texte: str) -> list[str]:
    """Les termes présents dans `texte` comme mots entiers, accents et casse ignorés."""
    normalise = normaliser_pour_comparaison(texte)
    return [
        terme
        for terme in termes_recherches
        if re.search(rf"(?<!\w){re.escape(normaliser_pour_comparaison(terme))}(?!\w)", normalise)
    ]
