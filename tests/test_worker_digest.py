"""La tâche planifiée `digest` : une heure configurable hors de la fenêtre de sauvegarde, le
Digest envoyé par le port `Push`, le heartbeat écrit à la réussite.

Le seam est la tâche de `TACHES_PLANIFIEES` (et `tache_digest`), exécutée par le worker sur une
file en mémoire ; le push est le factice.
"""

import asyncio
from datetime import UTC, datetime, time, timedelta

import pytest
from croniter import croniter
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy.orm import Session

from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.notifications.digest import compter_digests_envoyes
from assistant_emploi.notifications.factice import PushFactice
from assistant_emploi.notifications.port import Destinataire
from assistant_emploi.notifications.service import abonner
from assistant_emploi.worker import processus
from assistant_emploi.worker.app import construire_app
from assistant_emploi.worker.planification import (
    TACHES_PLANIFIEES,
    FenetreDeSauvegardeError,
    tache_digest,
)

LE_4_DECEMBRE = HorlogeReglable(datetime(2026, 12, 4, 8, 0, 20, tzinfo=PARIS))


def _declenchements(cron: str, jour: datetime):
    iterateur = croniter(cron, jour - timedelta(seconds=1))
    while (instant := iterateur.get_next(datetime)) < jour + timedelta(days=1):
        yield instant.astimezone(PARIS)


def test_le_digest_part_une_fois_par_jour_a_l_heure_configuree():
    tache = tache_digest(time(7, 30))

    instants = list(_declenchements(tache.cron, datetime(2026, 12, 4, tzinfo=PARIS)))

    assert tache.nom == "digest"
    assert [i.strftime("%H:%M") for i in instants] == ["07:30"]


def test_le_digest_par_defaut_est_planifie_hors_de_la_fenetre_de_sauvegarde():
    [tache] = [t for t in TACHES_PLANIFIEES if t.nom == "digest"]

    [instant] = _declenchements(tache.cron, datetime(2026, 12, 4, tzinfo=PARIS))

    assert not time(3, 45) <= instant.time() <= time(4, 15)
    assert instant.time() == Settings(_env_file=None).digest_heure


def test_une_heure_de_digest_dans_la_fenetre_de_sauvegarde_est_refusee():
    with pytest.raises(FenetreDeSauvegardeError):
        tache_digest(time(4, 0))


@pytest.fixture
def pousser(engine, monkeypatch):
    """Le push factice du worker, un appareil abonné, l'horloge réglée le 4 décembre."""
    push = PushFactice()
    monkeypatch.setattr(processus, "push_du_processus", lambda: push)
    monkeypatch.setattr(processus, "horloge_du_processus", lambda: LE_4_DECEMBRE)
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


def _passer_la_tache(engine, tache):
    connector = InMemoryConnector()
    heartbeats = Heartbeats(engine, LE_4_DECEMBRE)
    app = construire_app(connector, heartbeats, (tache,))

    async def scenario():
        async with App(connector=connector).open_async():
            await app.configure_task(name=f"planifiee.{tache.nom}").defer_async(timestamp=0)
        await app.run_worker_async(wait=False, install_signal_handlers=False)

    asyncio.run(scenario())
    return heartbeats, connector


def test_la_tache_digest_envoie_le_digest_et_ecrit_son_heartbeat(engine, evaluer, pousser, session):
    evaluer("Pixelia", score=70.0)

    heartbeats, connector = _passer_la_tache(engine, tache_digest(time(8, 0)))

    [envoi] = pousser.envoyees
    assert envoi.notification.titre == "1 Offre à regarder"
    assert heartbeats.derniere_reussite("digest") == LE_4_DECEMBRE.maintenant()
    assert compter_digests_envoyes(session) == 1
    assert [j["status"] for j in connector.jobs.values()] == ["succeeded"]


def test_un_jour_sans_offre_le_heartbeat_est_ecrit_sans_notification(engine, pousser):
    heartbeats, _ = _passer_la_tache(engine, tache_digest(time(8, 0)))

    assert pousser.envoyees == []
    assert heartbeats.derniere_reussite("digest") == LE_4_DECEMBRE.maintenant()


def test_sans_push_configure_la_tache_echoue_et_n_ecrit_pas_de_heartbeat(
    engine, evaluer, monkeypatch
):
    monkeypatch.setenv("AUTH_MODE", "tailscale")
    monkeypatch.delenv("VAPID_PRIVATE_KEY", raising=False)
    monkeypatch.delenv("VAPID_SUJET", raising=False)
    monkeypatch.setattr(processus, "horloge_du_processus", lambda: LE_4_DECEMBRE)
    processus.push_du_processus.cache_clear()
    get_engine.cache_clear()
    evaluer("Pixelia")

    heartbeats, connector = _passer_la_tache(engine, tache_digest(time(8, 0)))

    assert heartbeats.derniere_reussite("digest") is None
    assert [j["status"] for j in connector.jobs.values()] == ["failed"]


def test_un_digest_qu_aucun_appareil_n_a_recu_fait_echouer_la_tache_sans_heartbeat(
    engine, evaluer, pousser
):
    evaluer("Pixelia")
    pousser.echouer("https://push.example/a", OSError("réseau"))

    heartbeats, connector = _passer_la_tache(engine, tache_digest(time(8, 0)))

    assert heartbeats.derniere_reussite("digest") is None
    assert [j["status"] for j in connector.jobs.values()] == ["failed"]
