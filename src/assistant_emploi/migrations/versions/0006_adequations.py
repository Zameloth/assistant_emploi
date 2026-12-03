"""Adéquations : Pré-tri, Adéquation complète, score, drapeau et marquage d'Alerte immédiate.

Le journal des coûts LLM gagne la latence de chaque appel et l'Offre qu'il concerne.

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
        "adequation",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("offre_id", sa.Integer(), nullable=False),
        sa.Column("evaluee_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("etape", sa.String(length=16), nullable=False),
        sa.Column("version_prompt_pre_tri", sa.String(length=32), nullable=False),
        sa.Column("modele_pre_tri", sa.String(length=256), nullable=False),
        sa.Column("estimation", sa.Integer(), nullable=False),
        sa.Column("champs", sa.JSON(), nullable=False),
        sa.Column("eliminations", sa.JSON(), nullable=False),
        sa.Column("etape_elimination", sa.String(length=16), nullable=True),
        sa.Column("version_prompt", sa.String(length=32), nullable=True),
        sa.Column("modele", sa.String(length=256), nullable=True),
        sa.Column("texte_complet", sa.Boolean(), nullable=True),
        sa.Column("criteres", sa.JSON(), nullable=True),
        sa.Column("verdict", sa.String(length=32), nullable=True),
        sa.Column("condition", sa.Text(), nullable=True),
        sa.Column("synthese", sa.Text(), nullable=True),
        sa.Column("langue", sa.String(length=8), nullable=True),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("drapeau_incoherence", sa.Boolean(), nullable=True),
        sa.Column("citations_introuvables", sa.JSON(), nullable=True),
        sa.Column("alerte_immediate", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["offre_id"], ["offre_canonique.id"], name="fk_adequation_offre_id_offre_canonique"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_adequation"),
    )
    op.create_index("ix_adequation_offre_id", "adequation", ["offre_id"])
    with op.batch_alter_table("appels_llm") as table:
        table.add_column(sa.Column("latence_ms", sa.Integer(), nullable=True))
        table.add_column(sa.Column("offre_id", sa.Integer(), nullable=True))
        table.create_index("ix_appels_llm_offre_id", ["offre_id"])


def downgrade() -> None:
    with op.batch_alter_table("appels_llm") as table:
        table.drop_index("ix_appels_llm_offre_id")
        table.drop_column("offre_id")
        table.drop_column("latence_ms")
    op.drop_index("ix_adequation_offre_id", table_name="adequation")
    op.drop_table("adequation")
