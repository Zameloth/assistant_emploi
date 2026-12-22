"""Le dernier « Pré-remplir » de la Candidature (#95) : l'état de chaque champ.

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("dossier_candidature", sa.Column("pre_remplissage", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("dossier_candidature", "pre_remplissage")
