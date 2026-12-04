"""Messages relevés par IMAP et curseur de la Relève, par dossier.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "message_releve",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dossier", sa.String(), nullable=False),
        sa.Column("uidvalidity", sa.Integer(), nullable=False),
        sa.Column("uid", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.String(), nullable=True),
        sa.Column("empreinte", sa.String(length=64), nullable=False),
        sa.Column("expediteur", sa.String(), nullable=False),
        sa.Column("destinataires", sa.JSON(), nullable=False),
        sa.Column("objet", sa.Text(), nullable=False),
        sa.Column("recu_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("corps", sa.Text(), nullable=True),
        sa.Column("corps_html", sa.Text(), nullable=True),
        sa.Column("anomalie", sa.String(), nullable=True),
        sa.Column("statut", sa.String(), nullable=False),
        sa.Column("motif_ecart", sa.String(), nullable=True),
        sa.Column("releve_le", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_message_releve"),
        sa.UniqueConstraint("dossier", "uidvalidity", "uid", name="uq_message_releve_uid"),
    )
    op.create_index("ix_message_releve_empreinte", "message_releve", ["empreinte"])
    op.create_table(
        "curseur_releve",
        sa.Column("dossier", sa.String(), nullable=False),
        sa.Column("uidvalidity", sa.Integer(), nullable=False),
        sa.Column("dernier_uid", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("dossier", name="pk_curseur_releve"),
    )


def downgrade() -> None:
    op.drop_table("curseur_releve")
    op.drop_index("ix_message_releve_empreinte", table_name="message_releve")
    op.drop_table("message_releve")
