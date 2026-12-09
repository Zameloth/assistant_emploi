"""Texte des Offres d'alerte LinkedIn : la date de la lecture de page refusée (#105).

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("apparition") as lot:
        lot.add_column(sa.Column("lecture_texte_echouee_le", sa.DateTime(timezone=True)))


def downgrade() -> None:
    with op.batch_alter_table("apparition") as lot:
        lot.drop_column("lecture_texte_echouee_le")
