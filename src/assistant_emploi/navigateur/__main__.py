"""Le `pilote` : `python -m assistant_emploi.navigateur`, dans le container qui partage le réseau
de neko. Il ne lit que la file `navigateur`."""

import asyncio
import logging
import os

from assistant_emploi.config import Settings
from assistant_emploi.navigateur.cdp import CdpWebSocket
from assistant_emploi.navigateur.pilote import NavigateurPerdu, construire_app, veiller
from assistant_emploi.travaux import FILE_NAVIGATEUR, connector_depuis_url

logger = logging.getLogger(__name__)

SONDE_CDP_SECONDES = 15
SONDES_RATEES_AVANT_SORTIE = 4
"""Une minute sans CDP : neko recréé ou redémarré (Chromium relancé seul revient plus vite)."""


async def lancer() -> int:
    reglages = Settings()
    cdp = CdpWebSocket(reglages.cdp_hote, reglages.cdp_port)
    app = construire_app(connector_depuis_url(reglages.database_url), cdp)
    async with app.open_async():
        travail = asyncio.create_task(app.run_worker_async(queues=[FILE_NAVIGATEUR]))
        veille = asyncio.create_task(
            veiller(cdp, intervalle=SONDE_CDP_SECONDES, echecs_max=SONDES_RATEES_AVANT_SORTIE)
        )
        await asyncio.wait({travail, veille}, return_when=asyncio.FIRST_COMPLETED)
        if veille.done() and isinstance(veille.exception(), NavigateurPerdu):
            logger.error("CDP injoignable : sortie, Docker relance le pilote sur le réseau de neko")
            # Sur l'ancien réseau, Postgres ne répond plus non plus : un arrêt en douceur du
            # worker ne finirait pas, on sort sans lui.
            logging.shutdown()
            os._exit(1)
        for tache in (travail, veille):
            tache.cancel()
        await asyncio.wait({travail, veille}, timeout=5)
    return 0


logging.basicConfig(level=logging.INFO)
raise SystemExit(asyncio.run(lancer()))
