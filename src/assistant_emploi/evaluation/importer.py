"""Commande d'import des `annonce.md` des Candidatures passées comme Offres à labelliser.

    python -m assistant_emploi.evaluation.importer

Lit le Dépôt emploi par le service Dépôt (`DEPOT_API_URL`) et écrit dans la base de
l'environnement (`DATABASE_URL`) ; idempotente. Les Labels, eux, se donnent dans l'onglet Labels.
"""

from sqlalchemy import Engine
from sqlalchemy.orm import Session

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
        ajoutees = importer_annonces(
            session, depot or client_depot(Settings()), horloge or HorlogeReelle()
        )
    print(f"{ajoutees} {'Offres ajoutées' if ajoutees > 1 else 'Offre ajoutée'} à labelliser.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
