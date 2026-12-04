"""Digest et Alerte immédiate : les Digests envoyés, les Offres présentées, l'Alerte de chaque
Adéquation.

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
    op.create_table(
        "digest_envoye",
        sa.Column("jour", sa.Date(), nullable=False),
        sa.Column("envoye_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("nb_offres", sa.Integer(), nullable=False),
        sa.Column("nb_appareils", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("jour", name="pk_digest_envoye"),
    )
    op.create_table(
        "presentation_offre",
        sa.Column("offre_id", sa.Integer(), nullable=False),
        sa.Column("presentee_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("par", sa.String(length=8), nullable=False),
        sa.ForeignKeyConstraint(
            ["offre_id"],
            ["offre_canonique.id"],
            name="fk_presentation_offre_offre_id_offre_canonique",
        ),
        sa.PrimaryKeyConstraint("offre_id", name="pk_presentation_offre"),
    )
    op.add_column(
        "adequation", sa.Column("alerte_envoyee_le", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("adequation", "alerte_envoyee_le")
    op.drop_table("presentation_offre")
    op.drop_table("digest_envoye")
