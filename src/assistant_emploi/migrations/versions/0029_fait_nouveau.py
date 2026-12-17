"""Fait nouveau : la proposition d'ajout à une Fiche projet et la Passe forcée (#115).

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
        lot.add_column(
            sa.Column("version_fiches", sa.Integer(), server_default="0", nullable=False)
        )
        lot.add_column(
            sa.Column("version_fiches_passe", sa.Integer(), server_default="0", nullable=False)
        )
    with op.batch_alter_table("geste_sur_signalement") as lot:
        lot.add_column(sa.Column("ajout_fiche_id", sa.String(), nullable=True))
        lot.add_column(sa.Column("ajout_texte", sa.Text(), nullable=True))
        lot.add_column(sa.Column("ajout_confirme_le", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("geste_sur_signalement") as lot:
        lot.drop_column("ajout_confirme_le")
        lot.drop_column("ajout_texte")
        lot.drop_column("ajout_fiche_id")
    with op.batch_alter_table("dossier_candidature") as lot:
        lot.drop_column("version_fiches_passe")
        lot.drop_column("version_fiches")
