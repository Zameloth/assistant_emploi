"""Offre : quand l'utilisateur a ouvert sa page depuis l'app (#152).

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("offre_canonique") as lot:
        lot.add_column(sa.Column("ouverte_le", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("offre_canonique") as lot:
        lot.drop_column("ouverte_le")
