"""Commande d'import des `annonce.md` des Candidatures passées comme Offres à labelliser.

    python -m assistant_emploi.evaluation.importer

Lit le Dépôt emploi par le service Dépôt (`DEPOT_API_URL`) et écrit dans la base de
l'environnement (`DATABASE_URL`) ; idempotente. Sort en erreur (code 1) si des dossiers n'ont pu
être importés (ni `suivi.yaml`, ni `annonce.md`, ou une appréciation à nettoyer à la main). Les
Labels, eux, se donnent dans l'onglet Labels.
"""

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from assistant_emploi import models  # noqa: F401  (toutes les tables : commande lancée seule)
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.depot.client import client_depot
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.golden_set import importer_annonces
from assistant_emploi.horloge import Horloge, HorlogeReelle


def main(
    *, engine: Engine | None = None, depot: Depot | None = None, horloge: Horloge | None = None
) -> int:
    with Session(engine or get_engine()) as session, session.begin():
        rapport = importer_annonces(
            session, depot or client_depot(Settings()), horloge or HorlogeReelle()
        )
    nb = len(rapport.ajoutees)
    print(f"{nb} {'Offres ajoutées' if nb > 1 else 'Offre ajoutée'} à labelliser.")
    if rapport.deja_connues:
        print(
            f"{len(rapport.deja_connues)} déjà connues, sautées : {', '.join(rapport.deja_connues)}"
        )
    if rapport.sans_lieu:
        print(f"{len(rapport.sans_lieu)} sans lieu : {', '.join(rapport.sans_lieu)}")
    if rapport.ignorees:
        print(f"{len(rapport.ignorees)} dossiers ignorés, à régler :")
        for dossier, raison in rapport.ignorees.items():
            print(f"  {dossier} : {raison}")
    return 0 if rapport.reussi else 1


if __name__ == "__main__":
    raise SystemExit(main())
