"""Offres d'alerte labellisées à l'aveugle : origine et date de dévoilement dans offre_golden.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("offre_golden") as lot:
        lot.add_column(
            sa.Column("origine", sa.String(16), nullable=False, server_default="candidature")
        )
        lot.add_column(sa.Column("devoilee_le", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("offre_golden") as lot:
        lot.drop_column("devoilee_le")
        lot.drop_column("origine")
