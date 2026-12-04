"""Passe de vérification : son rapport, la cause de son dernier échec et l'empreinte des
brouillons vérifiés, stockés avec le Dossier de candidature.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("dossier_candidature", sa.Column("passe", sa.JSON(), nullable=True))
    op.add_column("dossier_candidature", sa.Column("erreur_passe", sa.Text(), nullable=True))
    op.add_column(
        "dossier_candidature", sa.Column("empreinte_passe", sa.String(length=64), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("dossier_candidature", "empreinte_passe")
    op.drop_column("dossier_candidature", "erreur_passe")
    op.drop_column("dossier_candidature", "passe")
