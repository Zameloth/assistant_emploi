"""Polling des Entreprises cibles : l'état technique de chaque Entreprise cible à accès ATS.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "etat_entreprise_cible",
        sa.Column("cle", sa.String(), nullable=False),
        sa.Column("nom", sa.String(), nullable=False),
        sa.Column("ats", sa.String(length=32), nullable=False),
        sa.Column("slug", sa.String(), nullable=False),
        sa.Column("suivie_depuis", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dernier_polling_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("erreur", sa.Text(), nullable=True),
        sa.Column("cassee", sa.Boolean(), nullable=False),
        sa.Column("etag", sa.String(), nullable=True),
        sa.Column("board_vide_depuis", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ajoutee_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retiree_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("presente", sa.Boolean(), nullable=False),
        sa.Column("annoncee_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("premiere_lecture_le", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("cle", name="pk_etat_entreprise_cible"),
    )
    with op.batch_alter_table("offre_canonique") as table:
        table.add_column(sa.Column("ecartee_du_pre_tri", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("offre_canonique") as table:
        table.drop_column("ecartee_du_pre_tri")
    op.drop_table("etat_entreprise_cible")
