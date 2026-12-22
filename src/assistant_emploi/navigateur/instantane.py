"""« Enregistrer cette page » (#95) : range un instantané du DOM de l'onglet actif du navigateur
supervisé, et de ses iframes, dans un dossier privé, hors du dépôt public. On en tire à la main
les fixtures anonymisées des adaptateurs de pré-remplissage.

Dans le container `pilote`, le seul qui joint le CDP de neko :

    docker compose exec pilote python -m assistant_emploi.navigateur.instantane
    docker compose cp pilote:/instantanes ~/instantanes-pre-remplissage

Un instantané peut contenir des données personnelles (formulaire d'un compte connecté) : il ne
doit jamais entrer tel quel dans le dépôt. Le dossier est refusé s'il est dans un dépôt git.
"""

import argparse
import asyncio
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from assistant_emploi.config import Settings
from assistant_emploi.horloge import HorlogeReelle
from assistant_emploi.navigateur.cdp import CdpWebSocket


class DossierPublic(ValueError):
    """Le dossier de destination est dans un dépôt git : l'instantané pourrait y être commité."""


def _dans_un_depot_git(dossier: Path) -> bool:
    return any((parent / ".git").exists() for parent in [dossier, *dossier.parents])


async def enregistrer_la_page(cdp: CdpWebSocket, vers: Path, *, moment: datetime) -> Path:
    """Écrit `page.html`, un `cadre-<n>.html` par iframe et `urls.txt` (fichier et URL de chaque
    cadre) dans un nouveau dossier `<AAAAMMJJ-HHMMSS>_<hôte>` de `vers` ; le renvoie. Lève
    `DossierPublic` avant de lire la page, et les erreurs du CDP."""
    vers = vers.resolve()
    if _dans_un_depot_git(vers):
        raise DossierPublic(f"{vers} est dans un dépôt git : choisissez un dossier privé")
    principal, *iframes = await cdp.instantane()
    hote = re.sub(r"[^A-Za-z0-9.-]", "_", urlsplit(principal.url).hostname or "page")
    dossier = vers / f"{moment:%Y%m%d-%H%M%S}_{hote}"
    dossier.mkdir(parents=True)
    index = []
    for nom, cadre in [
        ("page.html", principal),
        *((f"cadre-{rang}.html", c) for rang, c in enumerate(iframes, 1)),
    ]:
        (dossier / nom).write_text(cadre.html, encoding="utf-8")
        index.append(f"{nom} {cadre.url}")
    (dossier / "urls.txt").write_text("\n".join(index) + "\n", encoding="utf-8")
    return dossier


def principal(arguments: list[str] | None = None) -> int:
    reglages = Settings()
    analyse = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    analyse.add_argument(
        "--vers",
        type=Path,
        default=reglages.instantanes_dir,
        help=f"le dossier privé des instantanés (défaut : {reglages.instantanes_dir})",
    )
    options = analyse.parse_args(arguments)
    cdp = CdpWebSocket(reglages.cdp_hote, reglages.cdp_port)
    dossier = asyncio.run(
        enregistrer_la_page(cdp, options.vers, moment=HorlogeReelle().maintenant())
    )
    print(dossier)
    return 0


if __name__ == "__main__":
    raise SystemExit(principal())
