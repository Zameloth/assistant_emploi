"""Détection des Offres disparues de leur Source : compteur de relèves sans l'Offre, date et board.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("offre_canonique") as lot:
        lot.add_column(
            sa.Column("releves_sans_offre", sa.Integer(), server_default="0", nullable=False)
        )
        lot.add_column(sa.Column("disparue_le", sa.DateTime(timezone=True), nullable=True))
        lot.add_column(sa.Column("disparue_de", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("offre_canonique") as lot:
        lot.drop_column("disparue_de")
        lot.drop_column("disparue_le")
        lot.drop_column("releves_sans_offre")
