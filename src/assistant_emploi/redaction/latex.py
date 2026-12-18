"""Lecture des macros qu'un fichier généré par l'agent définit (`\\def`, `\\newcommand`…)."""

import re
from dataclasses import dataclass

from assistant_emploi.texte import retirer_commentaires_latex

_DEFINITION = re.compile(
    r"\\(?:def|let)\s*\\(?P<def>[A-Za-z@]+)"
    r"|\\(?:(?:re)?newcommand|providecommand)\*?\s*\{?\s*\\(?P<cmd>[A-Za-z@]+)\s*\}?"
)
_ARGUMENTS = re.compile(r"(?:\s*\[[^\]]*\])*")


@dataclass(frozen=True)
class Macro:
    nom: str
    valeur: str


@dataclass(frozen=True)
class SourceAnalysee:
    macros: list[Macro]
    reste: str
    """Ce qui n'est ni commentaire ni définition de macro (normalement le seul `\\input`)."""


def analyser_source(source: str) -> SourceAnalysee:
    texte = retirer_commentaires_latex(source)
    macros: list[Macro] = []
    reste: list[str] = []
    position = 0
    while (debut := _DEFINITION.search(texte, position)) is not None:
        reste.append(texte[position : debut.start()])
        nom = debut.group("def") or debut.group("cmd")
        corps_debut = _ARGUMENTS.match(texte, debut.end()).end()
        corps, fin = _corps_entre_accolades(texte, corps_debut)
        macros.append(Macro(nom, corps))
        position = fin
    reste.append(texte[position:])
    return SourceAnalysee(macros, "".join(reste).strip())


def macros_de(source: str) -> dict[str, str]:
    """Les macros définies par une source, par nom : la dernière définition l'emporte."""
    return {m.nom: m.valeur for m in analyser_source(source).macros}


def _corps_entre_accolades(texte: str, debut: int) -> tuple[str, int]:
    debut = _sauter_espaces(texte, debut)
    if debut >= len(texte) or texte[debut] != "{":
        return "", debut
    profondeur = 0
    i = debut
    while i < len(texte):
        c = texte[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            profondeur += 1
        elif c == "}":
            profondeur -= 1
            if profondeur == 0:
                return texte[debut + 1 : i], i + 1
        i += 1
    return texte[debut + 1 :], len(texte)


def _sauter_espaces(texte: str, i: int) -> int:
    while i < len(texte) and texte[i].isspace():
        i += 1
    return i


_CARACTERE_ECHAPPE = re.compile(r"\\([%&$#_])")


def texte_brut(valeur: str) -> str:
    """Le texte lisible d'une valeur de macro : sans commandes, accolades ni `~`, et les
    caractères échappés (`\\%`, `\\&`, `\\$`, `\\#`, `\\_`) rendus à eux-mêmes."""
    sans_echappements = _CARACTERE_ECHAPPE.sub(r"\1", valeur)
    sans_commandes = re.sub(r"\\[A-Za-z]+\*?|\\[,;:! ]", " ", sans_echappements)
    return " ".join(sans_commandes.replace("~", " ").replace("{", "").replace("}", "").split())


def remplacer_macro(source: str, nom: str, valeur: str) -> str | None:
    """La source dont la seule définition de `\\nom` porte désormais `valeur`, le reste intact
    (commentaires et mise en page compris) ; `None` si la macro n'y est pas définie une seule
    fois, hors commentaires."""
    texte = _masquer_commentaires(source)
    trouvees = [d for d in _DEFINITION.finditer(texte) if (d.group("def") or d.group("cmd")) == nom]
    if len(trouvees) != 1:
        return None
    debut = _sauter_espaces(texte, _ARGUMENTS.match(texte, trouvees[0].end()).end())
    if debut >= len(texte) or texte[debut] != "{":
        return None
    _, fin = _corps_entre_accolades(texte, debut)
    return f"{source[:debut]}{{{valeur}}}{source[fin:]}"


_COMMENTAIRE = re.compile(r"((?:^|[^\\])(?:\\\\)*)(%[^\n]*)")


def _masquer_commentaires(source: str) -> str:
    """La source dont les commentaires sont remplacés par des espaces : mêmes positions."""
    return _COMMENTAIRE.sub(lambda m: m.group(1) + " " * len(m.group(2)), source)
