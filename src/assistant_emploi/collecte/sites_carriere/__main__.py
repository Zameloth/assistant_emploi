"""Les hôtes de site carrière bloqués (403, 429 ou challenge), leur pause et leur déblocage ;
les Entreprises cibles cassées ou jamais lues.

    python -m assistant_emploi.collecte.sites_carriere            # liste les deux
    python -m assistant_emploi.collecte.sites_carriere debloquer <hôte>
    python -m assistant_emploi.collecte.sites_carriere pause <hôte> <motif>

Un hôte n'est débloqué qu'après avoir compris pourquoi il a refusé (voir
`docs/collecte/politesse.md`) : jamais pour réessayer à l'aveugle. Un blocage accepté pour une
durée indéterminée se met en pause : l'hôte reste bloqué, mais n'alerte plus jusqu'à son déblocage.
Dans le conteneur du worker, qui garde la base de l'environnement (`DATABASE_URL`).
"""

import argparse
import sys
from collections.abc import Sequence

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from assistant_emploi import models  # noqa: F401  (toutes les tables : commande lancée seule)
from assistant_emploi.collecte.sites_carriere.politesse import BlocagesEnBase
from assistant_emploi.db import get_engine
from assistant_emploi.exploitation.entreprises_cibles import entreprises_a_verifier


def main(argv: Sequence[str] | None = None, *, engine: Engine | None = None) -> int:
    analyseur = argparse.ArgumentParser(prog="python -m assistant_emploi.collecte.sites_carriere")
    sous = analyseur.add_subparsers(dest="commande")
    debloquer = sous.add_parser("debloquer", help="lever le blocage d'un hôte")
    debloquer.add_argument("hote")
    pause = sous.add_parser("pause", help="accepter le blocage d'un hôte : il n'alerte plus")
    pause.add_argument("hote")
    pause.add_argument("motif", help="pourquoi (entre guillemets : '#146')")
    arguments = analyseur.parse_args(argv)
    engine = engine or get_engine()
    blocages = BlocagesEnBase(engine)
    if arguments.commande == "debloquer":
        hote = arguments.hote.strip().lower()
        if not blocages.debloquer(hote):
            print(f"{hote} n'est pas bloqué.", file=sys.stderr)
            return 1
        print(f"{hote} débloqué : le prochain polling l'appellera de nouveau.")
        return 0
    if arguments.commande == "pause":
        hote, motif = arguments.hote.strip().lower(), arguments.motif.strip()
        if not motif:
            pause.error("le motif de la pause est vide")
        if not blocages.mettre_en_pause(hote, motif):
            print(f"{hote} n'est pas bloqué : rien à mettre en pause.", file=sys.stderr)
            return 1
        print(f"{hote} en pause : toujours bloqué, il n'alerte plus jusqu'à son déblocage.")
        return 0
    lignes = blocages.lister()
    if not lignes:
        print("Aucun hôte bloqué.")
    for ligne in lignes:
        champs = [ligne.hote, f"bloqué le {ligne.bloque_le:%Y-%m-%d %H:%M}", ligne.motif]
        if ligne.en_pause_le is not None:
            champs.append(f"en pause depuis le {ligne.en_pause_le:%Y-%m-%d} : {ligne.motif_pause}")
        print("\t".join(champs))
    with Session(engine) as session:
        for etat in entreprises_a_verifier(session):
            constat = "cassée (404)" if etat.cassee else "jamais lue"
            print(f"{etat.nom}\t{constat}\t{etat.erreur or 'pas encore interrogée'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
