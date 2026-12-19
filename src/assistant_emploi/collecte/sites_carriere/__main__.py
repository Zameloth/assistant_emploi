"""Les hôtes de site carrière bloqués (403, 429 ou challenge), et leur déblocage à la main.

    python -m assistant_emploi.collecte.sites_carriere            # liste les hôtes bloqués
    python -m assistant_emploi.collecte.sites_carriere debloquer <hôte>

Un hôte n'est débloqué qu'après avoir compris pourquoi il a refusé (voir
`docs/collecte/politesse.md`) : jamais pour réessayer à l'aveugle. Dans le conteneur du worker,
qui garde la base de l'environnement (`DATABASE_URL`).
"""

import argparse
import sys
from collections.abc import Sequence

from sqlalchemy import Engine

from assistant_emploi import models  # noqa: F401  (toutes les tables : commande lancée seule)
from assistant_emploi.collecte.sites_carriere.politesse import BlocagesEnBase
from assistant_emploi.db import get_engine


def main(argv: Sequence[str] | None = None, *, engine: Engine | None = None) -> int:
    analyseur = argparse.ArgumentParser(prog="python -m assistant_emploi.collecte.sites_carriere")
    sous = analyseur.add_subparsers(dest="commande")
    debloquer = sous.add_parser("debloquer", help="lever le blocage d'un hôte")
    debloquer.add_argument("hote")
    arguments = analyseur.parse_args(argv)
    blocages = BlocagesEnBase(engine or get_engine())
    if arguments.commande == "debloquer":
        hote = arguments.hote.strip().lower()
        if not blocages.debloquer(hote):
            print(f"{hote} n'est pas bloqué.", file=sys.stderr)
            return 1
        print(f"{hote} débloqué : le prochain polling l'appellera de nouveau.")
        return 0
    lignes = blocages.lister()
    if not lignes:
        print("Aucun hôte bloqué.")
    for ligne in lignes:
        print(f"{ligne.hote}\tbloqué le {ligne.bloque_le:%Y-%m-%d %H:%M}\t{ligne.motif}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
