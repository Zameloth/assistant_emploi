"""La tâche planifiée `detection_transitions` : après la Relève, dans le worker."""

import asyncio
from datetime import datetime

import pytest
from croniter import croniter
from detection_support import (  # noqa: F401
    INSTANT,
    ClassementSimule,
    boite_de,
    classement_simule,
    depot_transitions,
)
from sqlalchemy.orm import Session

from assistant_emploi.db import get_engine
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.llm import SocleLLM
from assistant_emploi.llm.couts import JournalCouts
from assistant_emploi.suivi.suggestions import lister_suggestions
from assistant_emploi.worker import planification, processus
from assistant_emploi.worker.planification import TACHES_PLANIFIEES

RELEVE = next(t for t in TACHES_PLANIFIEES if t.nom == "releve_imap")
DETECTION = next((t for t in TACHES_PLANIFIEES if t.nom == "detection_transitions"), None)


@pytest.fixture
def monde(engine, depot, monkeypatch):
    boite = boite_de("INBOX/refus_contact.eml", "Sent/relance_dunelec.eml")
    monkeypatch.setattr(planification, "_messagerie", lambda: boite)
    monkeypatch.setattr(
        processus, "socle_du_processus", lambda: SocleLLM(ClassementSimule(), JournalCouts(engine))
    )
    monkeypatch.setattr(processus, "horloge_du_processus", lambda: HorlogeReglable(INSTANT))
    monkeypatch.setattr(processus, "depot_du_processus", lambda: depot)
    get_engine.cache_clear()
    yield
    get_engine.cache_clear()


def test_la_detection_est_planifiee_apres_la_releve_de_chaque_passage():
    assert DETECTION is not None
    debut = datetime(2026, 12, 7, 6, 0, tzinfo=PARIS)
    releve = croniter(RELEVE.cron, debut).get_next(datetime)
    detection = croniter(DETECTION.cron, releve).get_next(datetime)
    assert 0 < (detection - releve).total_seconds() < 600


def test_la_detection_transforme_les_messages_releves_en_suggestions(engine, monde):
    asyncio.run(RELEVE.executer(None))
    assert DETECTION is not None

    asyncio.run(DETECTION.executer(None))

    with Session(engine) as session:
        assert sorted(s.type for s in lister_suggestions(session)) == ["refus", "relance_detectee"]
