"""Choix proposés tirés du Profil par le modèle, gardés avec leur Question à choix (#131).

Revision ID: 0047
Revises: 0046
Create Date: 2027-01-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("question_a_choix") as lot:
        lot.add_column(sa.Column("etat_choix", sa.String(length=16), nullable=True))
        lot.add_column(sa.Column("choix", sa.JSON(), nullable=True))
        lot.add_column(sa.Column("version_prompt", sa.String(length=32), nullable=True))
        lot.add_column(sa.Column("modele", sa.String(length=256), nullable=True))
        lot.add_column(sa.Column("trace", sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("question_a_choix") as lot:
        for colonne in ("trace", "modele", "version_prompt", "choix", "etat_choix"):
            lot.drop_column(colonne)
