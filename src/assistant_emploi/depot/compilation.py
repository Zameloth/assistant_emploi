"""Compilation LaTeX de la lettre et de la Variante CV, par le service Dépôt seul (ADR 0001).

Le texte compilé est écrit par un agent : il n'est jamais fiable. Chaque compilation tourne dans
une copie temporaire des répertoires du clone, sans shell-escape, sans lecture hors du
répertoire (`openin_any=p`), sans fichier `latexmkrc`, sous un délai qui tue tout le groupe de
processus.
"""

import contextlib
import os
import re
import shutil
import signal
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from assistant_emploi.texte import retirer_commentaires_latex

DocumentCompile = Literal["lettre", "cv"]

REPERTOIRES: dict[DocumentCompile, str] = {"lettre": "lettre_motivation", "cv": "cv"}
"""Le répertoire du Dépôt emploi où vit chaque document, avec son template."""
TITRES_DES_PDF: dict[DocumentCompile, str] = {"lettre": "Lettre de motivation", "cv": "CV"}
"""Le titre de chaque PDF envoyé, dans son nom de fichier (`CV <nom>.pdf`)."""
LIBELLES: dict[DocumentCompile, str] = {"lettre": "la lettre", "cv": "le CV"}
"""Chaque document nommé dans un message en français."""


def nom_de_pdf(document: DocumentCompile, nom: str | None) -> str:
    """`CV Camille Martin.pdf`, `Lettre de motivation Camille Martin.pdf` : les noms des PDF
    envoyés jusqu'ici, copiés dans le dossier de la Candidature à « prête » ; sans nom dans
    `profil.tex`, le titre seul."""
    titre = TITRES_DES_PDF[document]
    return f"{titre} {nom}.pdf" if nom else f"{titre}.pdf"


def document_du_pdf(nom_de_fichier: str) -> DocumentCompile | None:
    """Le document dont `nom_de_fichier` est le PDF copié à « prête » (`CV <nom>.pdf`,
    `Lettre de motivation <nom>.pdf`, ou le titre seul), quel que soit le nom : celui de
    `profil.tex` a pu changer depuis."""
    for document, titre in TITRES_DES_PDF.items():
        if nom_de_fichier == f"{titre}.pdf" or (
            nom_de_fichier.startswith(f"{titre} ") and nom_de_fichier.endswith(".pdf")
        ):
            return document
    return None


_NOM_DU_FICHIER = "_verification"
_PAGES = re.compile(r"Output written on .*? \((\d+) pages?")
_ERREUR = re.compile(r"^!.*(?:\n.*){0,2}", re.MULTILINE)
"""L'erreur TeX et les deux lignes qui la situent (`l.12 ...`)."""
_INPUT_FINAL = re.compile(r"\\input\{([^{}]+)\}\s*\Z")
_LECTURE_DE_FICHIER = re.compile(
    r"\\(?:input|include|openin|read|InputIfFileExists|@@input|verbatiminput|lstinputlisting"
    r"|usepackage|RequirePackage|documentclass)(?![A-Za-z])"
)
"""Ce qu'un texte écrit par l'agent n'a aucune raison de contenir : il lit un fichier ou charge
du code. `openin_any=p` ne l'empêche pas sur le TeX Live testé (une lecture absolue passe)."""
_IGNORES = shutil.ignore_patterns(".git", "*.pdf", "*.aux", "*.log", "*.fls", "*.fdb_latexmk")


class ConfigCompilation(BaseModel):
    chemins_tex: tuple[Path, ...] = ()
    """Répertoires ajoutés à TEXINPUTS (ex. `altacv.cls` quand TeX Live ne l'embarque pas)."""
    delai: float = Field(default=180.0, gt=0)
    """Durée maximale d'une compilation, en secondes."""
    templates_lettre: tuple[str, ...] = ("template", "template_v2")
    templates_cv: tuple[str, ...] = ("cv_main",)
    """Les seuls `\\input` finaux acceptés : un autre fichier n'est jamais compilé."""


class ResultatCompilation(BaseModel):
    document: DocumentCompile
    reussie: bool
    pages: int | None = None
    erreur: str | None = None


def tex_disponible() -> bool:
    return shutil.which("latexmk") is not None


def compiler_documents(
    racine: Path,
    sources: dict[DocumentCompile, str],
    config: ConfigCompilation,
    pdfs: Mapping[DocumentCompile, Path] | None = None,
) -> list[ResultatCompilation]:
    """Compile chaque source dans une copie temporaire de son répertoire ; jamais d'exception :
    toute impossibilité est un résultat en échec, avec sa raison. Le PDF d'une compilation
    réussie est copié vers `pdfs[document]` quand il est demandé."""
    pdfs = pdfs or {}
    try:
        with tempfile.TemporaryDirectory(prefix="compilation-") as travail:
            return [
                _compiler(racine, Path(travail), document, source, config, pdfs.get(document))
                for document, source in sources.items()
            ]
    except OSError as erreur:
        return [ResultatCompilation(document=d, reussie=False, erreur=str(erreur)) for d in sources]


def _compiler(
    racine: Path,
    travail: Path,
    document: DocumentCompile,
    source: str,
    config: ConfigCompilation,
    pdf: Path | None,
) -> ResultatCompilation:
    def echec(erreur: str) -> ResultatCompilation:
        return ResultatCompilation(document=document, reussie=False, erreur=erreur)

    templates = config.templates_lettre if document == "lettre" else config.templates_cv
    if (template := _input_final(source)) not in templates:
        return echec(f"\\input final refusé : {template!r} n'est pas parmi {list(templates)}")
    if interdit := _LECTURE_DE_FICHIER.search(_sans_input_final(source)):
        return echec(f"{interdit.group()} refusé : le texte ne peut lire aucun fichier")
    origine = racine / REPERTOIRES[document]
    if not origine.is_dir():
        return echec(f"répertoire {REPERTOIRES[document]}/ introuvable dans le Dépôt")
    try:
        copie = travail / document
        shutil.copytree(origine, copie, ignore=_IGNORES)
        fichier = copie / f"{_NOM_DU_FICHIER}.tex"
        fichier.write_text(source, encoding="utf-8")
        resultat = _lancer(document, fichier, config)
        if resultat.reussie and pdf is not None:
            shutil.copyfile(fichier.with_suffix(".pdf"), pdf)
        return resultat
    except OSError as erreur:
        return echec(f"compilation impossible : {erreur}")


def _sans_input_final(source: str) -> str:
    return _INPUT_FINAL.sub("", retirer_commentaires_latex(source).rstrip())


def _input_final(source: str) -> str | None:
    trouve = _INPUT_FINAL.search(retirer_commentaires_latex(source).rstrip())
    return trouve.group(1) if trouve else None


def _lancer(
    document: DocumentCompile, fichier: Path, config: ConfigCompilation
) -> ResultatCompilation:
    texinputs = os.pathsep.join([*map(str, config.chemins_tex), os.environ.get("TEXINPUTS", "")])
    processus = subprocess.Popen(
        [
            "latexmk",
            "-pdf",
            "-norc",
            "-cd",
            "-interaction=nonstopmode",
            "-halt-on-error",
            "-pdflatex=pdflatex -no-shell-escape %O %S",
            str(fichier),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env={
            **os.environ,
            "TEXINPUTS": texinputs,
            "openin_any": "p",
            "openout_any": "p",
            "shell_escape": "f",
        },
        start_new_session=True,
    )
    try:
        sortie, _ = processus.communicate(timeout=config.delai)
    except subprocess.TimeoutExpired:
        _tuer_le_groupe(processus)
        processus.communicate()
        return ResultatCompilation(document=document, reussie=False, erreur="délai dépassé")
    journal = _lire(fichier.with_suffix(".log"))
    if processus.returncode != 0:
        erreur = _ERREUR.search(journal) or _ERREUR.search(sortie)
        return ResultatCompilation(
            document=document,
            reussie=False,
            erreur=erreur.group().strip() if erreur else sortie[-300:],
        )
    pages = _PAGES.search(journal)
    return ResultatCompilation(
        document=document, reussie=True, pages=int(pages.group(1)) if pages else None
    )


def _tuer_le_groupe(processus: subprocess.Popen[str]) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(processus.pid, signal.SIGKILL)


def _lire(chemin: Path) -> str:
    return chemin.read_text(encoding="utf-8", errors="replace") if chemin.is_file() else ""
