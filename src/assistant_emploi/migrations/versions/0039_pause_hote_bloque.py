"""Hôte bloqué en pause : le blocage que l'utilisateur accepte, et l'hôte qui bloque une Entreprise
cible.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("hote_bloque") as lot:
        lot.add_column(sa.Column("en_pause_le", sa.DateTime(timezone=True), nullable=True))
        lot.add_column(sa.Column("motif_pause", sa.Text(), nullable=True))
    with op.batch_alter_table("etat_entreprise_cible") as lot:
        lot.add_column(sa.Column("hote_bloquant", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("etat_entreprise_cible") as lot:
        lot.drop_column("hote_bloquant")
    with op.batch_alter_table("hote_bloque") as lot:
        lot.drop_column("motif_pause")
        lot.drop_column("en_pause_le")
