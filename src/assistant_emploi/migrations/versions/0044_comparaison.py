"""Comparaisons à l'aveugle préparées, en attente du choix de l'utilisateur (#71).

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "comparaison",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("serie", sa.String(length=64), nullable=False),
        sa.Column("prevues", sa.Integer(), nullable=False),
        sa.Column("id_golden", sa.String(length=128), nullable=False),
        sa.Column("entreprise", sa.String(), nullable=False),
        sa.Column("intitule", sa.String(), nullable=False),
        sa.Column("lieu", sa.String(), nullable=False),
        sa.Column("texte", sa.Text(), nullable=False),
        sa.Column("ancienne", sa.JSON(), nullable=False),
        sa.Column("nouvelle", sa.JSON(), nullable=False),
        sa.Column("nouvelle_en", sa.String(length=1), nullable=False),
        sa.Column("preparee_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("choisie_le", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("nouvelle_en IN ('a', 'b')", name=op.f("ck_comparaison_nouvelle_en")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_comparaison")),
        sa.UniqueConstraint("serie", "id_golden", name="uq_comparaison_serie_id_golden"),
    )


def downgrade() -> None:
    op.drop_table("comparaison")
