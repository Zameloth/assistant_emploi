"""Offre canonique et Apparitions.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "offre_canonique",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("entreprise", sa.String(), nullable=False),
        sa.Column("titre", sa.String(), nullable=False),
        sa.Column("ville", sa.String(), nullable=False),
        sa.Column("cle_ats", sa.String(), nullable=True),
        sa.Column("creee_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("derniere_vue_le", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_offre_canonique"),
        sa.UniqueConstraint("cle_ats", name="uq_offre_canonique_cle_ats"),
    )
    op.create_table(
        "apparition",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("offre_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("cle_source", sa.String(), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("url_normalisee", sa.String(), nullable=True),
        sa.Column("texte", sa.Text(), nullable=True),
        sa.Column("vue_le", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["offre_id"], ["offre_canonique.id"], name="fk_apparition_offre_id_offre_canonique"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_apparition"),
    )
    op.create_index("ix_apparition_cle_source", "apparition", ["cle_source"])
    op.create_index("ix_apparition_url_normalisee", "apparition", ["url_normalisee"])


def downgrade() -> None:
    op.drop_index("ix_apparition_url_normalisee", table_name="apparition")
    op.drop_index("ix_apparition_cle_source", table_name="apparition")
    op.drop_table("apparition")
    op.drop_table("offre_canonique")
