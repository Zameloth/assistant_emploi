"""Index des Apparitions par Offre canonique : la déduplication lit celles des candidates à
chaque Offre vue, sans parcourir toute la table.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_apparition_offre_id", "apparition", ["offre_id"])


def downgrade() -> None:
    op.drop_index("ix_apparition_offre_id", table_name="apparition")
