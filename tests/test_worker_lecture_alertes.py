"""Le travail `collecte.lecture_alertes`, mis en file à la fin d'une Relève qui a stocké des
emails d'alerte : la boîte factice relevée par la tâche planifiée `releve_imap`, puis lue par le
worker sur une file en mémoire, met en file l'Adéquation des nouvelles Offres.
"""

import asyncio
from datetime import datetime
from pathlib import Path

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.alertes import __main__ as commande
from assistant_emploi.collecte.alertes.lecture import Lecteur, lire_alertes
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.db import get_engine
from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.messagerie.factice import MessagerieFactice
from assistant_emploi.messagerie.models import MessageReleve
from assistant_emploi.messagerie.port import ALERTES, BOITE_DE_RECEPTION
from assistant_emploi.messagerie.releve import relever
from assistant_emploi.travaux import NOM_TRAVAIL_ADEQUATION, NOM_TRAVAIL_LECTURE_ALERTES
from assistant_emploi.worker import planification, processus
from assistant_emploi.worker.app import construire_app
from assistant_emploi.worker.planification import TACHES_PLANIFIEES

FIXTURES = Path(__file__).parent / "fixtures"
INSTANT = datetime(2026, 12, 8, 9, 0, tzinfo=PARIS)
RELEVE = next(t for t in TACHES_PLANIFIEES if t.nom == "releve_imap")


class _PipelineSansLLM:
    async def evaluer(self, offre_id: int) -> None:
        return None


@pytest.fixture
def boite(engine, monkeypatch):
    boite = MessagerieFactice()
    monkeypatch.setattr(planification, "_messagerie", lambda: boite)
    monkeypatch.setattr(processus, "horloge_du_processus", lambda: HorlogeReglable(INSTANT))
    get_engine.cache_clear()
    yield boite
    get_engine.cache_clear()


def _relever_et_travailler(engine) -> InMemoryConnector:
    """Un déclenchement de la Relève, puis le worker jusqu'à ce que la file soit vide."""
    connector = InMemoryConnector()
    app = construire_app(
        connector,
        Heartbeats(engine, HorlogeReglable(INSTANT)),
        (RELEVE,),
        pipeline_adequation=_PipelineSansLLM,
    )

    async def scenario():
        async with App(connector=connector).open_async():
            await app.configure_task(name="planifiee.releve_imap").defer_async(timestamp=0)
        await app.run_worker_async(wait=False, install_signal_handlers=False)

    asyncio.run(scenario())
    return connector


def _travaux(connector, nom: str) -> list[dict]:
    return [j for j in connector.jobs.values() if j["task_name"] == nom]


def test_un_email_d_alerte_releve_devient_des_offres_qui_partent_en_adequation(engine, boite):
    boite.deposer(ALERTES, (FIXTURES / "alertes" / "linkedin" / "une_offre.eml").read_bytes())

    connector = _relever_et_travailler(engine)

    assert [j["status"] for j in _travaux(connector, NOM_TRAVAIL_LECTURE_ALERTES)] == ["succeeded"]
    with Session(engine) as session:
        (offre,) = session.scalars(select(OffreCanonique)).all()
        (apparition,) = session.scalars(select(Apparition)).all()
    assert (offre.entreprise, apparition.source) == ("Lumen Analytics", "linkedin")
    assert [j["args"] for j in _travaux(connector, NOM_TRAVAIL_ADEQUATION)] == [
        {"offre_id": offre.id}
    ]


def test_une_releve_sans_email_d_alerte_ne_met_pas_la_lecture_en_file(engine, boite):
    boite.deposer(
        BOITE_DE_RECEPTION,
        (FIXTURES / "messagerie" / "INBOX" / "accuse_reception.eml").read_bytes(),
    )

    connector = _relever_et_travailler(engine)

    assert _travaux(connector, NOM_TRAVAIL_LECTURE_ALERTES) == []


def _en_panne(message):
    raise ValueError("gabarit inconnu")


def test_la_commande_de_relecture_remet_les_messages_en_erreur_en_lecture(engine, boite, capsys):
    horloge = HorlogeReglable(INSTANT)
    boite.deposer(ALERTES, (FIXTURES / "alertes" / "linkedin" / "une_offre.eml").read_bytes())
    relever(boite, engine, horloge)
    lire_alertes(
        engine,
        horloge,
        lecteurs={"jobalerts-noreply@linkedin.com": Lecteur("linkedin", _en_panne)},
    )
    connector = InMemoryConnector()

    assert commande.main(engine=engine, job_queue=App(connector=connector)) == 0

    with Session(engine) as session:
        assert session.scalars(select(MessageReleve.statut)).all() == ["en_attente_de_lecture"]
    assert [j["task_name"] for j in connector.jobs.values()] == [NOM_TRAVAIL_LECTURE_ALERTES]
    assert "1 email d'alerte en erreur remis en lecture" in capsys.readouterr().out
