"""La liste « pas d'expérience » du `CLAUDE.md` du Dépôt emploi."""

import re
from bisect import bisect_right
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
    """Une occurrence d'un terme dans un texte, si elle est niée, la phrase qui la contient
    telle qu'elle est écrite, et son rang parmi les occurrences du texte (voir
    `occurrences_de_termes`)."""

    terme: str
    nie: bool
    phrase: str
    rang: int


_DEBUT_DE_PROPOSITION = re.compile(r"[.!?;:,()\n]|(?<!\w)(?:mais|et|but|and)(?!\w)")
"""Ce qui ouvre une proposition. Pas une subordonnée (« que », « qui », « that »…) : « il est
faux de dire que je n'ai jamais utilisé X » doit rester une seule proposition, et échouer."""
_FIN_DE_PROPOSITION = re.compile(r"[.!?;,()\n]|(?<!\w)(?:mais|et|ou|ni|but|and|or|nor)(?!\w)")
"""Ce qui ferme la proposition après le terme. Pas « que », « as », « that »… : « jamais utilisé X
que pour… » et « not used X as much as… » ne sont pas neutres, ils doivent échouer."""
_FIN_DE_PHRASE = re.compile(r"[.!?\n]")
_ARTICLE = r"(?:\s+(?:la|le|les|l'|du|des|de|d'|the|a|an))?"
_VERBE_FR = (
    r"(?:utilise|travaille(?:\s+(?:avec|sur|en))?|pratique|deploye(?:\s+(?:sur|avec))?|manipule|"
    r"mis\s+en\s+(?:oeuvre|place)|eu\s+l'occasion\s+(?:de|d')\s*"
    r"(?:travailler\s+(?:avec|sur)|utiliser|pratiquer))"
)
_EXPERIENCE_FR = (
    r"(?:experience|pratique|connaissance)s?(?:\s+(?:professionnelles?|pratiques?|directes?))?"
    r"\s+(?:en|avec|de|du|des|d'|sur)"
)
_EXPERIENCE_EN = (
    r"(?:(?:prior|professional|hands-on|practical|direct)\s+)*experience\s+"
    r"(?:with|in|of|using)"
)
_VERBE_EN = (
    r"(?:used|worked\s+(?:with|on)|deployed(?:\s+(?:on|to|with))?|practi[cs]ed|touched|"
    r"had\s+the\s+(?:chance|opportunity)\s+to\s+(?:use|work\s+with)|"
    rf"had(?:\s+any)?\s+{_EXPERIENCE_EN})"
)
_TOURNURES_DE_NEGATION = [
    rf"(?:je\s+)?n'ai\s+(?:pas|jamais|encore\s+jamais)(?:\s+encore|\s+jamais)?\s+{_VERBE_FR}",
    rf"(?:je\s+)?n'ai\s+(?:pas|jamais|encore\s+jamais)(?:\s+encore)?\s+"
    rf"(?:d'|de\s+|aucune\s+)?{_EXPERIENCE_FR}",
    rf"(?:je\s+)?n'ai\s+aucune\s+{_EXPERIENCE_FR}",
    r"(?:je\s+)?ne\s+(?:connais|maitrise|pratique)\s+pas(?:\s+encore)?",
    rf"(?:(?:aucune|sans)\s+|pas\s+d'|pas\s+de\s+){_EXPERIENCE_FR}",
    rf"i(?:\s+have|'ve)?\s+(?:not|never|n't)(?:\s+yet)?\s+{_VERBE_EN}",
    rf"i\s+haven't(?:\s+yet)?\s+{_VERBE_EN}",
    rf"i(?:\s+have|'ve)\s+no\s+{_EXPERIENCE_EN}",
    rf"i\s+(?:do\s+not|don't)\s+(?:know|have(?:\s+any)?\s+{_EXPERIENCE_EN})",
    rf"(?:no|without(?:\s+any)?)\s+{_EXPERIENCE_EN}",
]
_AVANT_LE_TERME = re.compile(rf"^\s*(?:{'|'.join(_TOURNURES_DE_NEGATION)}){_ARTICLE}\s*$")
_COMPLEMENT_NEUTRE = (
    r"(?:yet|so\s+far|to\s+date|professionally|in\s+production|myself|personally|directly|"
    r"in\s+a\s+(?:professional\s+(?:setting|context)|project)|a\s+ce\s+jour|encore|"
    r"pour\s+l'instant|professionnellement|en\s+production|directement|moi-meme|"
    r"personnellement|dans\s+un\s+projet|en\s+projet|en\s+contexte\s+professionnel|"
    r"dans\s+un\s+cadre\s+professionnel)"
)
_APRES_LE_TERME = re.compile(rf"^\s*(?:{_COMPLEMENT_NEUTRE}\s*)*$")


def _normaliser_avec_positions(texte: str) -> tuple[str, list[int]]:
    """Le texte normalisé, et pour chacun de ses caractères sa position dans `texte` : la
    normalisation retire des caractères, les indices ne se correspondent plus."""
    caracteres, positions = [], []
    for i, caractere in enumerate(texte):
        normalise = normaliser_pour_comparaison(caractere)
        caracteres.append(normalise)
        positions.extend([i] * len(normalise))
    return "".join(caracteres), positions


def _position_dans(texte: str, positions: list[int], indice: int) -> int:
    return positions[indice] if indice < len(positions) else len(texte)


def occurrences_de_termes(termes_recherches: list[str], texte: str) -> list[OccurrenceTerme]:
    """Chaque occurrence d'un terme dans `texte` (mots entiers, accents et casse ignorés), dans
    l'ordre du texte, marquée `nie` ou non.

    Règle de la négation honnête : une liste blanche, déterministe et sans LLM. Une occurrence
    est niée seulement si les deux conditions tiennent dans sa proposition :

    - tout ce qui va du début de la proposition au terme est une tournure de négation
      d'expérience connue : « je n'ai pas/jamais (encore) utilisé/travaillé avec/pratiqué/
      déployé… », « je n'ai pas d'/aucune expérience en/de/avec », « je ne connais/maîtrise pas
      (encore) », « aucune/sans expérience de… », « I have not/haven't/never (yet) used/worked
      with… », « I have no (prior) experience with/in », « I don't have (any) experience
      with », « no experience with/in » ;
    - ce qui suit le terme jusqu'à la fin de la proposition est vide ou un ou plusieurs
      compléments neutres (« yet », « so far », « à ce jour », « pour l'instant », « en
      production », « directement », « myself », « dans un projet »…).

    Une proposition commence après une ponctuation forte, une virgule, une parenthèse, ou
    « mais », « et », « but », « and ». Après le terme, elle ne s'arrête qu'à la ponctuation
    (hors « : ») et à « mais », « et », « ou », « ni », « but », « and », « or », « nor » :
    « que », « as », « that »… ne la ferment pas, donc « jamais utilisé X que pour… » ou « not
    used X as much as… » échouent. Toute autre construction n'est pas niée : une négation
    d'un autre mot (« je ne suis pas un expert X »), une énumération (« jamais utilisé X ni Y »),
    « sans X » ou « pas seulement X » échouent, comme tout ce qui n'est pas reconnu.
    Le « : » ne ferme pas la proposition après le terme (« no experience with X: I have years of
    it » échoue). Chaque occurrence porte la phrase entière qui la contient (jusqu'à `. ! ?` ou
    un saut de ligne, parenthèses comprises) et son rang parmi les occurrences du texte : de quoi
    montrer à l'utilisateur ce qu'il approuve et lier son geste au texte exact.

    Limite connue : une contradiction dans une autre proposition de la phrase (« je n'ai pas
    d'expérience en X, j'en ai la maîtrise complète ») n'est pas détectée ; l'avertissement
    exige un geste de l'utilisateur, qui voit la phrase entière.
    En cas de doute, l'occurrence n'est pas niée : c'est le côté sûr, elle fait échouer la
    vérification.
    """
    normalise, positions = _normaliser_avec_positions(texte)
    debuts = [0, *(m.end() for m in _DEBUT_DE_PROPOSITION.finditer(normalise))]
    fins_de_phrase = [m.end() for m in _FIN_DE_PHRASE.finditer(normalise)]
    trouvees: list[tuple[int, str, bool]] = []
    for terme in termes_recherches:
        motif = rf"(?<!\w){re.escape(normaliser_pour_comparaison(terme))}(?!\w)"
        for m in re.finditer(motif, normalise):
            debut = debuts[bisect_right(debuts, m.start()) - 1]
            fin = _FIN_DE_PROPOSITION.search(normalise, m.end())
            apres = normalise[m.end() : fin.start() if fin else len(normalise)]
            nie = bool(
                _AVANT_LE_TERME.match(normalise[debut : m.start()]) and _APRES_LE_TERME.match(apres)
            )
            trouvees.append((m.start(), terme, nie))
    occurrences = []
    for rang, (debut, terme, nie) in enumerate(sorted(trouvees)):
        avant = bisect_right(fins_de_phrase, debut) - 1
        debut_de_phrase = fins_de_phrase[avant] if avant >= 0 else 0
        apres = bisect_right(fins_de_phrase, debut)
        fin_de_phrase = fins_de_phrase[apres] if apres < len(fins_de_phrase) else len(normalise)
        phrase = texte[
            _position_dans(texte, positions, debut_de_phrase) : _position_dans(
                texte, positions, fin_de_phrase
            )
        ].strip()
        occurrences.append(OccurrenceTerme(terme, nie, phrase, rang))
    return occurrences
