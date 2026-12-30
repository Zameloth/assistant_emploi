"""Les brouillons du Dossier de candidature : la Variante CV et la lettre d'une Candidature « en
préparation », écrites dans le clone sans commit (#8, #58). Les conventions de nommage du Dépôt
emploi vivent ici, et nulle part ailleurs.

Un brouillon est un fichier non suivi par git : les écritures du service Dépôt ne commitent que
les chemins qu'elles désignent et remettent les fichiers suivis à la tête (`git reset --hard`),
qui laisse les fichiers non suivis en place. Sa première ligne nomme sa Candidature : deux
Candidatures en préparation chez la même entreprise ont chacune le leur (`cv_fr_lumen.tex`,
`cv_fr_lumen_2.tex`), et un fichier suivi de même nom (une lettre validée) n'est jamais écrasé.

Le texte écrit vient d'un agent : il est validé à l'écriture (liste blanche des macros, aucune
commande qui lit, écrit ou recode un fichier), puis de nouveau à la compilation.
"""

import re
import unicodedata
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from assistant_emploi.depot.compilation import REPERTOIRES
from assistant_emploi.depot.fichiers import Brouillon, ContenuCv, LettreValidee, TemplateLettre
from assistant_emploi.depot.port import EcritureRefusee
from assistant_emploi.texte import Langue, retirer_commentaires_latex

INFIXE_DE_LANGUE: dict[Langue, str] = {"fr": "fr", "en": "eng"}
"""Comment le Dépôt écrit chaque langue dans ses noms de fichiers : `fr_content.tex`,
`eng_content_ml.tex`, `cv_eng_<entreprise>.tex`. La seule table de langues du Dépôt."""

TEMPLATES_LETTRE = ("template_v2", "template")
"""Le template de lettre retenu : le premier présent dans `lettre_motivation/`."""

LETTRES_D_EXEMPLE = frozenset({"lettre_exemple.tex"})
"""Des lettres de démonstration du template, commitées mais jamais envoyées : ce ne sont pas des
lettres validées, et elles ne servent pas d'exemples de style."""

TEMPLATES_CV = frozenset({"cv/cv_main.tex"})
"""Le template du CV, que chaque Variante CV charge : ce n'en est pas une."""

MACROS_LETTRE = frozenset(
    {"motivation", "entreprise", "poste", "recruteur", "formuleappel", "dateenvoi"}
)
"""Les macros que l'agent écrit toujours dans une lettre (#8)."""
MACROS_LETTRE_JUSTIFIEES = frozenset({"accroche", "valeur", "conclusion"})
"""Les paragraphes du template que l'agent ne surcharge qu'avec une justification (#8)."""
MACROS_CV = frozenset({"contentfile", "jobtitle", "cvaccroche"})

_COMMANDE_INTERDITE = re.compile(
    r"\\(?:input|include|InputIfFileExists|openin|openout|read|write|immediate|catcode|"
    r"usepackage|RequirePackage|documentclass|def|edef|gdef|xdef|let|csname|"
    r"(?:re|provide)?newcommand|@@input|verbatiminput|lstinputlisting)(?![A-Za-z])"
)
"""Ce qu'une valeur de macro écrite par l'agent n'a aucune raison de contenir."""
_CONTENU = re.compile(r"[A-Za-z0-9_]+")
_HORS_NOM = re.compile(r"[^a-z0-9]+")
_RANG = re.compile(r"_\d+$")
_ENTETE = re.compile(
    r"^% (?:Brouillon de la Candidature (?P<brouillon>\S+), non commité"
    r"|Candidature (?P<prete>\S+), prête le \d{4}-\d{2}-\d{2})\.$"
)


def entete(dossier: str) -> str:
    return f"% Brouillon de la Candidature {dossier}, non commité.\n"


def entete_prete(dossier: str, jour: date) -> str:
    """L'en-tête d'une source commitée à « prête » : elle n'est plus un brouillon, mais reste
    liée à sa Candidature (exemples de style, Variantes CV de base)."""
    return f"% Candidature {dossier}, prête le {jour.isoformat()}.\n"


def sans_entete_de_brouillon(tex: str, dossier: str, jour: date) -> str:
    """La source d'un brouillon, son en-tête remplacé par celui de « prête »."""
    return entete_prete(dossier, jour) + tex.removeprefix(entete(dossier))


def nom_entreprise(entreprise: str) -> str:
    """`Lumen Analytics` devient `lumen_analytics` (ASCII, minuscules, mots reliés par `_`) :
    l'identité d'une entreprise dans les noms de fichiers du Dépôt."""
    ascii_ = unicodedata.normalize("NFKD", entreprise).encode("ascii", "ignore").decode().lower()
    return _HORS_NOM.sub("_", ascii_).strip("_") or "entreprise_inconnue"


def prefixe_contenu(langue: Langue) -> str:
    return f"{INFIXE_DE_LANGUE[langue]}_content"


def langue_du_contenu(nom: str) -> Langue | None:
    """La langue d'un fichier de contenu (`fr_content`, `eng_content_ml`…), ou `None`."""
    for langue in INFIXE_DE_LANGUE:
        prefixe = prefixe_contenu(langue)
        if nom == prefixe or nom.startswith(f"{prefixe}_"):
            return langue
    return None


def contenus_cv(racine: Path) -> list[ContenuCv]:
    repertoire = racine / REPERTOIRES["cv"]
    contenus = []
    for fichier in sorted(repertoire.glob("*_content*.tex")):
        langue = langue_du_contenu(fichier.stem)
        if langue is not None:
            contenus.append(
                ContenuCv(
                    nom=fichier.stem,
                    chemin=fichier.relative_to(racine).as_posix(),
                    langue=langue,
                    tex=fichier.read_text(encoding="utf-8"),
                )
            )
    return contenus


def verifier_contenu(disponibles: Collection[str], contenu: str, langue: Langue) -> None:
    """Le fichier de contenu est parmi ceux de `cv/` (`contenus_cv`), dans la langue de
    l'Offre."""
    if not _CONTENU.fullmatch(contenu):
        raise EcritureRefusee(f"fichier de contenu invalide : {contenu!r} (un nom, sans chemin)")
    if langue_du_contenu(contenu) != langue:
        raise EcritureRefusee(
            f"{contenu} n'est pas un fichier de contenu en {langue} : attendu "
            f"{prefixe_contenu(langue)}…"
        )
    if contenu not in disponibles:
        raise EcritureRefusee(f"fichier de contenu absent du Dépôt : cv/{contenu}.tex")


def template_lettre(racine: Path) -> TemplateLettre:
    """Le template de lettre du Dépôt : `template_v2`, sinon `template`.

    Sa langue se lit dans son nom (`template_eng…` serait anglais) : les templates actuels sont
    français, le template anglais sera créé quand le besoin se présentera (#8).
    """
    repertoire = racine / REPERTOIRES["lettre"]
    for nom in TEMPLATES_LETTRE:
        fichier = repertoire / f"{nom}.tex"
        if fichier.is_file():
            source = retirer_commentaires_latex(fichier.read_text(encoding="utf-8"))
            return TemplateLettre(
                nom=nom,
                langue="en" if f"_{INFIXE_DE_LANGUE['en']}" in nom else "fr",
                lit_conclusion=re.search(r"\\conclusion(?![A-Za-z])", source) is not None,
            )
    raise EcritureRefusee(f"aucun template de lettre dans {REPERTOIRES['lettre']}/")


def source_variante_cv(dossier: str, contenu: str, jobtitle: str, cvaccroche: str) -> str:
    macros = {"contentfile": contenu, "jobtitle": jobtitle, "cvaccroche": cvaccroche}
    return entete(dossier) + _definitions(macros, MACROS_CV) + "\\input{cv_main}\n"


def source_lettre(dossier: str, macros: Mapping[str, str], template: str) -> str:
    autorisees = MACROS_LETTRE | MACROS_LETTRE_JUSTIFIEES
    return entete(dossier) + _definitions(macros, autorisees) + f"\\input{{{template}}}\n"


def entreprise_de_lettre(chemin: str) -> str:
    """L'entreprise d'une lettre d'après son nom : `lettre_lumen_analytics_2.tex` donne
    `lumen_analytics` (identité de `nom_entreprise`)."""
    return _RANG.sub("", Path(chemin).stem.removeprefix("lettre_"))


def candidature_de(tex: str) -> str | None:
    """La Candidature dont une source est le brouillon (sa première ligne), ou `None`."""
    premiere = tex.split("\n", 1)[0]
    trouve = _ENTETE.match(premiere)
    return (trouve["brouillon"] or trouve["prete"]) if trouve else None


def lettre_validee(racine: Path, chemin: str, date) -> LettreValidee:
    tex = (racine / chemin).read_text(encoding="utf-8")
    return LettreValidee(
        chemin=chemin,
        tex=tex,
        date=date,
        entreprise=entreprise_de_lettre(chemin),
        candidature=candidature_de(tex),
    )


@dataclass(frozen=True)
class EmplacementsDeBrouillons:
    """Où vivent les brouillons d'une Candidature dans le clone.

    `est_suivi` dit si un chemin relatif est suivi par git : un fichier suivi n'est jamais un
    brouillon, même s'il en porte l'en-tête.
    """

    racine: Path
    dossier: str
    entreprise: str
    est_suivi: Callable[[str], bool]

    def variante_cv(self, langue: Langue) -> tuple[str | None, str]:
        infixe = INFIXE_DE_LANGUE[langue]
        return self._chercher(f"{REPERTOIRES['cv']}/cv_{infixe}_{nom_entreprise(self.entreprise)}")

    def lettre(self) -> tuple[str | None, str]:
        return self._chercher(f"{REPERTOIRES['lettre']}/lettre_{nom_entreprise(self.entreprise)}")

    def ecrire(self, chemin: str, source: str) -> str:
        (self.racine / chemin).write_text(source, encoding="utf-8")
        return chemin

    def lire(self, chemin: str) -> Brouillon:
        pdf = Path(chemin).with_suffix(".pdf").as_posix()
        return Brouillon(
            chemin=chemin,
            tex=(self.racine / chemin).read_text(encoding="utf-8"),
            pdf=pdf if (self.racine / pdf).is_file() else None,
        )

    def pdf(self, chemin: str) -> Path:
        return (self.racine / chemin).with_suffix(".pdf")

    def _chercher(self, base: str) -> tuple[str | None, str]:
        """Le brouillon existant de la Candidature parmi `base.tex`, `base_2.tex`…, et le chemin
        où l'écrire : lui-même, ou le premier chemin libre."""
        for chemin in _chemins_possibles(base):
            fichier = self.racine / chemin
            if not fichier.exists():
                return None, chemin
            if not self.est_suivi(chemin) and _appartient(fichier, self.dossier):
                return chemin, chemin
        raise AssertionError("inatteignable")


def _chemins_possibles(base: str) -> Iterator[str]:
    yield f"{base}.tex"
    rang = 2
    while True:
        yield f"{base}_{rang}.tex"
        rang += 1


def _appartient(fichier: Path, dossier: str) -> bool:
    with fichier.open(encoding="utf-8", errors="replace") as lu:
        return lu.readline() == entete(dossier)


def _definitions(macros: Mapping[str, str], autorisees: frozenset[str]) -> str:
    lignes = []
    for nom, valeur in macros.items():
        if nom not in autorisees:
            raise EcritureRefusee(
                f"macro \\{nom} refusée : seules {', '.join(sorted(autorisees))} sont permises"
            )
        if refus := refus_de_valeur(valeur):
            raise EcritureRefusee(f"\\{nom} : {refus}")
        if interdite := _COMMANDE_INTERDITE.search(valeur):
            raise EcritureRefusee(
                f"\\{nom} : {interdite.group()} refusé, une valeur ne lit ni n'écrit aucun fichier"
            )
        lignes.append(f"\\def\\{nom}{{{valeur.strip()}}}\n")
    return "".join(lignes)


def refus_de_valeur(valeur: str) -> str | None:
    """Pourquoi cette valeur de macro ne s'écrit pas, ou `None` : elle doit se relire telle
    quelle d'un `\\def` (`macros_de`). Un `%` non échappé commente la fin de la ligne, accolade
    fermante comprise ; une barre oblique finale échappe l'accolade fermante : dans les deux
    cas la définition avalerait la suite du fichier."""
    from assistant_emploi.redaction.latex import macros_de  # redaction importe le Dépôt

    valeur = valeur.strip()
    if not accolades_equilibrees(valeur):
        return "accolades non équilibrées"
    if macros_de(f"\\def\\x{{{valeur}}}\n").get("x") != valeur:
        return "écrire \\% pour un pour cent, et pas de barre oblique finale"
    return None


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
