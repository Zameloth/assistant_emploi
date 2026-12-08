"""Le `pilote` : `python -m assistant_emploi.navigateur`, dans le container qui partage le réseau
de neko. Il ne lit que la file `navigateur`."""

import asyncio
import logging

from assistant_emploi.config import Settings
from assistant_emploi.navigateur.cdp import CdpWebSocket
from assistant_emploi.navigateur.pilote import construire_app, executer
from assistant_emploi.travaux import connector_depuis_url

SONDE_CDP_SECONDES = 15
SONDES_RATEES_AVANT_SORTIE = 4
"""Une minute sans CDP : neko redémarré (Chromium relancé seul revient plus vite)."""


def principal() -> int:
    reglages = Settings()
    cdp = CdpWebSocket(reglages.cdp_hote, reglages.cdp_port)
    app = construire_app(connector_depuis_url(reglages.database_url), cdp)
    return asyncio.run(
        executer(
            app,
            cdp,
            intervalle=SONDE_CDP_SECONDES,
            echecs_max=SONDES_RATEES_AVANT_SORTIE,
        )
    )


logging.basicConfig(level=logging.INFO)
raise SystemExit(principal())
