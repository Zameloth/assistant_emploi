"""Le `pilote` : `python -m assistant_emploi.navigateur`, dans le container qui partage le réseau
de neko. Il ne lit que la file `navigateur`."""

import asyncio
import logging

from assistant_emploi.config import Settings
from assistant_emploi.navigateur.cdp import CdpWebSocket
from assistant_emploi.navigateur.pilote import construire_app
from assistant_emploi.travaux import FILE_NAVIGATEUR, connector_depuis_url


async def lancer() -> None:
    reglages = Settings()
    app = construire_app(
        connector_depuis_url(reglages.database_url), CdpWebSocket(port=reglages.cdp_port)
    )
    async with app.open_async():
        await app.run_worker_async(queues=[FILE_NAVIGATEUR])


logging.basicConfig(level=logging.INFO)
asyncio.run(lancer())
