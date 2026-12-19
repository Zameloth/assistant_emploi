"""« Lire cette page » : l'état de la dernière lecture des Questions dans le DOM (#65).

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("dossier_candidature", sa.Column("lecture_page", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("dossier_candidature", "lecture_page")
