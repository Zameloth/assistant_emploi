"""Compilation LaTeX de la lettre et de la Variante CV, dans un dossier temporaire : le Dépôt
emploi n'est jamais modifié."""

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from assistant_emploi.redaction.config import ConfigVerification
from assistant_emploi.redaction.rapport import Document

_DOSSIERS = {"lettre": "lettre_motivation", "cv": "cv"}
_NOM = "_verification"
_PAGES = re.compile(r"Output written on .*? \((\d+) pages?")
_ERREUR = re.compile(r"^!.*(?:\n.*){0,2}", re.MULTILINE)
"""L'erreur TeX et les deux lignes qui la situent (`l.12 ...`)."""


@dataclass(frozen=True)
class ResultatCompilation:
    document: Document
    reussie: bool
    pages: int | None = None
    erreur: str | None = None


def tex_disponible() -> bool:
    return shutil.which("latexmk") is not None


def compiler_documents(
    depot: Path, sources: dict[Document, str], config: ConfigVerification
) -> list[ResultatCompilation]:
    with tempfile.TemporaryDirectory(prefix="verification-redaction-") as racine:
        copie = Path(racine) / "depot"
        for dossier in _DOSSIERS.values():
            shutil.copytree(depot / dossier, copie / dossier)
        return [_compiler(copie, document, source, config) for document, source in sources.items()]


def _compiler(
    copie: Path, document: Document, source: str, config: ConfigVerification
) -> ResultatCompilation:
    dossier = copie / _DOSSIERS[document]
    fichier = dossier / f"{_NOM}.tex"
    fichier.write_text(source, encoding="utf-8")
    texinputs = os.pathsep.join([*map(str, config.chemins_tex), os.environ.get("TEXINPUTS", "")])
    try:
        resultat = subprocess.run(
            ["latexmk", "-pdf", "-cd", "-interaction=nonstopmode", "-halt-on-error", str(fichier)],
            capture_output=True,
            text=True,
            timeout=config.delai_compilation,
            env={**os.environ, "TEXINPUTS": texinputs},
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return ResultatCompilation(document, False, erreur="délai de compilation dépassé")
    journal = _lire(dossier / f"{_NOM}.log")
    if resultat.returncode != 0:
        erreur = _ERREUR.search(journal) or _ERREUR.search(resultat.stdout)
        return ResultatCompilation(
            document, False, erreur=erreur.group().strip() if erreur else resultat.stdout[-300:]
        )
    pages = _PAGES.search(journal)
    return ResultatCompilation(document, True, pages=int(pages.group(1)) if pages else None)


def _lire(chemin: Path) -> str:
    return chemin.read_text(encoding="utf-8", errors="replace") if chemin.is_file() else ""
