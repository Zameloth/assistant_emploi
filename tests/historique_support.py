"""Un Dépôt emploi distant dont l'historique est daté : le persona, puis des commits à des jours
choisis (pour la date du premier commit des dossiers de Candidature)."""

import datetime as dt
import os
import shutil
import subprocess
from pathlib import Path

from assistant_emploi.depot.service import IDENTITE_GIT

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"


def git(dossier: Path, *arguments: str, jour: dt.date | None = None) -> str:
    env = {**os.environ, **IDENTITE_GIT}
    if jour is not None:
        horodatage = f"{jour.isoformat()}T12:00:00+02:00"
        env |= {"GIT_AUTHOR_DATE": horodatage, "GIT_COMMITTER_DATE": horodatage}
    return subprocess.run(
        ["git", *arguments], cwd=dossier, check=True, capture_output=True, text=True, env=env
    ).stdout


def depot_historique(tmp_path: Path, commits: list[tuple[dt.date, dict[str, str]]]) -> Path:
    """Un Dépôt distant (nu) : le persona, puis un commit daté par entrée de `commits` (chemin
    relatif → contenu)."""
    arbre = tmp_path / "arbre"
    shutil.copytree(PERSONA, arbre)
    git(arbre, "init", "--initial-branch=main")
    git(arbre, "add", "--all")
    git(arbre, "commit", "--message", "Dépôt initial", jour=dt.date(2026, 1, 5))
    for jour, fichiers in commits:
        for chemin, contenu in fichiers.items():
            (arbre / chemin).parent.mkdir(parents=True, exist_ok=True)
            (arbre / chemin).write_text(contenu, encoding="utf-8")
        git(arbre, "add", "--all")
        git(arbre, "commit", "--message", "Candidature", jour=jour)
    distant = tmp_path / "distant.git"
    git(tmp_path, "clone", "--bare", str(arbre), str(distant))
    return distant
