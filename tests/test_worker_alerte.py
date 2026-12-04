"""Le travail d'Adéquation du worker envoie l'Alerte immédiate une fois l'Adéquation complète
enregistrée, vers le push du worker (factice ici)."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy.orm import Session

from assistant_emploi.db import get_engine
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.notifications.factice import PushFactice
from assistant_emploi.notifications.port import Destinataire
from assistant_emploi.notifications.service import abonner
from assistant_emploi.travaux import mettre_en_file_adequation
from assistant_emploi.worker import app as worker_app
from assistant_emploi.worker.app import construire_app

LE_4_DECEMBRE = HorlogeReglable(datetime(2026, 12, 4, 10, tzinfo=PARIS))


class PipelineDejaFait:
    """L'Adéquation est déjà enregistrée en base : le travail n'appelle aucun LLM."""

    async def evaluer(self, offre_id: int) -> None:
        return None


@pytest.fixture
def push(engine, monkeypatch) -> PushFactice:
    push = PushFactice()
    monkeypatch.setattr(worker_app, "_push", lambda: push)
    monkeypatch.setattr(worker_app, "_horloge", lambda: LE_4_DECEMBRE)
    get_engine.cache_clear()
    with Session(engine) as session, session.begin():
        abonner(
            session,
            Destinataire("https://push.example/a", "pa", "aa"),
            libelle="iPhone",
            maintenant=datetime(2026, 12, 1, tzinfo=UTC),
        )
    yield push
    get_engine.cache_clear()


def _evaluer_dans_le_worker(offre_id: int) -> list[dict]:
    connector = InMemoryConnector()
    file = App(connector=connector)
    worker = construire_app(connector, Mock(), (), pipeline_adequation=PipelineDejaFait)

    async def scenario():
        async with file.open_async():
            await mettre_en_file_adequation(file, offre_id)
        await worker.run_worker_async(wait=False, install_signal_handlers=False)

    asyncio.run(scenario())
    return list(connector.jobs.values())


def test_une_offre_marquee_declenche_l_alerte_immediate_apres_son_adequation(evaluer, push):
    offre = evaluer("Pixelia", score=91.0, alerte=True)

    [travail] = _evaluer_dans_le_worker(offre)

    assert travail["status"] == "succeeded"
    [envoi] = push.envoyees
    assert envoi.notification.titre == "91 · Ingénieur data · Pixelia"
    assert envoi.notification.url == f"/offres/{offre}"


def test_une_offre_non_marquee_ne_declenche_aucune_alerte(evaluer, push):
    offre = evaluer("Pixelia", score=60.0, alerte=False)

    [travail] = _evaluer_dans_le_worker(offre)

    assert travail["status"] == "succeeded"
    assert push.envoyees == []


def test_une_panne_du_push_ne_fait_pas_echouer_le_travail_d_adequation(evaluer, push):
    offre = evaluer("Pixelia", score=91.0, alerte=True)

    def en_panne(destinataire, notification):
        raise RuntimeError("service de push en panne")

    push.envoyer = en_panne

    [travail] = _evaluer_dans_le_worker(offre)

    assert travail["status"] == "succeeded"
