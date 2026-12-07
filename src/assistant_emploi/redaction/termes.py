"""La liste « pas d'expérience » du `CLAUDE.md` du Dépôt emploi."""

import re
from dataclasses import dataclass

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


@dataclass(frozen=True)
class OccurrenceTerme:
    """Une occurrence d'un terme dans un texte, et si une négation la précède dans sa
    proposition (voir `occurrences_de_termes`)."""

    terme: str
    nie: bool


_FRONTIERE_DE_PROPOSITION = re.compile(
    r"[.!?;:,()\n]"
    r"|(?<!\w)(?:mais|et|ou|car|donc|or|puis|que|qui|dont|"
    r"but|and|because|while|whilst|although|though|yet|so|then|whereas|since|which|who|that)(?!\w)"
)
_AUTRE_MOT_NIE = r"(?!\s+(?:seulement|uniquement|que|only|just|merely)(?!\w))"
_NEGATION = re.compile(
    r"(?<!\w)(?:ne|n')[^,]*?(?<!\w)(?:pas|jamais|plus|rien|aucun|aucune|nullement)(?!\w)"
    + _AUTRE_MOT_NIE
    + r"|(?<!\w)(?:jamais|sans|aucun|aucune|ni|never|without|no|cannot|"
    r"not|pas\s+encore|pas\s+d(?:e|'))(?!\w)" + _AUTRE_MOT_NIE + r"|n't(?!\w)"
)


def occurrences_de_termes(termes_recherches: list[str], texte: str) -> list[OccurrenceTerme]:
    """Chaque occurrence d'un terme dans `texte` (mots entiers, accents et casse ignorés), dans
    l'ordre du texte, marquée `nie` ou non.

    Règle de la négation honnête, volontairement simple et sans LLM : une occurrence est niée
    quand, dans sa proposition, une marque de négation (« ne … pas/jamais/plus/rien », « n' …
    pas », « jamais », « pas encore », « pas de/d' », « sans », « aucun(e) », « ni », « not »,
    « n't », « never », « no », « without ») la précède. Une proposition va d'une ponctuation
    forte, d'une virgule, d'une parenthèse ou d'une conjonction de coordination ou de
    subordination (« mais », « et », « car », « que », « but », « and », « which »…) à la
    suivante. « pas seulement », « not only » et leurs proches ne comptent pas comme une
    négation du terme.

    En cas de doute, l'occurrence n'est pas niée : c'est le côté sûr, elle fait échouer la
    vérification. Une négation qui porte sur un autre mot de la même proposition que le terme
    (« je ne suis pas un expert Spark ») est tolérée à tort ; elle reste visible comme
    avertissement en Relecture. Les énumérations (« je n'ai jamais utilisé Kubernetes et
    Spark ») échouent pour tous les termes après la conjonction.
    """
    normalise = normaliser_pour_comparaison(texte)
    debuts = [0, *(m.end() for m in _FRONTIERE_DE_PROPOSITION.finditer(normalise))]
    trouvees: list[tuple[int, OccurrenceTerme]] = []
    for terme in termes_recherches:
        motif = rf"(?<!\w){re.escape(normaliser_pour_comparaison(terme))}(?!\w)"
        for m in re.finditer(motif, normalise):
            debut = max(d for d in debuts if d <= m.start())
            avant = normalise[debut : m.start()]
            trouvees.append((m.start(), OccurrenceTerme(terme, bool(_NEGATION.search(avant)))))
    return [occurrence for _, occurrence in sorted(trouvees, key=lambda t: t[0])]
