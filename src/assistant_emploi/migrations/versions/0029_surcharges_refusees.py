"""Retours en arrière de la Relecture : valeurs gardées et commit des modifications (#116).

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("dossier_candidature") as lot:
        lot.add_column(sa.Column("valeurs_surcharges_refusees", sa.JSON(), nullable=True))
    with op.batch_alter_table("modification_de_contenu") as lot:
        lot.add_column(sa.Column("commit_du_depot", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("modification_de_contenu") as lot:
        lot.drop_column("commit_du_depot")
    with op.batch_alter_table("dossier_candidature") as lot:
        lot.drop_column("valeurs_surcharges_refusees")
