from datetime import datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine

from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReglable

RACINE = Path(__file__).resolve().parents[1]


@pytest.fixture
def engine(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'heartbeats.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    command.upgrade(Config(str(RACINE / "alembic.ini")), "head")
    return create_engine(url)


def test_une_tache_jamais_reussie_na_pas_de_heartbeat(engine):
    heartbeats = Heartbeats(engine, HorlogeReglable(datetime(2026, 12, 2, 9, 0, tzinfo=PARIS)))

    assert heartbeats.derniere_reussite("collecte") is None


def test_une_reussite_enregistre_la_date_de_l_horloge(engine):
    horloge = HorlogeReglable(datetime(2026, 12, 2, 9, 0, tzinfo=PARIS))
    heartbeats = Heartbeats(engine, horloge)

    heartbeats.enregistrer_reussite("collecte")

    assert heartbeats.derniere_reussite("collecte") == datetime(2026, 12, 2, 9, 0, tzinfo=PARIS)


def test_une_nouvelle_reussite_remplace_la_precedente_sans_toucher_aux_autres_taches(engine):
    horloge = HorlogeReglable(datetime(2026, 12, 2, 9, 0, tzinfo=PARIS))
    heartbeats = Heartbeats(engine, horloge)
    heartbeats.enregistrer_reussite("collecte")
    heartbeats.enregistrer_reussite("digest")

    horloge.avancer(timedelta(hours=2))
    heartbeats.enregistrer_reussite("collecte")

    assert heartbeats.derniere_reussite("collecte") == datetime(2026, 12, 2, 11, 0, tzinfo=PARIS)
    assert heartbeats.derniere_reussite("digest") == datetime(2026, 12, 2, 9, 0, tzinfo=PARIS)
