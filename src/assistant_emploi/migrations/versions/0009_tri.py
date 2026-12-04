"""Tri : le sort des Offres de la pile et les Labels du live set.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "offre_triee",
        sa.Column("offre_id", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(), nullable=False),
        sa.Column("decidee_le", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["offre_id"],
            ["offre_canonique.id"],
            name="fk_offre_triee_offre_id_offre_canonique",
        ),
        sa.PrimaryKeyConstraint("offre_id", name="pk_offre_triee"),
    )
    op.create_table(
        "label",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("offre_id", sa.Integer(), nullable=False),
        sa.Column("valeur", sa.String(length=8), nullable=False),
        sa.Column("motif", sa.String(length=16), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("adequation_id", sa.Integer(), nullable=True),
        sa.Column("donne_le", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["adequation_id"], ["adequation.id"], name="fk_label_adequation_id_adequation"
        ),
        sa.ForeignKeyConstraint(
            ["offre_id"], ["offre_canonique.id"], name="fk_label_offre_id_offre_canonique"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_label"),
        sa.UniqueConstraint("offre_id", name="uq_label_offre_id"),
    )


def downgrade() -> None:
    op.drop_table("label")
    op.drop_table("offre_triee")
