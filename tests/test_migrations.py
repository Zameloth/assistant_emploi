from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

RACINE = Path(__file__).resolve().parents[1]


def test_migrations_montent_et_redescendent(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'migrations.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(RACINE / "alembic.ini"))

    command.upgrade(config, "head")
    tables_apres_upgrade = set(inspect(create_engine(url)).get_table_names())
    command.downgrade(config, "base")

    assert "alembic_version" in tables_apres_upgrade
    with create_engine(url).connect() as connexion:
        assert connexion.exec_driver_sql("SELECT count(*) FROM alembic_version").scalar() == 0
