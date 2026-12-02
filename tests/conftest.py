from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

RACINE = Path(__file__).resolve().parents[1]


@pytest.fixture
def engine(tmp_path, monkeypatch):
    """Base SQLite jetable, schéma monté par les migrations Alembic."""
    url = f"sqlite:///{tmp_path / 'test.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    command.upgrade(Config(str(RACINE / "alembic.ini")), "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine):
    with Session(engine) as session:
        yield session


@pytest.fixture
def compter(engine):
    """Nombre de lignes validées en base pour un modèle."""

    def _compter(modele) -> int:
        with Session(engine) as session:
            return session.scalar(select(func.count()).select_from(modele))

    return _compter


def en_utc(moment: datetime) -> datetime:
    """SQLite rend des datetimes naïfs ; on les relit comme de l'UTC."""
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


@pytest.fixture(scope="session")
def persona() -> Path:
    """Le Dépôt emploi factice du persona inventé (ADR 0004)."""
    return RACINE / "tests" / "fixtures" / "persona"
