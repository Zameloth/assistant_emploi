"""Socle LLM : journal des appels et de leur coût.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "appels_llm",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("horodatage", sa.DateTime(timezone=True), nullable=False),
        sa.Column("jour", sa.Date(), nullable=False),
        sa.Column("etage", sa.String(length=32), nullable=False),
        sa.Column("tache", sa.String(length=128), nullable=False),
        sa.Column("version_prompt", sa.String(length=32), nullable=False),
        sa.Column("modele", sa.String(length=256), nullable=False),
        sa.Column("cout", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_appels_llm")),
    )
    op.create_index(op.f("ix_appels_llm_jour"), "appels_llm", ["jour"])


def downgrade() -> None:
    op.drop_index(op.f("ix_appels_llm_jour"), table_name="appels_llm")
    op.drop_table("appels_llm")
