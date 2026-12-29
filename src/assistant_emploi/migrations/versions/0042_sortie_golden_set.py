"""Golden set : la date de sortie d'une Offre à l'aveugle dont le texte n'existe plus (#150).

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("offre_golden") as lot:
        lot.add_column(sa.Column("sortie_le", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("offre_golden") as lot:
        lot.drop_column("sortie_le")
