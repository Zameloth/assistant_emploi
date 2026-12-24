"""Tours de relecture : le retour libre de l'utilisateur et la version précédente du Dossier (#61).

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("dossier_candidature") as lot:
        lot.add_column(sa.Column("retour_en_cours", sa.Text(), nullable=True))
        lot.add_column(sa.Column("demande", sa.Integer(), server_default="0", nullable=False))
        lot.add_column(sa.Column("version_relue", sa.JSON(), nullable=True))
        lot.add_column(sa.Column("erreur_tour", sa.Text(), nullable=True))
        lot.add_column(sa.Column("retour_en_echec", sa.Text(), nullable=True))
    op.create_table(
        "tour_de_relecture",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dossier", sa.String(), nullable=False),
        sa.Column("numero", sa.Integer(), nullable=False),
        sa.Column("retour", sa.Text(), nullable=False),
        sa.Column("motivation", sa.Text(), nullable=True),
        sa.Column("cvaccroche", sa.Text(), nullable=True),
        sa.Column("jobtitle", sa.Text(), nullable=True),
        sa.Column("trace", sa.String(length=32), nullable=True),
        sa.Column("fait_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("interdit_propose", sa.Text(), nullable=True),
        sa.Column("decision_interdit", sa.String(length=16), nullable=True),
        sa.ForeignKeyConstraint(
            ["dossier"],
            ["dossier_candidature.dossier"],
            name="fk_tour_de_relecture_dossier_dossier_candidature",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tour_de_relecture"),
        sa.UniqueConstraint("dossier", "numero", name="uq_tour_de_relecture_dossier"),
    )


def downgrade() -> None:
    op.drop_table("tour_de_relecture")
    with op.batch_alter_table("dossier_candidature") as lot:
        lot.drop_column("retour_en_echec")
        lot.drop_column("erreur_tour")
        lot.drop_column("version_relue")
        lot.drop_column("demande")
        lot.drop_column("retour_en_cours")
