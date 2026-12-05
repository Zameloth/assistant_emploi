"""La lettre en texte (#62) : ce que le recruteur lit dans le PDF, pour un champ « lettre de
motivation » de formulaire, dérivé de la lettre LaTeX sans LLM.

Le corps du template est rendu de la formule d'appel à la fin du document (l'en-tête, la date
et l'objet sont omis : le formulaire les porte déjà), avec les macros de la lettre, puis celles
du profil, puis les valeurs par défaut du template (`\\providecommand`). Seul le LaTeX des
templates de lettre est compris : conditions `\\ifdefined` et `\\ifx…\\empty`, couleurs, liens,
espacements ; le reste des commandes est retiré, leur texte gardé.
"""

import re
from collections.abc import Mapping

from assistant_emploi.redaction.latex import analyser_source, texte_brut
from assistant_emploi.texte import retirer_commentaires_latex

_CORPS = re.compile(r"\\begin\{document\}(?P<corps>.*?)(?:\\end\{document\}|$)", re.DOTALL)
_CONDITION = re.compile(
    r"\\ifdefined\s*\\(?P<defini>[A-Za-z@]+)|\\ifx\s*\\(?P<vide>[A-Za-z@]+)\s*\\empty"
)
_MOT_CLE = re.compile(r"\\(?:if[A-Za-z]*|else|fi)(?![A-Za-z])")
_MACRO = re.compile(r"\\(?P<nom>[A-Za-z@]+)(?P<vide>\{\})?")
_COMMANDES_SANS_TEXTE = re.compile(
    r"\\(?:vspace|hspace|color|rule|fontsize|setlength|pagestyle)\*?(?:\[[^\]]*\])?"
    r"(?:\{[^{}]*\})+|\\\\(?:\[[^\]]*\])?"
)
_PREMIER_ARGUMENT_OMIS = re.compile(r"\\(?:textcolor|href)\{[^{}]*\}")
_PROFONDEUR_MAX = 8


def lettre_en_texte(lettre_tex: str, template_tex: str, macros_profil: Mapping[str, str]) -> str:
    """Le texte de la lettre, paragraphes séparés par une ligne vide."""
    template = retirer_commentaires_latex(template_tex)
    definitions = {m.nom: m.valeur for m in analyser_source(template).macros}
    definitions |= dict(macros_profil)
    definitions |= {m.nom: m.valeur for m in analyser_source(lettre_tex).macros}
    trouve = _CORPS.search(template)
    corps = trouve["corps"] if trouve else ""
    debut = corps.find("\\formuleappel")
    if debut >= 0:
        corps = corps[corps.rfind("\n", 0, debut) + 1 :]
    rendu = _developper(corps, definitions, _PROFONDEUR_MAX)
    paragraphes = (_paragraphe(p) for p in re.split(r"\n\s*\n", rendu))
    return "\n\n".join(p for p in paragraphes if p)


def _developper(texte: str, definitions: Mapping[str, str], profondeur: int) -> str:
    """Les conditions tranchées, puis chaque macro connue remplacée par sa valeur."""
    texte = _trancher(texte, definitions)
    if profondeur == 0:
        return texte

    def remplacer(trouve: re.Match[str]) -> str:
        valeur = definitions.get(trouve["nom"])
        if valeur is None:
            return trouve.group()
        return _developper(valeur, definitions, profondeur - 1)

    return _MACRO.sub(remplacer, texte)


def _trancher(texte: str, definitions: Mapping[str, str]) -> str:
    """Garde la branche vraie de chaque `\\ifdefined\\x` ou `\\ifx\\x\\empty`, imbrications
    comprises."""
    while (condition := _CONDITION.search(texte)) is not None:
        sinon, fin = _branches(texte, condition.end())
        if condition["defini"]:
            vraie = condition["defini"] in definitions
        else:
            vraie = not definitions.get(condition["vide"], "").strip()
        alors = texte[condition.end() : sinon[0] if sinon else fin[0]]
        autrement = texte[sinon[1] : fin[0]] if sinon else ""
        texte = texte[: condition.start()] + (alors if vraie else autrement) + texte[fin[1] :]
    return texte


def _branches(texte: str, debut: int) -> tuple[tuple[int, int] | None, tuple[int, int]]:
    """Les positions du `\\else` (s'il y en a un) et du `\\fi` de la condition ouverte avant
    `debut`."""
    profondeur = 0
    sinon = None
    for mot in _MOT_CLE.finditer(texte, debut):
        cle = mot.group()
        if cle == "\\fi":
            if profondeur == 0:
                return sinon, (mot.start(), mot.end())
            profondeur -= 1
        elif cle == "\\else":
            if profondeur == 0:
                sinon = (mot.start(), mot.end())
        else:
            profondeur += 1
    return sinon, (len(texte), len(texte))


def _paragraphe(source: str) -> str:
    sans_mise_en_forme = _PREMIER_ARGUMENT_OMIS.sub("", _COMMANDES_SANS_TEXTE.sub(" ", source))
    texte = texte_brut(sans_mise_en_forme).replace("---", "—").replace("--", "–")
    return re.sub(r" ([,.])", r"\1", texte)
