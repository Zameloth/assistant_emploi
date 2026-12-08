"""Commande de remise en lecture des emails d'alerte, après la correction ou l'ajout d'un lecteur.

    python -m assistant_emploi.collecte.alertes

Remet en attente de lecture, dans la base de l'environnement (`DATABASE_URL`), les messages
`en_erreur` et les messages `sans_lecteur` dont l'expéditeur a désormais un lecteur, puis met en
file la lecture des alertes, que le worker fera. Les lire à nouveau ne crée aucun doublon : un
tel message n'a laissé aucune Apparition.
"""

import asyncio

from procrastinate import App
from sqlalchemy import Engine

from assistant_emploi.collecte.alertes.lecture import remettre_en_lecture
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.travaux import job_queue_depuis_url, mettre_en_file_lecture_alertes


def main(*, engine: Engine | None = None, job_queue: App | None = None) -> int:
    nombre = remettre_en_lecture(engine or get_engine())
    print(f"{nombre} email{'s' if nombre > 1 else ''} d'alerte remis en lecture.")
    if nombre:
        file = job_queue or job_queue_depuis_url(Settings().database_url)

        async def mettre_en_file() -> None:
            async with file.open_async():
                await mettre_en_file_lecture_alertes(file)

        asyncio.run(mettre_en_file())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
