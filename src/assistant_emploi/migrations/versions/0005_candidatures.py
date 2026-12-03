"""Cache des Candidatures et curseur de sa reconstruction.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "candidature",
        sa.Column("dossier", sa.String(), nullable=False),
        sa.Column("offre_id", sa.Integer(), nullable=True),
        sa.Column("etat", sa.String(), nullable=False),
        sa.Column("entreprise", sa.String(), nullable=False),
        sa.Column("entreprise_normalisee", sa.String(), nullable=False),
        sa.Column("intitule", sa.String(), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("creee_le", sa.Date(), nullable=True),
        sa.Column("envoyee_le", sa.Date(), nullable=True),
        sa.ForeignKeyConstraint(
            ["offre_id"], ["offre_canonique.id"], name="fk_candidature_offre_id_offre_canonique"
        ),
        sa.PrimaryKeyConstraint("dossier", name="pk_candidature"),
        sa.UniqueConstraint("offre_id", name="uq_candidature_offre_id"),
    )
    op.create_index(
        "ix_candidature_entreprise_normalisee", "candidature", ["entreprise_normalisee"]
    )
    op.create_table(
        "curseur_cache_suivi",
        sa.Column("nom", sa.String(), nullable=False),
        sa.Column("commit", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("nom", name="pk_curseur_cache_suivi"),
    )


def downgrade() -> None:
    op.drop_table("curseur_cache_suivi")
    op.drop_index("ix_candidature_entreprise_normalisee", table_name="candidature")
    op.drop_table("candidature")
