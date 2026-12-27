"""Tâches planifiées déclarées par le worker : leur cron et ce qu'elles tolèrent, d'où
`/metrics` tire l'échéance et la limite de chacune, même jamais réussie.

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tache_declaree",
        sa.Column("tache", sa.String(200), primary_key=True),
        sa.Column("cron", sa.String(200), nullable=False),
        sa.Column("passages_manques", sa.Integer, nullable=False),
        sa.Column("delai_max_secondes", sa.Double, nullable=False),
        sa.Column("declaree_le", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("tache_declaree")
