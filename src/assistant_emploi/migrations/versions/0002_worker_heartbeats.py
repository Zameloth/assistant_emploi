"""Worker : table des heartbeats et schéma de la file `procrastinate`.

Le schéma de `procrastinate` n'est appliqué que sur PostgreSQL (la file en dépend) ; il est
celui de la version épinglée dans pyproject.toml. Une montée de version de `procrastinate`
demande une migration dédiée (fichiers SQL de procrastinate.sql.migrations), pas une
modification de celle-ci.

Revision ID: 0002_worker
Revises: 0001
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from procrastinate.schema import SchemaManager

revision: str = "0002_worker"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "heartbeat_tache",
        sa.Column("tache", sa.String(200), primary_key=True),
        sa.Column("derniere_reussite", sa.DateTime(timezone=True), nullable=False),
    )
    if op.get_bind().dialect.name == "postgresql":
        op.get_bind().exec_driver_sql(SchemaManager.get_schema().replace("%", "%%"))


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            "DROP TABLE IF EXISTS procrastinate_events, procrastinate_periodic_defers, "
            "procrastinate_jobs, procrastinate_workers CASCADE"
        )
        op.execute("DROP TYPE IF EXISTS procrastinate_job_status, procrastinate_job_event_type")
        op.execute(
            "DO $$ DECLARE f record; BEGIN FOR f IN SELECT oid::regprocedure AS sig FROM pg_proc "
            "WHERE proname LIKE 'procrastinate\\_%' LOOP "
            "EXECUTE 'DROP FUNCTION IF EXISTS ' || f.sig || ' CASCADE'; END LOOP; END $$"
        )
    op.drop_table("heartbeat_tache")
