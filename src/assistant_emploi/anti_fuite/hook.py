"""Hook pre-commit : refuse tout diff indexé contenant une entrée de la liste interdite."""

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from assistant_emploi.anti_fuite import liste_interdite

DEPOT_PAR_DEFAUT = "~/Documents/emploi"


def chemin_liste_interdite(env: Mapping[str, str]) -> Path:
    """Chemin de la liste générée, toujours hors du dépôt (jamais commitée)."""
    cache = env.get("ASSISTANT_EMPLOI_CACHE_DIR")
    dossier = Path(cache) if cache else Path.home() / ".cache" / "assistant-emploi"
    return dossier / "liste_interdite.txt"


def _lignes_ajoutees(cwd: Path) -> list[tuple[str, int, str]]:
    diff = subprocess.run(
        ["git", "-c", "core.quotepath=off", "diff", "--cached", "--unified=0", "--no-color"],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout
    resultat: list[tuple[str, int, str]] = []
    fichier, numero = "", 0
    for ligne in diff.splitlines():
        if ligne.startswith("+++ b/"):
            fichier = ligne[6:]
        elif ligne.startswith("@@"):
            numero = int(ligne.split("+")[1].split(" ")[0].split(",")[0])
        elif ligne.startswith("+") and not ligne.startswith("+++"):
            resultat.append((fichier, numero, ligne[1:]))
            numero += 1
    return resultat


def main(env: Mapping[str, str] | None = None, cwd: Path | None = None) -> int:
    env = os.environ if env is None else env
    cwd = Path.cwd() if cwd is None else cwd
    depot = Path(env.get("DEPOT_EMPLOI_PATH", DEPOT_PAR_DEFAUT)).expanduser()
    if not depot.is_dir():
        print(
            f"Avertissement : Dépôt emploi introuvable ({depot}), "
            "contrôle de la liste interdite ignoré.",
            file=sys.stderr,
        )
        return 0
    interdites = liste_interdite.generer(depot)
    liste = chemin_liste_interdite(env)
    liste.parent.mkdir(parents=True, exist_ok=True)
    liste.write_text("\n".join(interdites) + "\n", encoding="utf-8")
    liste.chmod(0o600)
    bloque = False
    for fichier, numero, ligne in _lignes_ajoutees(cwd):
        normalisee = liste_interdite.normaliser(ligne)
        if any(entree in normalisee for entree in interdites):
            print(f"{fichier}:{numero}: contient une entrée de la liste interdite", file=sys.stderr)
            bloque = True
    return 1 if bloque else 0


if __name__ == "__main__":
    sys.exit(main())
