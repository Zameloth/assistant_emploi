"""Alias d'Entreprise cible, lus par la clé floue de la déduplication (#111).

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "alias_entreprise_cible",
        sa.Column("alias", sa.String(), nullable=False),
        sa.Column("nom", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("alias", "nom", name="pk_alias_entreprise_cible"),
    )


def downgrade() -> None:
    op.drop_table("alias_entreprise_cible")
