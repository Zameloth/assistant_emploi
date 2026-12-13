"""Hook pre-commit : refuse tout diff indexé contenant une entrée de la liste interdite, en clair ou
codée dans un segment base64 ou base64url de la ligne (un lien de suivi code souvent l'adresse
de son destinataire). Le message ne cite que le fichier et la ligne, jamais l'entrée."""

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from assistant_emploi.anti_fuite import liste_interdite
from assistant_emploi.anti_fuite.fixtures import textes_decodes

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
    fichier, numero, dans_hunk = "", 0, False
    for ligne in diff.splitlines():
        if ligne.startswith("diff --git "):
            dans_hunk = False
        elif dans_hunk and ligne.startswith("+"):
            resultat.append((fichier, numero, ligne[1:]))
            numero += 1
        elif dans_hunk and ligne.startswith(("-", "\\")):
            continue
        elif ligne.startswith("@@"):
            numero = int(ligne.split("+")[1].split(" ")[0].split(",")[0])
            dans_hunk = True
        elif ligne.startswith("+++ b/"):
            fichier = ligne[6:]
    return resultat


def _url_remote(cwd: Path) -> str | None:
    """URL du remote `origin`, ou None s'il n'y en a pas."""
    resultat = subprocess.run(
        ["git", "remote", "get-url", "origin"], cwd=cwd, capture_output=True, text=True
    )
    return resultat.stdout.strip() if resultat.returncode == 0 else None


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
    remote = _url_remote(cwd)
    if remote:
        interdites.tolerer(remote)
    for avertissement in interdites.avertissements:
        print(f"Avertissement : {avertissement}.", file=sys.stderr)
    chemin_liste = chemin_liste_interdite(env)
    chemin_liste.parent.mkdir(parents=True, exist_ok=True)
    chemin_liste.write_text("\n".join(interdites.lignes()) + "\n", encoding="utf-8")
    chemin_liste.chmod(0o600)
    bloque = False
    for fichier, numero, ligne in _lignes_ajoutees(cwd):
        if interdites.contient(ligne) or any(map(interdites.contient, textes_decodes(ligne))):
            print(f"{fichier}:{numero}: contient une entrée de la liste interdite", file=sys.stderr)
            bloque = True
    return 1 if bloque else 0


if __name__ == "__main__":
    sys.exit(main())
