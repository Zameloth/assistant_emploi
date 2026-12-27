"""Mesures des SLO : depuis quand une Offre est attendue dans le Tri, quand son Adéquation s'est
terminée, et la première erreur de lecture d'un email d'alerte.

Les Offres et les Adéquations déjà en base restent sans date : elles ne comptent pas dans la
fraîcheur, faute de mesure.

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("offre_canonique") as lot:
        lot.add_column(sa.Column("attendue_depuis", sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table("adequation") as lot:
        lot.add_column(sa.Column("terminee_le", sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table("message_releve") as lot:
        lot.add_column(sa.Column("echec_lecture_le", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE message_releve SET echec_lecture_le = lu_le WHERE statut = 'en_erreur'")


def downgrade() -> None:
    with op.batch_alter_table("message_releve") as lot:
        lot.drop_column("echec_lecture_le")
    with op.batch_alter_table("adequation") as lot:
        lot.drop_column("terminee_le")
    with op.batch_alter_table("offre_canonique") as lot:
        lot.drop_column("attendue_depuis")
