"""L'application procrastinate : travaux, tâches planifiées et leurs heartbeats."""

import asyncio
import logging
from typing import Unpack

from procrastinate import App, BaseConnector
from procrastinate.app import WorkerOptions
from sqlalchemy import create_engine

from assistant_emploi.config import Settings
from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReelle
from assistant_emploi.llm.traces import traces_du_processus
from assistant_emploi.travaux import NOM_TRAVAIL_DEMO, connector_depuis_url
from assistant_emploi.worker.planification import TACHES_PLANIFIEES, TachePlanifiee
from assistant_emploi.worker.reprise import reprendre_travaux_abandonnes

logger = logging.getLogger(__name__)


def construire_app(
    connector: BaseConnector,
    heartbeats: Heartbeats,
    taches: tuple[TachePlanifiee, ...] = TACHES_PLANIFIEES,
) -> App:
    app = App(connector=connector)

    @app.task(name=NOM_TRAVAIL_DEMO)
    async def saluer(nom: str) -> None:
        """Travail de démonstration, mis en file par web."""
        logger.info("Bonjour %s", nom)

    for tache in taches:
        _enregistrer_planifiee(app, heartbeats, tache)
    return app


def _enregistrer_planifiee(app: App, heartbeats: Heartbeats, tache: TachePlanifiee) -> None:
    @app.periodic(cron=tache.cron, periodic_id=tache.nom, tzinfo=PARIS)
    @app.task(name=f"planifiee.{tache.nom}")
    async def planifiee(timestamp: int) -> None:
        await asyncio.wait_for(tache.executer(app), timeout=tache.delai_max)
        # Atteint seulement si la tâche a réussi : un échec ou un délai dépassé lève avant.
        await asyncio.to_thread(heartbeats.enregistrer_reussite, tache.nom)


def construire_app_depuis_l_environnement() -> App:
    url = Settings().database_url
    return construire_app(
        connector_depuis_url(url), Heartbeats(create_engine(url), HorlogeReelle())
    )


async def demarrer_worker(app: App, **options: Unpack[WorkerOptions]) -> None:
    """Reprend d'abord les travaux laissés par un worker mort, puis travaille.

    Un worker n'est supprimé de la base qu'après le même délai sans heartbeat que celui de la
    reprise : sinon un worker bloqué un instant verrait ses travaux repris trop tôt.
    """
    delai = Settings().delai_worker_mort
    await reprendre_travaux_abandonnes(app, delai)
    options.setdefault("stalled_worker_timeout", delai)
    await app.run_worker_async(**options)


async def lancer() -> None:
    app = construire_app_depuis_l_environnement()
    with traces_du_processus(Settings()):
        async with app.open_async():
            await demarrer_worker(app)
