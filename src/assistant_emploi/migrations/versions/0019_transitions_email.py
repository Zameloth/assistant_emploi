"""Détection des transitions par email : traitement des messages relevés, email d'une suggestion.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("message_releve") as lot:
        lot.add_column(sa.Column("traite_le", sa.DateTime(timezone=True), nullable=True))
        lot.add_column(sa.Column("dossier_rattache", sa.String(), nullable=True))
        lot.add_column(sa.Column("rattache_par", sa.String(), nullable=True))
        lot.add_column(sa.Column("classe", sa.String(), nullable=True))
    with op.batch_alter_table("suggestion") as lot:
        lot.add_column(sa.Column("message_id", sa.Integer(), nullable=True))
        lot.create_foreign_key("fk_suggestion_message_id", "message_releve", ["message_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("suggestion") as lot:
        lot.drop_constraint("fk_suggestion_message_id", type_="foreignkey")
        lot.drop_column("message_id")
    with op.batch_alter_table("message_releve") as lot:
        lot.drop_column("classe")
        lot.drop_column("rattache_par")
        lot.drop_column("dossier_rattache")
        lot.drop_column("traite_le")
