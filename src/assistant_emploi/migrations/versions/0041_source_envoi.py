"""Cache des Candidatures : la Source de l'Envoi et le drapeau « importée », et la version du
code qui l'a rempli.

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("candidature") as lot:
        lot.add_column(sa.Column("source_envoi", sa.String(), nullable=True))
        lot.add_column(
            sa.Column("importee", sa.Boolean(), nullable=False, server_default=sa.false())
        )
    # Le curseur en place, ou réécrit par l'ancien worker pendant le déploiement, vaut 1 : le
    # nouveau code relit alors tous les `suivi.yaml`, seuls à pouvoir remplir ces colonnes.
    with op.batch_alter_table("curseur_cache_suivi") as lot:
        lot.add_column(sa.Column("version", sa.Integer(), nullable=False, server_default="1"))


def downgrade() -> None:
    with op.batch_alter_table("curseur_cache_suivi") as lot:
        lot.drop_column("version")
    with op.batch_alter_table("candidature") as lot:
        lot.drop_column("importee")
        lot.drop_column("source_envoi")
