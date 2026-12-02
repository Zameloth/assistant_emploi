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


def test_les_modeles_correspondent_aux_migrations(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'check.db'}")
    config = Config(str(RACINE / "alembic.ini"))
    command.upgrade(config, "head")

    # Lève CommandError si `alembic revision --autogenerate` produirait des changements.
    command.check(config)
