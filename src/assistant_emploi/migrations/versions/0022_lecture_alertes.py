"""Lecture des alertes : statut de lecture des messages, mentions et email d'alerte des Apparitions.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("message_releve") as lot:
        lot.add_column(sa.Column("lu_le", sa.DateTime(timezone=True), nullable=True))
        lot.add_column(sa.Column("source_lecture", sa.String(), nullable=True))
        lot.add_column(sa.Column("offres_vues", sa.Integer(), nullable=True))
        lot.add_column(sa.Column("offres_nouvelles", sa.Integer(), nullable=True))
        lot.add_column(sa.Column("erreur_lecture", sa.Text(), nullable=True))
    with op.batch_alter_table("apparition") as lot:
        lot.add_column(sa.Column("mentions", sa.JSON(), nullable=False, server_default="[]"))
        lot.add_column(sa.Column("message_releve_id", sa.Integer(), nullable=True))
        lot.create_foreign_key(
            "fk_apparition_message_releve", "message_releve", ["message_releve_id"], ["id"]
        )


def downgrade() -> None:
    with op.batch_alter_table("apparition") as lot:
        lot.drop_constraint("fk_apparition_message_releve", type_="foreignkey")
        lot.drop_column("message_releve_id")
        lot.drop_column("mentions")
    with op.batch_alter_table("message_releve") as lot:
        lot.drop_column("erreur_lecture")
        lot.drop_column("offres_nouvelles")
        lot.drop_column("offres_vues")
        lot.drop_column("source_lecture")
        lot.drop_column("lu_le")
