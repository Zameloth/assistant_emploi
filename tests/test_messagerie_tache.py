"""La tâche planifiée `releve_imap` : sa relève, son heartbeat, et la panne de Bridge."""

import asyncio
from datetime import datetime
from pathlib import Path

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from assistant_emploi.db import get_engine
from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.messagerie.factice import MessagerieFactice
from assistant_emploi.messagerie.models import MessageReleve
from assistant_emploi.worker import planification, processus
from assistant_emploi.worker.app import construire_app
from assistant_emploi.worker.planification import TACHES_PLANIFIEES

FIXTURES = Path(__file__).parent / "fixtures" / "messagerie"
INSTANT = datetime(2026, 12, 2, 9, 0, tzinfo=PARIS)
TACHE = next(t for t in TACHES_PLANIFIEES if t.nom == "releve_imap")


@pytest.fixture
def boite(engine, monkeypatch):
    boite = MessagerieFactice.depuis_fixtures(FIXTURES)
    monkeypatch.setattr(planification, "_messagerie", lambda: boite)
    monkeypatch.setattr(processus, "horloge_du_processus", lambda: HorlogeReglable(INSTANT))
    get_engine.cache_clear()
    yield boite
    get_engine.cache_clear()


def _nombre_de_messages(engine) -> int:
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(MessageReleve))


def _declencher(engine, heartbeats):
    """Un déclenchement du cron, exécuté par un vrai worker procrastinate en mémoire."""
    app = construire_app(InMemoryConnector(), heartbeats, (TACHE,))

    async def scenario():
        async with app.open_async():
            await app.configure_task(name="planifiee.releve_imap").defer_async(timestamp=0)
            await app.run_worker_async(wait=False, install_signal_handlers=False)
            return {j.status for j in await app.job_manager.list_jobs_async()}

    return asyncio.run(scenario())


def test_la_tache_planifiee_releve_laboite_de(engine, boite):
    app = App(connector=InMemoryConnector())

    asyncio.run(TACHE.executer(app))

    assert _nombre_de_messages(engine) == 4


def test_bridge_arrete_la_tache_echoue_sans_planter_le_worker_et_le_heartbeat_n_avance_pas(
    engine, boite
):
    heartbeats = Heartbeats(engine, HorlogeReglable(INSTANT))
    boite.couper()

    assert _declencher(engine, heartbeats) == {"failed"}
    assert heartbeats.derniere_reussite("releve_imap") is None

    boite.rallumer()  # le worker, lui, a survécu : la relève suivante réussit
    assert _declencher(engine, heartbeats) == {"succeeded"}
    assert heartbeats.derniere_reussite("releve_imap") == INSTANT
