"""Relecture : les gestes de l'utilisateur sur les signalements de la Passe de vérification, ses
décisions sur les surcharges justifiées de la lettre, et la Variante CV de base de l'accroche.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "dossier_candidature", sa.Column("decisions_surcharges", sa.JSON(), nullable=True)
    )
    op.add_column(
        "dossier_candidature", sa.Column("variante_cv_de_base", sa.String(), nullable=True)
    )
    op.create_table(
        "geste_sur_signalement",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dossier", sa.String(), nullable=False),
        sa.Column("affirmation_id", sa.String(length=64), nullable=False),
        sa.Column("geste", sa.String(length=16), nullable=False),
        sa.Column("affirmation", sa.Text(), nullable=False),
        sa.Column("statut", sa.String(length=16), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=True),
        sa.Column("fiche_id", sa.String(), nullable=True),
        sa.Column("document", sa.String(length=16), nullable=True),
        sa.Column("macro", sa.String(length=32), nullable=True),
        sa.Column("version_prompt", sa.String(length=32), nullable=False),
        sa.Column("modele", sa.String(length=256), nullable=False),
        sa.Column("trace", sa.String(length=32), nullable=True),
        sa.Column("fait_le", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["dossier"],
            ["dossier_candidature.dossier"],
            name="fk_geste_sur_signalement_dossier_dossier_candidature",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_geste_sur_signalement"),
        sa.UniqueConstraint("dossier", "affirmation_id", name="uq_geste_sur_signalement_dossier"),
    )


def downgrade() -> None:
    op.drop_table("geste_sur_signalement")
    op.drop_column("dossier_candidature", "variante_cv_de_base")
    op.drop_column("dossier_candidature", "decisions_surcharges")
