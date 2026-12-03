"""Propositions de l'assistant, pour l'onglet « À confirmer ».

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "proposition",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dossier", sa.String(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("statut", sa.String(), nullable=False),
        sa.Column("creee_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("traitee_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("date_entretien", sa.DateTime(timezone=True), nullable=True),
        sa.Column("type_entretien", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_proposition"),
    )
    op.create_index("ix_proposition_dossier_type", "proposition", ["dossier", "type"])


def downgrade() -> None:
    op.drop_index("ix_proposition_dossier_type", table_name="proposition")
    op.drop_table("proposition")
