"""Dossiers de candidature : génération, SLO, premier jet, modifications de contenu proposées.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "dossier_candidature",
        sa.Column("dossier", sa.String(), nullable=False),
        sa.Column("offre_id", sa.Integer(), nullable=True),
        sa.Column("statut", sa.String(length=16), nullable=False),
        sa.Column("je_postule_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("pret_a_relire_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("langue", sa.String(length=8), nullable=True),
        sa.Column("variante_cv", sa.String(), nullable=True),
        sa.Column("lettre", sa.String(), nullable=True),
        sa.Column("premier_jet", sa.JSON(), nullable=True),
        sa.Column("trace", sa.String(length=32), nullable=True),
        sa.Column("erreur", sa.Text(), nullable=True),
        sa.Column("reprises", sa.Integer(), nullable=False),
        sa.Column("rapport", sa.JSON(), nullable=True),
        sa.Column("justifications", sa.JSON(), nullable=True),
        sa.Column("citations", sa.JSON(), nullable=True),
        sa.Column("version_prompt", sa.String(length=32), nullable=True),
        sa.Column("modele", sa.String(length=256), nullable=True),
        sa.ForeignKeyConstraint(
            ["offre_id"],
            ["offre_canonique.id"],
            name="fk_dossier_candidature_offre_id_offre_canonique",
        ),
        sa.PrimaryKeyConstraint("dossier", name="pk_dossier_candidature"),
    )
    op.create_table(
        "modification_de_contenu",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dossier", sa.String(), nullable=False),
        sa.Column("fichier", sa.String(), nullable=False),
        sa.Column("avant", sa.Text(), nullable=False),
        sa.Column("apres", sa.Text(), nullable=False),
        sa.Column("diff", sa.Text(), nullable=True),
        sa.Column("justification", sa.Text(), nullable=False),
        sa.Column("statut", sa.String(length=16), nullable=False),
        sa.Column("proposee_le", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["dossier"],
            ["dossier_candidature.dossier"],
            name="fk_modification_de_contenu_dossier_dossier_candidature",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_modification_de_contenu"),
    )
    op.create_index("ix_modification_de_contenu_dossier", "modification_de_contenu", ["dossier"])


def downgrade() -> None:
    op.drop_index("ix_modification_de_contenu_dossier", table_name="modification_de_contenu")
    op.drop_table("modification_de_contenu")
    op.drop_table("dossier_candidature")
