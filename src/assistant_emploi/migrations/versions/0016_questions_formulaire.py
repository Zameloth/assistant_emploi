"""Questions de formulaire et leurs Réponses, et les prétentions retenues par l'utilisateur (#62).

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("dossier_candidature", sa.Column("pretentions", sa.Integer(), nullable=True))
    op.create_table(
        "question_formulaire",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dossier", sa.String(), nullable=False),
        sa.Column("nature", sa.String(length=16), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("limite", sa.Integer(), nullable=True),
        sa.Column("origine", sa.String(length=16), nullable=False),
        sa.Column("cle_ats", sa.String(), nullable=True),
        sa.Column("obligatoire", sa.Boolean(), nullable=False),
        sa.Column("ajoutee_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("statut", sa.String(length=16), nullable=False),
        sa.Column("reponse", sa.Text(), nullable=True),
        sa.Column("premier_jet", sa.Text(), nullable=True),
        sa.Column("retour", sa.Text(), nullable=True),
        sa.Column("demande", sa.Integer(), nullable=False),
        sa.Column("reprises", sa.Integer(), nullable=False),
        sa.Column("erreur", sa.Text(), nullable=True),
        sa.Column("rapport", sa.JSON(), nullable=True),
        sa.Column("passe", sa.JSON(), nullable=True),
        sa.Column("erreur_passe", sa.Text(), nullable=True),
        sa.Column("version_prompt", sa.String(length=32), nullable=True),
        sa.Column("modele", sa.String(length=256), nullable=True),
        sa.Column("trace", sa.String(length=32), nullable=True),
        sa.Column("generee_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("validee_le", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["dossier"],
            ["dossier_candidature.dossier"],
            name="fk_question_formulaire_dossier_dossier_candidature",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_question_formulaire"),
        sa.UniqueConstraint("dossier", "cle_ats", name="uq_question_formulaire_dossier"),
    )
    op.create_index("ix_question_formulaire_dossier", "question_formulaire", ["dossier"])


def downgrade() -> None:
    op.drop_index("ix_question_formulaire_dossier", table_name="question_formulaire")
    op.drop_table("question_formulaire")
    op.drop_column("dossier_candidature", "pretentions")
