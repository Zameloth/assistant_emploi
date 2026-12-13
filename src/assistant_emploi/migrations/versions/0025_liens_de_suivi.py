"""Alertes HelloWork : cache des liens de suivi résolus, salaire affiché des Apparitions (#91).

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "lien_de_suivi_resolu",
        sa.Column("empreinte", sa.String(length=64), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("resolu_le", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("empreinte", name="pk_lien_de_suivi_resolu"),
    )
    with op.batch_alter_table("apparition") as lot:
        lot.add_column(sa.Column("salaire_affiche", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("apparition") as lot:
        lot.drop_column("salaire_affiche")
    op.drop_table("lien_de_suivi_resolu")
