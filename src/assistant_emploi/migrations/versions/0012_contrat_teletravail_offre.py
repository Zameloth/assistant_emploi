"""Contrat et télétravail de l'Offre canonique, tels que la collecte les a trouvés.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("offre_canonique", sa.Column("contrat", sa.String(), nullable=True))
    op.add_column("offre_canonique", sa.Column("teletravail", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("offre_canonique", "teletravail")
    op.drop_column("offre_canonique", "contrat")
