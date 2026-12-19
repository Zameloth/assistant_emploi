"""Endpoints de site carrière : hôtes bloqués par un 403, un 429 ou un challenge (#53).

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "hote_bloque",
        sa.Column("hote", sa.String(), nullable=False),
        sa.Column("motif", sa.Text(), nullable=False),
        sa.Column("bloque_le", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("hote", name="pk_hote_bloque"),
    )


def downgrade() -> None:
    op.drop_table("hote_bloque")
