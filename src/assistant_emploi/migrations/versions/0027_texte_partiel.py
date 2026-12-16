"""Texte partiel : l'Apparition dit si son texte n'est qu'un extrait d'alerte (#109).

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("apparition") as lot:
        lot.add_column(
            sa.Column("texte_partiel", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
    # Les Apparitions d'alerte France Travail et Crédit Agricole déjà lues (vague 16) portent un
    # extrait ou une description à complétude non démontrée : partielles, sans réévaluation. Ces
    # deux Sources ne viennent que des lecteurs d'alerte (le polling écrit le nom de l'ATS).
    op.execute(
        "UPDATE apparition SET texte_partiel = true"
        " WHERE source IN ('francetravail', 'credit_agricole') AND texte IS NOT NULL"
    )


def downgrade() -> None:
    with op.batch_alter_table("apparition") as lot:
        lot.drop_column("texte_partiel")
