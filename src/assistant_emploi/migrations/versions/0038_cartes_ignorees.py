"""Lecture des alertes : les cartes d'un email lu, ignorées faute de titre ou de référence.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("message_releve") as lot:
        lot.add_column(sa.Column("cartes_ignorees", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("message_releve") as lot:
        lot.drop_column("cartes_ignorees")
