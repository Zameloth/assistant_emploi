from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from assistant_emploi import models  # noqa: F401  (enregistre les tables sur Base.metadata)
from assistant_emploi.config import Settings
from assistant_emploi.db import Base
from assistant_emploi.exploitation.heartbeats import HeartbeatTache  # noqa: F401  (enregistre le modèle)

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

config.set_main_option("sqlalchemy.url", Settings().database_url)
target_metadata = Base.metadata


def include_object(objet, nom, type_, reflected, compare_to) -> bool:
    """Les tables et index de `procrastinate` ont leur propre schéma : autogenerate les ignore."""
    est_procrastinate = type_ in ("table", "index") and (nom or "").startswith(
        ("procrastinate_", "idx_procrastinate_")
    )
    return not est_procrastinate


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata, include_object=include_object
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
