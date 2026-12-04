"""Les brouillons du Dossier de candidature : la Variante CV et la lettre d'une Candidature « en
préparation », écrites dans le clone sans commit (#8, #58).

Un brouillon est un fichier non suivi par git : les écritures du service Dépôt ne commitent que
les chemins qu'elles désignent et remettent les fichiers suivis à la tête (`git reset --hard`),
qui laisse les fichiers non suivis en place. Sa première ligne nomme sa Candidature : deux
Candidatures en préparation chez la même entreprise ont chacune le leur (`cv_fr_lumen.tex`,
`cv_fr_lumen_2.tex`), et un fichier suivi de même nom (une lettre validée) n'est jamais écrasé.
"""

import re
import unicodedata
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

from assistant_emploi.depot.compilation import REPERTOIRES
from assistant_emploi.depot.fichiers import Brouillon
from assistant_emploi.depot.port import EcritureRefusee

PREFIXE_CONTENU = {"fr": "fr_content", "eng": "eng_content"}
"""La langue d'une Variante CV (`cv_<langue>_…`) selon son fichier de contenu de base."""

LANGUE_DU_FICHIER = {"fr": "fr", "eng": "en"}
"""La langue (celle de l'Offre) d'après le préfixe des fichiers du CV."""

TEMPLATES_LETTRE = ("template_v2", "template")
"""Le template de lettre retenu : le premier présent dans `lettre_motivation/`."""

_NOM_DE_MACRO = re.compile(r"[A-Za-z]+")
_HORS_NOM = re.compile(r"[^a-z0-9]+")


def entete(dossier: str) -> str:
    return f"% Brouillon de la Candidature {dossier}, non commité.\n"


def nom_entreprise(entreprise: str) -> str:
    """`Lumen Analytics` devient `lumen_analytics` (ASCII, minuscules, mots reliés par `_`)."""
    ascii_ = unicodedata.normalize("NFKD", entreprise).encode("ascii", "ignore").decode().lower()
    return _HORS_NOM.sub("_", ascii_).strip("_") or "entreprise"


def source_variante_cv(dossier: str, contenu: str, jobtitle: str, cvaccroche: str) -> str:
    macros = {"contentfile": contenu, "jobtitle": jobtitle, "cvaccroche": cvaccroche}
    return entete(dossier) + _definitions(macros) + "\\input{cv_main}\n"


def source_lettre(dossier: str, macros: Mapping[str, str], template: str) -> str:
    return entete(dossier) + _definitions(macros) + f"\\input{{{template}}}\n"


def template_lettre(racine: Path) -> str:
    """Le template de lettre du Dépôt : `template_v2`, sinon `template`."""
    repertoire = racine / REPERTOIRES["lettre"]
    for template in TEMPLATES_LETTRE:
        if (repertoire / f"{template}.tex").is_file():
            return template
    raise EcritureRefusee(f"aucun template de lettre dans {REPERTOIRES['lettre']}/")


def langue_du_contenu(contenu: str) -> str:
    """`fr` ou `eng` d'après le fichier de contenu (`fr_content`, `eng_content_ml`…)."""
    for langue, prefixe in PREFIXE_CONTENU.items():
        if contenu == prefixe or contenu.startswith(f"{prefixe}_"):
            return langue
    raise EcritureRefusee(
        f"fichier de contenu inconnu : {contenu!r} (attendu : fr_content… ou eng_content…)"
    )


def chemins_possibles(base: str) -> Iterator[str]:
    """`base.tex`, puis `base_2.tex`, `base_3.tex`…"""
    yield f"{base}.tex"
    rang = 2
    while True:
        yield f"{base}_{rang}.tex"
        rang += 1


def chemin_libre(racine: Path, dossier: str, base: str, suivi: Callable[[str], bool]) -> str:
    """Le brouillon existant de la Candidature, ou le premier chemin libre."""
    for chemin in chemins_possibles(base):
        fichier = racine / chemin
        if not fichier.exists():
            return chemin
        if not suivi(chemin) and _appartient(fichier, dossier):
            return chemin
    raise AssertionError("inatteignable")


def chemin_existant(
    racine: Path, dossier: str, base: str, suivi: Callable[[str], bool]
) -> str | None:
    """Le brouillon de la Candidature parmi `base*.tex`, ou `None`."""
    for chemin in chemins_possibles(base):
        fichier = racine / chemin
        if not fichier.exists():
            return None
        if not suivi(chemin) and _appartient(fichier, dossier):
            return chemin
    return None


def lire_brouillon(racine: Path, chemin: str) -> Brouillon:
    pdf = Path(chemin).with_suffix(".pdf").as_posix()
    return Brouillon(
        chemin=chemin,
        tex=(racine / chemin).read_text(encoding="utf-8"),
        pdf=pdf if (racine / pdf).is_file() else None,
    )


def base_variante_cv(langue: str, entreprise: str) -> str:
    return f"{REPERTOIRES['cv']}/cv_{langue}_{nom_entreprise(entreprise)}"


def base_lettre(entreprise: str) -> str:
    return f"{REPERTOIRES['lettre']}/lettre_{nom_entreprise(entreprise)}"


def _appartient(fichier: Path, dossier: str) -> bool:
    with fichier.open(encoding="utf-8", errors="replace") as lu:
        return lu.readline() == entete(dossier)


def _definitions(macros: Mapping[str, str]) -> str:
    lignes = []
    for nom, valeur in macros.items():
        if not _NOM_DE_MACRO.fullmatch(nom):
            raise EcritureRefusee(f"nom de macro invalide : {nom!r}")
        if not accolades_equilibrees(valeur):
            raise EcritureRefusee(f"\\{nom} : accolades non équilibrées")
        lignes.append(f"\\def\\{nom}{{{valeur.strip()}}}\n")
    return "".join(lignes)


def accolades_equilibrees(valeur: str) -> bool:
    profondeur = 0
    i = 0
    while i < len(valeur):
        caractere = valeur[i]
        if caractere == "\\":
            i += 2
            continue
        if caractere == "{":
            profondeur += 1
        elif caractere == "}":
            profondeur -= 1
            if profondeur < 0:
                return False
        i += 1
    return profondeur == 0
