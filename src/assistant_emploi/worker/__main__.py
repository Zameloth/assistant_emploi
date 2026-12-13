import asyncio

from assistant_emploi.journal import configurer_journal
from assistant_emploi.worker.app import lancer

configurer_journal()
asyncio.run(lancer())
