"""Questions à choix des formulaires, avec leurs options (#119).

Revision ID: 0046
Revises: 0045
Create Date: 2027-01-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "question_a_choix",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dossier", sa.String(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("options", sa.JSON(), nullable=True),
        sa.Column("multiple", sa.Boolean(), nullable=False),
        sa.Column("origine", sa.String(length=16), nullable=False),
        sa.Column("cle_ats", sa.String(), nullable=True),
        sa.Column("obligatoire", sa.Boolean(), nullable=False),
        sa.Column("ajoutee_le", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["dossier"],
            ["dossier_candidature.dossier"],
            name=op.f("fk_question_a_choix_dossier_dossier_candidature"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_question_a_choix")),
    )
    op.create_index("ix_question_a_choix_dossier", "question_a_choix", ["dossier"])


def downgrade() -> None:
    op.drop_index("ix_question_a_choix_dossier", table_name="question_a_choix")
    op.drop_table("question_a_choix")
