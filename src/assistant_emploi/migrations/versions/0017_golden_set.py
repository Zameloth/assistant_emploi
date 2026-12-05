"""Golden set : les Offres à labelliser à l'aveugle et les Labels de cohérence.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "offre_golden",
        sa.Column("offre_id", sa.Integer(), nullable=False),
        sa.Column("id_golden", sa.String(length=128), nullable=False),
        sa.Column("ajoutee_le", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["offre_id"], ["offre_canonique.id"], name="fk_offre_golden_offre_id_offre_canonique"
        ),
        sa.PrimaryKeyConstraint("offre_id", name="pk_offre_golden"),
        sa.UniqueConstraint("id_golden", name="uq_offre_golden_id_golden"),
    )
    op.create_table(
        "label_coherence",
        sa.Column("id_golden", sa.String(length=128), nullable=False),
        sa.Column("valeur", sa.String(length=8), nullable=False),
        sa.Column("donne_le", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("valeur IN ('go', 'no_go')", name=op.f("ck_label_coherence_valeur")),
        sa.ForeignKeyConstraint(
            ["id_golden"],
            ["offre_golden.id_golden"],
            name="fk_label_coherence_id_golden_offre_golden",
        ),
        sa.PrimaryKeyConstraint("id_golden", name="pk_label_coherence"),
    )


def downgrade() -> None:
    op.drop_table("label_coherence")
    op.drop_table("offre_golden")
