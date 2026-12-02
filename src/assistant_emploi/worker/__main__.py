import asyncio
import logging

from assistant_emploi.worker.app import lancer

logging.basicConfig(level=logging.INFO)
asyncio.run(lancer())
