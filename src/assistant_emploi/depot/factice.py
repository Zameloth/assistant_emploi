"""Adaptateur factice du port `Depot` : un dossier (le persona) monté dans un dépôt git temporaire.

Le persona sert de Dépôt emploi distant (dépôt nu) ; le service Dépôt réel en tient le clone.
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from assistant_emploi.depot.compilation import ConfigCompilation
from assistant_emploi.depot.service import IDENTITE_GIT, ServiceDepot


def _git(dossier: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", *arguments],
        cwd=dossier,
        check=True,
        capture_output=True,
        env={**os.environ, **IDENTITE_GIT},
    )


def creer_depot_distant(source: Path, distant: Path) -> Path:
    """Crée en `distant` un dépôt nu dont la branche `main` contient `source` en un commit."""
    with tempfile.TemporaryDirectory() as travail:
        arbre = Path(travail) / "arbre"
        shutil.copytree(source, arbre)
        _git(arbre, "init", "--initial-branch=main")
        _git(arbre, "add", "--all")
        _git(arbre, "commit", "--message", "Dépôt initial")
        _git(arbre.parent, "clone", "--bare", str(arbre), str(distant))
    return distant


def depot_factice(
    source: Path, dossier: Path, compilation: ConfigCompilation | None = None
) -> ServiceDepot:
    """Le service Dépôt sur un clone de `source`, poussée dans un dépôt nu sous `dossier`."""
    distant = creer_depot_distant(source, dossier / "distant.git")
    return ServiceDepot.ouvrir(dossier / "clone", distant, compilation=compilation)
