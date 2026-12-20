"""L'onglet du navigateur supervisé ouvert pour la Candidature (#118).

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("dossier_candidature", sa.Column("onglet", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("dossier_candidature", "onglet")
